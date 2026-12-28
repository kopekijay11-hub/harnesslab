"""Failure-to-eval capture.

Captures a FAIL task from a trace as a new task JSON in an output taskset,
preserving prompt/setup_files/checks/script/required_tools/approval decision
plus a provenance block. Refuses PASS tasks, UNMEASURED tasks, overwrites,
and traces missing reconstruction fields. Accepts scripted and ollama (or
any provider) traces that carry a script to replay. Applies a dedupe rule:
task_id + sha256 of the captured artifact; a duplicate is logged and skipped,
never overwritten.
"""

from __future__ import annotations

import hashlib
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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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

    if trace.get("verdict") == "PASS":
        raise CaptureError(
            f"refusing to capture PASS task {task_id!r}: only FAIL tasks can be captured")
    if trace.get("verdict") == "UNMEASURED":
        raise CaptureError(
            f"refusing to capture UNMEASURED task {task_id!r}: only FAIL tasks can be captured")

    if not trace.get("script"):
        raise CaptureError(
            f"refusing to capture {task_id!r}: trace has no script to replay")

    if capture_id is None:
        date = datetime.now(timezone.utc).strftime("%Y%m%d")
        capture_id = f"{task_id}-captured-{date}"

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

    artifact_bytes = json.dumps(captured_task, indent=2).encode("utf-8")
    artifact_sha = _sha256_bytes(artifact_bytes)

    # Dedupe: task_id + artifact sha256 key. Skip (never overwrite) if any
    # existing captured file shares this key.
    os.makedirs(out_dir, exist_ok=True)
    for name in sorted(os.listdir(out_dir)):
        if not name.endswith(".json"):
            continue
        existing_path = os.path.join(out_dir, name)
        try:
            with open(existing_path, "r", encoding="utf-8") as efh:
                existing = json.load(efh)
        except (OSError, ValueError):
            continue
        existing_id = existing.get("id", "") or ""
        if not (existing_id == task_id or existing_id.startswith(task_id + "-")):
            continue
        existing_bytes = json.dumps(existing, indent=2).encode("utf-8")
        if _sha256_bytes(existing_bytes) == artifact_sha:
            plain_english = (
                f"deduped {task_id!r} as {capture_id!r}: identical artifact already "
                f"captured at {existing_path}")
            return {"plain_english": plain_english, "task_path": existing_path,
                    "task": existing, "deduped": True}

    out_path = os.path.join(out_dir, f"{capture_id}.json")
    if os.path.exists(out_path):
        raise CaptureError(f"refusing to overwrite existing task file: {out_path}")

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(artifact_bytes.decode("utf-8"))

    plain_english = (
        f"captured {task_id!r} as {capture_id!r} "
        f"(original verdict {trace.get('verdict')}, {harness_info.get('name')} "
        f"v{harness_info.get('version')}) -> {out_path}"
    )
    return {"plain_english": plain_english, "task_path": out_path, "task": captured_task,
            "deduped": False}


class CaptureError(Exception):
    """Raised when capture must refuse with a clear message."""
