"""Failure-to-eval capture.

Captures a FAIL or UNMEASURED task from a trace as a new task JSON in an
output taskset, preserving prompt/setup_files/checks/script/required_tools/
approval decision plus a provenance block. Refuses PASS tasks, overwrites,
traces missing reconstruction fields, and non-scripted traces with no
script to replay.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

REQUIRED_TRACE_FIELDS = [
    "task_id", "verdict", "stop_reason", "prompt", "setup_files",
    "checks_declared", "script", "required_tools", "write_approvals",
    "harness",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_trace(run_dir: str, task_id: str) -> str | None:
    traces_dir = os.path.join(run_dir, "traces")
    if not os.path.isdir(traces_dir):
        return None
    for name in sorted(os.listdir(traces_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(traces_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                trace = json.load(fh)
        except (OSError, ValueError):
            continue
        if trace.get("task_id") == task_id:
            return path
    return None


def capture(run_dir: str, task_id: str, out_dir: str,
            capture_id: str | None = None) -> dict:
    trace_path = _find_trace(run_dir, task_id)
    if trace_path is None:
        raise CaptureError(f"no trace found for task {task_id!r} in {run_dir}")

    with open(trace_path, "r", encoding="utf-8") as fh:
        trace = json.load(fh)

    missing = [f for f in REQUIRED_TRACE_FIELDS if f not in trace]
    if missing:
        raise CaptureError(
            f"trace {trace_path} is missing reconstruction fields: {', '.join(missing)}")

    harness_info = trace.get("harness") or {}
    provider = (harness_info.get("model") or "").split(":")[0]

    if trace.get("verdict") == "PASS":
        raise CaptureError(
            f"refusing to capture PASS task {task_id!r}: only FAIL or UNMEASURED tasks can be captured")

    if provider != "scripted" or not trace.get("script"):
        raise CaptureError(
            f"refusing to capture {task_id!r}: non-scripted trace has no script to replay")

    if capture_id is None:
        date = datetime.now(timezone.utc).strftime("%Y%m%d")
        capture_id = f"{task_id}-captured-{date}"

    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{capture_id}.json")
    if os.path.exists(out_path):
        raise CaptureError(f"refusing to overwrite existing task file: {out_path}")

    captured_task = {
        "id": capture_id,
        "prompt": trace["prompt"],
        "setup_files": trace["setup_files"],
        "checks": trace["checks_declared"],
        "script": trace["script"],
        "required_tools": trace["required_tools"],
        "write_approvals": trace["write_approvals"],
        "provenance": {
            "source_run_dir": run_dir,
            "trace_path": trace_path,
            "original_verdict": trace.get("verdict"),
            "original_reason": trace.get("reason"),
            "stop_reason": trace.get("stop_reason"),
            "harness_name": harness_info.get("name"),
            "harness_version": harness_info.get("version"),
            "harness_model": harness_info.get("model"),
            "capture_date": _now_iso(),
        },
    }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(captured_task, fh, indent=2)

    plain_english = (
        f"captured {task_id!r} as {capture_id!r} "
        f"(original verdict {trace.get('verdict')}, {harness_info.get('name')} "
        f"v{harness_info.get('version')}) -> {out_path}"
    )
    return {"plain_english": plain_english, "task_path": out_path, "task": captured_task}


class CaptureError(Exception):
    """Raised when capture must refuse with a clear message."""
