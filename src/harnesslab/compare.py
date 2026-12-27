"""Compare engine: runs harness A vs harness B on the same task set and
writes a JSON + Markdown comparison report. No statistical claims beyond
counts; no target pass count; the actual verdict is reported whatever it is.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .config import load_harness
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


def compare(harness_a_path: str, harness_b_path: str, taskset_dir: str) -> str:
    harness_a = load_harness(harness_a_path)
    harness_b = load_harness(harness_b_path)

    stamp = _now_stamp_compare()
    report_dir = os.path.join(RESULTS_DIR, f"{stamp}-compare")
    os.makedirs(report_dir, exist_ok=True)

    dir_a = os.path.join(report_dir, "a")
    dir_b = os.path.join(report_dir, "b")
    os.makedirs(dir_a, exist_ok=True)
    os.makedirs(dir_b, exist_ok=True)

    results_a = run_for_compare(harness_a, taskset_dir, dir_a)
    results_b = run_for_compare(harness_b, taskset_dir, dir_b)

    by_id_a = {r.task_id: r for r in results_a}
    by_id_b = {r.task_id: r for r in results_b}
    task_ids = sorted(set(by_id_a) | set(by_id_b))

    stats_a = _stats(results_a)
    stats_b = _stats(results_b)

    fixed = sum(1 for t in task_ids if _classify_flip(by_id_a[t].verdict, by_id_b[t].verdict) == "fixed")
    broke = sum(1 for t in task_ids if _classify_flip(by_id_a[t].verdict, by_id_b[t].verdict) == "broke")

    name_a = f"{harness_a.name} v{harness_a.version}"
    name_b = f"{harness_b.name} v{harness_b.version}"
    verdict_line = (
        f"{name_b} passed {stats_b['passed']}/{stats_b['measured']} measured "
        f"({stats_b['unmeasured']} unmeasured); "
        f"{name_a} passed {stats_a['passed']}/{stats_a['measured']} measured "
        f"({stats_a['unmeasured']} unmeasured). "
        f"{name_b} fixed {fixed} task(s), broke {broke} task(s)."
    )

    task_rows = []
    for tid in task_ids:
        ra, rb = by_id_a[tid], by_id_b[tid]
        flip = _classify_flip(ra.verdict, rb.verdict)
        task_rows.append({
            "task_id": tid,
            "a_verdict": ra.verdict,
            "b_verdict": rb.verdict,
            "flip": flip,
            "a_steps": ra.steps, "b_steps": rb.steps,
            "a_seconds": round(ra.seconds, 6), "b_seconds": round(rb.seconds, 6),
            "a_tool_calls": len(ra.tool_calls), "b_tool_calls": len(rb.tool_calls),
            "a_reason": ra.reason, "b_reason": rb.reason,
            "a_stop_reason": ra.stop_reason, "b_stop_reason": rb.stop_reason,
        })

    report = {
        "report_id": stamp,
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
        "| Task | A verdict | B verdict | Flip | A steps | B steps | A seconds | B seconds | A tool calls | B tool calls | Reason A | Reason B |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in task_rows:
        lines.append(
            f"| {row['task_id']} | {row['a_verdict']} | {row['b_verdict']} | {row['flip']} | "
            f"{row['a_steps']} | {row['b_steps']} | {row['a_seconds']:.2f} | {row['b_seconds']:.2f} | "
            f"{row['a_tool_calls']} | {row['b_tool_calls']} | {row['a_reason']} | {row['b_reason']} |"
        )
    lines.append("")
    with open(os.path.join(report_dir, "comparison.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    return report_dir
