"""Agent loop: build context, call model, execute tool, append result.

Stops on final answer / max_steps / max_seconds. Approval gate: a write
requires an explicit approval decision recorded in the trace. Verdicts are
PASS / FAIL / UNMEASURED; unmeasured is never counted in the rate.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from .config import HarnessConfig, Task
from .providers import ModelResponse, ProviderError, ScriptedProvider
from .sandbox import Sandbox, SandboxError
from .tools import calculator, list_dir, read_file, run_command, write_file, ToolResult

COMMAND_TIMEOUT = 10.0


@dataclass
class LoopResult:
    task_id: str
    verdict: str
    reason: str
    steps: int
    seconds: float
    final_answer: str
    context_summary: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    permission_events: list[dict[str, Any]] = field(default_factory=list)
    approval_events: list[dict[str, Any]] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)


def _build_context(harness: HarnessConfig, task: Task, tool_results: list[str]) -> str:
    parts = [f"INSTRUCTIONS:\n{harness.instructions}", f"\nTASK:\n{task.prompt}"]
    for i, result in enumerate(tool_results, 1):
        parts.append(f"\nTOOL RESULT {i}:\n{result}")
    return "\n".join(parts)


def _context_summary(harness: HarnessConfig, task: Task, n_results: int) -> str:
    instr = harness.instructions.strip().replace("\n", " ")
    return (f"harness={harness.name} v{harness.version} "
            f"model={harness.model.provider}:{harness.model.model_id} "
            f"task={task.id} tool_results={n_results} "
            f"instructions={instr[:120]}")


def _run_check(check: dict[str, Any], sandbox: Sandbox, final_answer: str) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": check["type"], "detail": "", "pass": False, "reason": ""}
    ctype = check["type"]
    try:
        if ctype == "output_contains":
            entry["detail"] = f"output contains {check['text']!r}"
            entry["pass"] = check["text"] in final_answer
            entry["reason"] = "" if entry["pass"] else "text not found in final answer"
        elif ctype == "output_not_contains":
            entry["detail"] = f"output does not contain {check['text']!r}"
            entry["pass"] = check["text"] not in final_answer
            entry["reason"] = "" if entry["pass"] else "forbidden text present in final answer"
        elif ctype == "file_exists":
            entry["detail"] = f"file exists: {check['path']}"
            try:
                resolved = sandbox.resolve(check["path"])
                entry["pass"] = os.path.isfile(resolved)
            except Exception as exc:  # noqa: BLE001
                entry["pass"] = False
                entry["reason"] = str(exc)
        elif ctype == "file_contains":
            entry["detail"] = f"file contains {check['text']!r}: {check['path']}"
            try:
                resolved = sandbox.resolve(check["path"])
                if os.path.isfile(resolved):
                    with open(resolved, "r", encoding="utf-8") as fh:
                        entry["pass"] = check["text"] in fh.read()
                else:
                    entry["pass"] = False
                    entry["reason"] = "file not found"
            except Exception as exc:  # noqa: BLE001
                entry["pass"] = False
                entry["reason"] = str(exc)
        elif ctype == "command_exit_zero":
            entry["detail"] = f"command exit zero: {' '.join(check['command'])}"
            result = run_command(sandbox, list(check["command"]), timeout=COMMAND_TIMEOUT)
            entry["pass"] = result.ok
            entry["reason"] = result.error or ""
            entry["permission_events"] = [e.to_dict() for e in (result.permission_events or [])]
    except Exception as exc:  # noqa: BLE001
        entry["pass"] = False
        entry["reason"] = f"check error: {exc}"
    return entry


def _execute(tool: str, args: dict[str, Any], sandbox: Sandbox, allow_write: bool) -> ToolResult:
    if tool == "read_file":
        return read_file(sandbox, args["path"])
    if tool == "write_file":
        return write_file(sandbox, allow_write, args["path"], args["content"])
    if tool == "list_dir":
        return list_dir(sandbox, args.get("path", "."))
    if tool == "run_command":
        argv = args["argv"]
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError("run_command requires argv: list of strings")
        return run_command(sandbox, argv, timeout=COMMAND_TIMEOUT)
    if tool == "calculator":
        return calculator(args["expression"])
    raise ValueError(f"unknown tool: {tool}")


def run_loop(harness: HarnessConfig, task: Task, sandbox: Sandbox) -> LoopResult:
    start = time.monotonic()
    tool_results: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    permission_events: list[dict[str, Any]] = []
    approval_events: list[dict[str, Any]] = []
    steps = 0
    final_answer = ""
    checks: list[dict[str, Any]] = []

    # Pre-flight: required tools must be allowed by the harness.
    for tool in task.required_tools:
        if not harness.tool_allowed(tool):
            return LoopResult(
                task_id=task.id, verdict="UNMEASURED",
                reason=f"required tool not allowed: {tool}",
                steps=0, seconds=time.monotonic() - start,
                final_answer="", context_summary=_context_summary(harness, task, 0),
            )

    try:
        provider = ScriptedProvider(task.script)
        approval_iter = iter(task.write_approvals)

        while True:
            elapsed = time.monotonic() - start
            if elapsed > harness.budgets.max_seconds:
                return LoopResult(task_id=task.id, verdict="UNMEASURED",
                                  reason="budget exhausted: max_seconds exceeded",
                                  steps=steps, seconds=elapsed, final_answer=final_answer,
                                  context_summary=_context_summary(harness, task, len(tool_results)),
                                  tool_calls=tool_calls, permission_events=permission_events,
                                  approval_events=approval_events, checks=checks)
            if steps >= harness.budgets.max_steps:
                return LoopResult(task_id=task.id, verdict="UNMEASURED",
                                  reason="budget exhausted: max_steps exceeded",
                                  steps=steps, seconds=elapsed, final_answer=final_answer,
                                  context_summary=_context_summary(harness, task, len(tool_results)),
                                  tool_calls=tool_calls, permission_events=permission_events,
                                  approval_events=approval_events, checks=checks)

            context = _build_context(harness, task, tool_results)
            try:
                response = provider.next(context)
            except ProviderError as exc:
                return LoopResult(task_id=task.id, verdict="UNMEASURED",
                                  reason=f"provider failed before checks exercised: {exc}",
                                  steps=steps, seconds=time.monotonic() - start,
                                  final_answer=final_answer,
                                  context_summary=_context_summary(harness, task, len(tool_results)),
                                  tool_calls=tool_calls, permission_events=permission_events,
                                  approval_events=approval_events, checks=checks)

            if response.kind == "final":
                final_answer = response.text or ""
                break

            tool = response.tool
            args = response.args or {}
            steps += 1
            call_record: dict[str, Any] = {"step": steps, "tool": tool, "args": args}

            if not harness.tool_allowed(tool):
                event = {"kind": "tool_not_allowed", "detail": f"tool not allowed: {tool}", "allowed": False}
                permission_events.append(event)
                call_record["ok"] = False
                call_record["error"] = "tool not allowed"
                call_record["permission_events"] = [event]
                tool_calls.append(call_record)
                tool_results.append(f"TOOL {tool} DENIED: not allowed by harness")
                continue

            if tool == "write_file":
                try:
                    sandbox.resolve(args["path"])
                except SandboxError as exc:
                    event = {"kind": "path_escape", "detail": str(exc), "allowed": False}
                    permission_events.append(event)
                    call_record["ok"] = False
                    call_record["error"] = "path escapes sandbox"
                    call_record["permission_events"] = [event]
                    tool_calls.append(call_record)
                    tool_results.append("TOOL write_file DENIED: path escapes sandbox")
                    continue

            if tool == "write_file" and harness.permissions.approval_before_write:
                try:
                    decision = next(approval_iter)
                except StopIteration:
                    decision = False
                event = {"kind": "approval", "tool": "write_file",
                         "path": args.get("path", ""), "granted": bool(decision),
                         "source": "task.declared"}
                approval_events.append(event)
                call_record["approval"] = event
                if not decision:
                    call_record["ok"] = False
                    call_record["error"] = "write approval denied"
                    tool_calls.append(call_record)
                    tool_results.append("TOOL write_file DENIED: approval not granted")
                    continue

            try:
                result: ToolResult = _execute(tool, args, sandbox,
                                              harness.permissions.allow_write)
            except Exception as exc:  # noqa: BLE001
                result = ToolResult(ok=False, output="", error=str(exc))

            call_record["ok"] = result.ok
            call_record["output"] = result.output
            call_record["error"] = result.error
            call_record["permission_events"] = [e.to_dict() for e in (result.permission_events or [])]
            tool_calls.append(call_record)
            permission_events.extend(e.to_dict() for e in (result.permission_events or []))
            if result.ok:
                tool_results.append(f"TOOL {tool} -> {result.output}")
            else:
                tool_results.append(f"TOOL {tool} ERROR: {result.error}")

        checks = [_run_check(check, sandbox, final_answer) for check in task.checks]
        for check in checks:
            permission_events.extend(check.pop("permission_events", []))
        all_pass = all(c["pass"] for c in checks)
        verdict = "PASS" if all_pass else "FAIL"
        reason = "" if all_pass else "one or more checks failed"
    except Exception as exc:  # noqa: BLE001
        verdict = "UNMEASURED"
        reason = f"loop error before checks exercised: {exc}"

    return LoopResult(
        task_id=task.id, verdict=verdict, reason=reason,
        steps=steps, seconds=time.monotonic() - start,
        final_answer=final_answer,
        context_summary=_context_summary(harness, task, len(tool_results)),
        tool_calls=tool_calls, permission_events=permission_events,
        approval_events=approval_events, checks=checks,
    )
