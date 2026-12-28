"""Compare engine: runs harness A vs harness B on the same task set and
writes a JSON + Markdown comparison report. No statistical claims beyond
counts; no target pass count; the actual verdict is reported whatever it is.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .config import load_harness
from .providers import OllamaProvider
from .runner import RESULTS_DIR, _now_stamp, run_for_compare


def _now_stamp_compare() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _classify_flip(a_verdict: str, b_verdict: str) -> str:
    if a_verdict == b_verdict:
        return "none"
    if b_verdict == "PASS":
        return "fixed"
    if a_verdict == "PASS":
        return "broke"
    return "changed"


def _stats(results):
    passed = sum(1 for r in results if r.verdict == "PASS")
    failed = sum(1 for r in results if r.verdict == "FAIL")
    unmeasured = sum(1 for r in results if r.verdict == "UNMEASURED")
    measured = passed + failed
    return {
        "passed": passed,
        "failed": failed,
        "unmeasured": unmeasured,
        "measured": measured,
        "total": len(results),
        "pass_rate": f"{passed}/{measured}" if measured else "0/0",
        "steps": sum(r.steps for r in results),
        "seconds": round(sum(r.seconds for r in results), 6),
        "tool_calls": sum(len(r.tool_calls) for r in results),
        "permission_events": sum(len(r.permission_events) for r in results),
        "approval_events": sum(len(r.approval_events) for r in results),
    }


def _aggregate_verdict(passed: int, measured: int) -> str:
    if measured == 0:
        return "UNMEASURED"
    if passed == measured:
        return "PASS"
    if passed == 0:
        return "FAIL"
    return "MIXED"


def _task_stats(results) -> dict:
    passed = sum(1 for r in results if r.verdict == "PASS")
    failed = sum(1 for r in results if r.verdict == "FAIL")
    unmeasured = sum(1 for r in results if r.verdict == "UNMEASURED")
    measured = passed + failed
    return {
        "passed": passed,
        "failed": failed,
        "unmeasured": unmeasured,
        "measured": measured,
        "total": len(results),
        "pass_rate": f"{passed}/{measured}" if measured else "0/0",
        "steps": sum(r.steps for r in results),
        "seconds": round(sum(r.seconds for r in results), 6),
        "tool_calls": sum(len(r.tool_calls) for r in results),
        "permission_events": sum(len(r.permission_events) for r in results),
        "approval_events": sum(len(r.approval_events) for r in results),
    }


def _make_provider(harness, temperature: float | None):
    if harness.model.provider == "ollama":
        return OllamaProvider(harness.model.model_id, temperature=temperature)
    return None


def compare(harness_a_path: str, harness_b_path: str, taskset_dir: str,
            trials: int = 1, temperature: float | None = None,
            seed_base: int = 20261227) -> str:
    harness_a = load_harness(harness_a_path)
    harness_b = load_harness(harness_b_path)

    provider_a = _make_provider(harness_a, temperature)
    provider_b = _make_provider(harness_b, temperature)

    stamp = _now_stamp_compare()
    report_dir = os.path.join(RESULTS_DIR, f"{stamp}-compare")
    os.makedirs(report_dir, exist_ok=True)

    dir_a = os.path.join(report_dir, "a")
    dir_b = os.path.join(report_dir, "b")
    os.makedirs(dir_a, exist_ok=True)
    os.makedirs(dir_b, exist_ok=True)

    results_a = run_for_compare(harness_a, taskset_dir, dir_a,
                                trials=trials, temperature=temperature,
                                seed_base=seed_base, provider=provider_a)
    results_b = run_for_compare(harness_b, taskset_dir, dir_b,
                                trials=trials, temperature=temperature,
                                seed_base=seed_base, provider=provider_b)

    by_id_a: dict[str, list] = {}
    for r in results_a:
        by_id_a.setdefault(r.task_id, []).append(r)
    by_id_b: dict[str, list] = {}
    for r in results_b:
        by_id_b.setdefault(r.task_id, []).append(r)
    task_ids = sorted(set(by_id_a) | set(by_id_b))
    task_index = {tid: i for i, tid in enumerate(task_ids)}

    stats_a = _task_stats(results_a)
    stats_b = _task_stats(results_b)

    fixed = 0
    broke = 0
    task_rows = []
    for tid in task_ids:
        ra_list = by_id_a.get(tid, [])
        rb_list = by_id_b.get(tid, [])
        a_passed = sum(1 for r in ra_list if r.verdict == "PASS")
        b_passed = sum(1 for r in rb_list if r.verdict == "PASS")
        a_measured = sum(1 for r in ra_list if r.verdict in ("PASS", "FAIL"))
        b_measured = sum(1 for r in rb_list if r.verdict in ("PASS", "FAIL"))
        a_unmeasured = sum(1 for r in ra_list if r.verdict == "UNMEASURED")
        b_unmeasured = sum(1 for r in rb_list if r.verdict == "UNMEASURED")
        if b_passed > a_passed:
            flip = "fixed"
            fixed += 1
        elif a_passed > b_passed:
            flip = "broke"
            broke += 1
        else:
            flip = "none"
        task_rows.append({
            "task_id": tid,
            "a_verdict": _aggregate_verdict(a_passed, a_measured),
            "b_verdict": _aggregate_verdict(b_passed, b_measured),
            "a_passed": a_passed,
            "b_passed": b_passed,
            "a_measured": a_measured,
            "b_measured": b_measured,
            "a_unmeasured": a_unmeasured,
            "b_unmeasured": b_unmeasured,
            "flip": flip,
            "a_steps": sum(r.steps for r in ra_list),
            "b_steps": sum(r.steps for r in rb_list),
            "a_seconds": round(sum(r.seconds for r in ra_list), 6),
            "b_seconds": round(sum(r.seconds for r in rb_list), 6),
            "a_tool_calls": sum(len(r.tool_calls) for r in ra_list),
            "b_tool_calls": sum(len(r.tool_calls) for r in rb_list),
            "a_trials": [
                {"verdict": r.verdict, "steps": r.steps,
                 "seconds": round(r.seconds, 6),
                 "tool_calls": len(r.tool_calls),
                 "seed": seed_base + task_index[tid] * 100 + j
                 if seed_base is not None else None}
                for j, r in enumerate(ra_list)],
            "b_trials": [
                {"verdict": r.verdict, "steps": r.steps,
                 "seconds": round(r.seconds, 6),
                 "tool_calls": len(r.tool_calls),
                 "seed": seed_base + task_index[tid] * 100 + j
                 if seed_base is not None else None}
                for j, r in enumerate(rb_list)],
            "a_reason": ra_list[-1].reason if ra_list else None,
            "b_reason": rb_list[-1].reason if rb_list else None,
            "a_stop_reason": ra_list[-1].stop_reason if ra_list else None,
            "b_stop_reason": rb_list[-1].stop_reason if rb_list else None,
        })

    name_a = f"{harness_a.name} v{harness_a.version}"
    name_b = f"{harness_b.name} v{harness_b.version}"
    verdict_line = (
        f"{name_b} passed {stats_b['passed']}/{stats_b['measured']} measured "
        f"({stats_b['unmeasured']} unmeasured); "
        f"{name_a} passed {stats_a['passed']}/{stats_a['measured']} measured "
        f"({stats_a['unmeasured']} unmeasured). "
        f"{name_b} fixed {fixed} task(s), broke {broke} task(s)."
    )

    report = {
        "report_id": stamp,
        "trials": trials,
        "temperature": temperature,
        "seed_base": seed_base,
        "seed_policy": "task index i, trial j -> seed_base + i*100 + j, identical in both arms",
        "harness_a": {"name": harness_a.name, "version": harness_a.version,
                      "model": f"{harness_a.model.provider}:{harness_a.model.model_id}"},
        "harness_b": {"name": harness_b.name, "version": harness_b.version,
                      "model": f"{harness_b.model.provider}:{harness_b.model.model_id}"},
        "taskset": taskset_dir,
        "verdict_line": verdict_line,
        "a": stats_a,
        "b": stats_b,
        "fixed": fixed,
        "broke": broke,
        "tasks": task_rows,
    }

    with open(os.path.join(report_dir, "comparison.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    lines = [
        f"# Comparison report: {stamp}",
        "",
        verdict_line,
        "",
        f"Harness A: {name_a} ({harness_a.model.provider}:{harness_a.model.model_id})",
        f"Harness B: {name_b} ({harness_b.model.provider}:{harness_b.model.model_id})",
        f"Task set: {taskset_dir}",
        f"Trials per task per arm: {trials}",
        f"Temperature: {temperature}",
        f"Seed base: {seed_base}",
        "",
        "| Measure | A | B |",
        "|---|---:|---:|",
        f"| Passed (measured) | {stats_a['passed']}/{stats_a['measured']} | {stats_b['passed']}/{stats_b['measured']} |",
        f"| Unmeasured (beside rate) | {stats_a['unmeasured']} | {stats_b['unmeasured']} |",
        f"| Failed (measured) | {stats_a['failed']}/{stats_a['measured']} | {stats_b['failed']}/{stats_b['measured']} |",
        f"| Fixed (B better) | - | {fixed} |",
        f"| Broke (B worse) | - | {broke} |",
        f"| Steps | {stats_a['steps']} | {stats_b['steps']} |",
        f"| Seconds | {stats_a['seconds']} | {stats_b['seconds']} |",
        f"| Tool calls | {stats_a['tool_calls']} | {stats_b['tool_calls']} |",
        "",
        "| Task | A passed/measured | B passed/measured | Flip | A steps | B steps | A seconds | B seconds | A tool calls | B tool calls |",
        "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in task_rows:
        lines.append(
            f"| {row['task_id']} | {row['a_passed']}/{row['a_measured']} | "
            f"{row['b_passed']}/{row['b_measured']} | {row['flip']} | "
            f"{row['a_steps']} | {row['b_steps']} | {row['a_seconds']:.2f} | "
            f"{row['b_seconds']:.2f} | {row['a_tool_calls']} | {row['b_tool_calls']} |"
        )
    lines.append("")
    with open(os.path.join(report_dir, "comparison.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    return report_dir
