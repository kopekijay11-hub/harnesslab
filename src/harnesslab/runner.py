"""Run engine: fresh sandbox per task, one task at a time, writes traces + summary."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from typing import Any

from .config import HarnessConfig, Task, load_harness, load_task_set
from .loop import LoopResult, run_loop
from .providers import OllamaProvider, OpenAICompatibleProvider
from .sandbox import Sandbox
from .tools import write_file

RESULTS_DIR = "runs"


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _setup_files(sandbox: Sandbox, setup_files: dict[str, str], allow_write: bool) -> list[str]:
    """Materialize harness-provided setup fixtures.

    Setup files are privileged harness inputs, not agent writes: they are
    materialized regardless of the harness's agent-facing allow_write so a
    read-only harness can still require provided inputs (WO-020-F04). Writes are
    still confined to the sandbox and confined-path-checked; only the
    agent-facing write permission is bypassed for these pre-declared fixtures.
    """
    written: list[str] = []
    for path, content in setup_files.items():
        result = write_file(sandbox, True, path, content)
        if result.ok:
            written.append(path)
    return written


def run_task(harness: HarnessConfig, task: Task, run_dir: str, task_index: int,
             trial_index: int = 0, provider=None,
             temperature: float | None = None, seed: int | None = None,
             provenance: dict[str, Any] | None = None) -> LoopResult:
    """Run one task in a fresh sandbox and write its trace JSON."""
    sandbox = Sandbox(os.path.join(run_dir, "sandboxes", task.id))
    _setup_files(sandbox, task.setup_files, harness.permissions.allow_write)
    result = run_loop(harness, task, sandbox, provider=provider,
                      temperature=temperature, seed=seed)
    retries = getattr(provider, "_last_retries", 0)
    trace_dir = os.path.join(run_dir, "traces")
    os.makedirs(trace_dir, exist_ok=True)
    trace: dict[str, Any] = {
        "task_id": result.task_id,
        "verdict": result.verdict,
        "reason": result.reason,
        "stop_reason": result.stop_reason,
        "steps": result.steps,
        "seconds": round(result.seconds, 6),
        "provider_retries": retries,
        "final_answer": result.final_answer,
        "context_summary": result.context_summary,
        "tool_calls": result.tool_calls,
        "permission_events": result.permission_events,
        "approval_events": result.approval_events,
        "checks": result.checks,
        "temperature": temperature,
        "seed": seed,
        "trial": trial_index,
        "num_ctx": getattr(provider, "num_ctx", getattr(harness.model, "num_ctx", None)),
        # Reconstruction fields (WO-002 trace schema extension): enough to
        # rebuild the task from the trace alone.
        "prompt": task.prompt,
        "setup_files": task.setup_files,
        "checks_declared": task.checks,
        "script": task.script,
        "required_tools": task.required_tools,
        "write_approvals": task.write_approvals,
        "harness": {"name": harness.name, "version": harness.version,
                    "model": f"{harness.model.provider}:{harness.model.model_id}"},
    }
    if provenance is not None:
        trace["provenance"] = provenance
    safe_name = "".join(c if c.isalnum() or c in "-._" else "_" for c in task.id)
    suffix = f"-trial{trial_index}" if trial_index else ""
    trace_path = os.path.join(trace_dir, f"{task_index:02d}-{safe_name}{suffix}.json")
    with open(trace_path, "w", encoding="utf-8") as fh:
        json.dump(trace, fh, indent=2)
    return result


def write_summary(run_dir: str, harness: HarnessConfig, taskset_dir: str,
                  results: list[LoopResult], taskset_name: str,
                  provenance: dict[str, Any] | None = None) -> None:
    total = len(results)
    passed = sum(1 for r in results if r.verdict == "PASS")
    failed = sum(1 for r in results if r.verdict == "FAIL")
    unmeasured = sum(1 for r in results if r.verdict == "UNMEASURED")
    measured = passed + failed

    summary: dict[str, Any] = {
        "run_id": os.path.basename(run_dir.rstrip("/")),
        "harness": {"name": harness.name, "version": harness.version,
                    "model": f"{harness.model.provider}:{harness.model.model_id}"},
        "taskset": taskset_name,
        "total": total,
        "measured": measured,
        "passed": passed,
        "failed": failed,
        "unmeasured": unmeasured,
        "pass_rate": f"{passed}/{measured}" if measured else "0/0",
        "provenance": provenance,
        "tasks": [
            {
                "task_id": r.task_id,
                "verdict": r.verdict,
                "reason": r.reason,
                "steps": r.steps,
                "seconds": round(r.seconds, 6),
                "tool_calls": len(r.tool_calls),
                "permission_events": len(r.permission_events),
                "approval_events": len(r.approval_events),
                "stop_reason": r.stop_reason,
            }
            for r in results
        ],
    }
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)

    lines = [
        f"# Run summary: {summary['run_id']}",
        "",
        f"Harness: {harness.name} v{harness.version} ({harness.model.provider}:{harness.model.model_id})",
        f"Task set: {taskset_name}",
        f"Runs directory: {run_dir}",
        f"Provenance: {json.dumps(provenance) if provenance is not None else 'null'}",
        "",
        f"Tasks: {total} total, {measured} measured, {unmeasured} unmeasured",
        f"Passed: {passed}/{measured} (pass rate {summary['pass_rate']})",
        f"Failed: {failed}/{measured}",
        f"Unmeasured: {unmeasured} (reported beside the rate, never counted in it)",
        "",
        "| Task | Verdict | Steps | Seconds | Tool calls | Permission events | Approval events | Reason |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.task_id} | {r.verdict} | {r.steps} | {r.seconds:.2f} | "
            f"{len(r.tool_calls)} | {len(r.permission_events)} | {len(r.approval_events)} | {r.reason} |"
        )
    lines.append("")
    with open(os.path.join(run_dir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def run(harness_path: str, taskset_dir: str, *, venue: str = "local",
        session_id: str | None = None) -> str:
    import uuid
    harness = load_harness(harness_path)
    tasks = load_task_set(taskset_dir)
    if not tasks:
        raise ValueError(f"no task files found in {taskset_dir}")

    provider = None
    provenance = {
        "venue": venue,
        "session_id": session_id or str(uuid.uuid4()),
        "provider": harness.model.provider,
        "model_name": harness.model.model_id,
        "endpoint_host": None,
        "ollama_version": None,
        "model_digest_expected": getattr(harness.model, "expected_digest", None),
        "model_digest_actual": None,
        "digest_verified": "not-declared" if not getattr(harness.model, "expected_digest", None) else False,
    }
    if harness.model.provider == "ollama":
        provider = OllamaProvider(harness.model.model_id,
                                  expected_digest=getattr(harness.model, "expected_digest", None),
                                  timeout=harness.model.timeout or 120.0)
        provenance.update(provider.preflight())
    elif harness.model.provider == "openai_compatible":
        provider = OpenAICompatibleProvider(harness.model.model_id,
                                            base_url=getattr(harness.model, "base_url", None),
                                            api_key_env=getattr(harness.model, "api_key_env", None),
                                            timeout=harness.model.timeout or 120.0)
        provenance.update(provider.preflight())

    stamp = _now_stamp()
    run_dir = os.path.join(RESULTS_DIR, stamp)
    os.makedirs(run_dir, exist_ok=True)

    results: list[LoopResult] = []
    for i, task in enumerate(tasks):
        results.append(run_task(harness, task, run_dir, i, provider=provider, provenance=provenance))

    taskset_name = os.path.basename(os.path.abspath(taskset_dir))
    write_summary(run_dir, harness, taskset_dir, results, taskset_name, provenance=provenance)
    # write provenance sidecar
    with open(os.path.join(run_dir, "provenance.json"), "w", encoding="utf-8") as fh:
        json.dump(provenance, fh, indent=2)
    return run_dir


def run_for_compare(harness: HarnessConfig, taskset_dir: str, run_dir: str,
                    trials: int = 1, temperature: float | None = None,
                    seed_base: int | None = None, provider=None) -> list[LoopResult]:
    """Run every task K times per arm. Paired seed: task i, trial j ->
    seed_base + i*100 + j, identical in both arms."""
    tasks = load_task_set(taskset_dir)
    results: list[LoopResult] = []
    for i, task in enumerate(tasks):
        for j in range(trials):
            seed = seed_base + i * 100 + j if seed_base is not None else None
            results.append(run_task(harness, task, run_dir, i, trial_index=j,
                                    provider=provider, temperature=temperature,
                                    seed=seed))
    return results
