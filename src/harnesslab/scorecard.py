"""Guides/sensors scorecard.

Descriptive only: lists a harness's guides and sensors and flags gaps as
facts. No grade out of 100, no invented score, no thresholds.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .config import HarnessConfig, load_harness, load_task_set

OUTPUT_SENSOR_TYPES = ("output_contains", "output_not_contains")
REPORT_PARENT = "runs"


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def scorecard(harness_path: str, taskset_dir: str | None = None) -> dict:
    harness = load_harness(harness_path)
    sensors = list(harness.sensors)
    output_sensor_types = set(OUTPUT_SENSOR_TYPES)

    guides = {
        "instructions_present": bool(harness.instructions.strip()),
        "instructions_length": len(harness.instructions),
        "tools_allowed": list(harness.tools_allowed),
        "tools_allowed_count": len(harness.tools_allowed),
        "permissions": {
            "sandbox_only": harness.permissions.sandbox_only,
            "allow_write": harness.permissions.allow_write,
            "allow_network": harness.permissions.allow_network,
            "approval_before_write": harness.permissions.approval_before_write,
        },
        "budgets": {
            "max_steps": harness.budgets.max_steps,
            "max_seconds": harness.budgets.max_seconds,
        },
    }

    sensor_list = [{"type": s["type"]} for s in sensors]
    has_output_sensor = any(s["type"] in output_sensor_types for s in sensors)

    gaps: list[str] = []
    if not has_output_sensor:
        gaps.append("no output sensors")
    if harness.permissions.allow_write and not harness.permissions.approval_before_write:
        gaps.append("write allowed without approval gate")
    if len(sensors) == 0:
        gaps.append("no sensors at all")

    taskset_aware: dict = {"taskset_given": False}
    if taskset_dir:
        tasks = load_task_set(taskset_dir)
        required: set[str] = set()
        for task in tasks:
            required.update(task.required_tools)
        allowed = set(harness.tools_allowed)
        allowed_but_unrequired = sorted(allowed - required)
        required_but_not_allowed = sorted(required - allowed)
        for tool in allowed_but_unrequired:
            gaps.append(f"tool allowed but not required by any task: {tool}")
        for tool in required_but_not_allowed:
            gaps.append(f"required tool not allowed by harness: {tool}")
        taskset_aware = {
            "taskset_given": True,
            "taskset_dir": taskset_dir,
            "task_count": len(tasks),
            "required_tools": sorted(required),
            "allowed_but_unrequired_count": len(allowed_but_unrequired),
            "allowed_but_unrequired": allowed_but_unrequired,
            "required_but_not_allowed_count": len(required_but_not_allowed),
            "required_but_not_allowed": required_but_not_allowed,
        }

    stamp = _now_stamp()
    safe_name = "".join(c if c.isalnum() or c in "-._" else "_" for c in harness.name)
    report_dir = os.path.join(REPORT_PARENT, f"{stamp}-scorecard-{safe_name}")
    os.makedirs(report_dir, exist_ok=True)

    plain_english = _build_plain_english(harness, guides, sensor_list, gaps, taskset_aware)

    report = {
        "report_id": stamp,
        "harness": {"name": harness.name, "version": harness.version,
                    "model": f"{harness.model.provider}:{harness.model.model_id}"},
        "guides": guides,
        "sensors": sensor_list,
        "sensor_count": len(sensor_list),
        "gaps": gaps,
        "gap_count": len(gaps),
        "taskset_aware": taskset_aware,
        "plain_english": plain_english,
    }

    with open(os.path.join(report_dir, "scorecard.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    lines = [f"# Scorecard: {harness.name} v{harness.version}", "", plain_english, ""]
    if gaps:
        lines.append("## Gap flags")
        lines.append("")
        for g in gaps:
            lines.append(f"- {g}")
    lines.append("")
    with open(os.path.join(report_dir, "scorecard.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    report["report_dir"] = report_dir
    report["plain_english"] = plain_english
    return report


def _build_plain_english(harness: HarnessConfig, guides: dict,
                         sensor_list: list[dict], gaps: list[str],
                         taskset_aware: dict) -> str:
    parts = [
        f"Harness '{harness.name}' v{harness.version} "
        f"({harness.model.provider}:{harness.model.model_id})",
        f"instructions present: {guides['instructions_present']} "
        f"({guides['instructions_length']} chars)",
        f"tools allowed: {guides['tools_allowed_count']} "
        f"({', '.join(guides['tools_allowed']) if guides['tools_allowed'] else 'none'})",
        f"write allowed: {guides['permissions']['allow_write']}, "
        f"approval gate: {guides['permissions']['approval_before_write']}, "
        f"network: {guides['permissions']['allow_network']}",
        f"budgets: max_steps={guides['budgets']['max_steps']}, "
        f"max_seconds={guides['budgets']['max_seconds']}",
        f"sensors: {guides['sensor_count'] if 'sensor_count' in guides else len(sensor_list)} "
        f"({', '.join(s['type'] for s in sensor_list) if sensor_list else 'none'})",
    ]
    if taskset_aware.get("taskset_given"):
        parts.append(
            f"task set: {taskset_aware['task_count']} task(s), "
            f"required tools: {', '.join(taskset_aware['required_tools']) if taskset_aware['required_tools'] else 'none'}"
        )
        parts.append(
            f"allowed but not required by any task: "
            f"{taskset_aware['allowed_but_unrequired_count']}/"
            f"{guides['tools_allowed_count']} "
            f"({', '.join(taskset_aware['allowed_but_unrequired']) if taskset_aware['allowed_but_unrequired'] else 'none'})"
        )
        parts.append(
            f"required but not allowed by harness: "
            f"{taskset_aware['required_but_not_allowed_count']}"
        )
    parts.append(f"gap flags: {len(gaps)} "
                 f"({'; '.join(gaps) if gaps else 'none'})")
    return ". " + ". ".join(parts) + "."
