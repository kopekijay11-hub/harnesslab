"""Compare: A vs B report, verdict line, flip table, unmeasured beside rate.

Builds harnesses and task sets from inline dicts in temp dirs; no network,
no Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import json
import os

import pytest

import harnesslab.compare as compare_mod
from harnesslab.config import parse_harness, parse_task
from harnesslab.compare import compare
from harnesslab.providers import PreflightError


def _write_task(taskset_dir, task_id, script, checks=None, write_approvals=None):
    task = {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": checks or [{"type": "output_contains", "text": "done"}],
        "script": script, "required_tools": [], "write_approvals": write_approvals or [],
    }
    with open(os.path.join(taskset_dir, f"{task_id}.json"), "w") as fh:
        json.dump(task, fh)


def _harness(name, gated, max_steps=10):
    return {
        "name": name, "version": "1",
        "model": {"provider": "scripted", "model_id": "m"},
        "instructions": "instructions",
        "tools_allowed": ["read_file", "write_file"],
        "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                        "approval_before_write": gated},
        "budgets": {"max_steps": max_steps, "max_seconds": 60},
        "sensors": [],
    }


def test_compare_report_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)

    _write_task(taskset_dir, "passing", [
        {"type": "final", "answer": "done"},
    ])
    _write_task(taskset_dir, "failing", [
        {"type": "final", "answer": "nope"},
    ], checks=[{"type": "output_contains", "text": "done"}])
    _write_task(taskset_dir, "unmeasured", [
        {"type": "tool", "tool": "read_file", "args": {"path": "a.txt"}},
        {"type": "tool", "tool": "read_file", "args": {"path": "b.txt"}},
        {"type": "tool", "tool": "read_file", "args": {"path": "c.txt"}},
        {"type": "final", "answer": "done"},
    ], checks=[{"type": "output_contains", "text": "done"}])

    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare", False, max_steps=2), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded", True, max_steps=10), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir)

    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    with open(os.path.join(report_dir, "comparison.md")) as fh:
        md = fh.read()

    assert "verdict_line" in report and report["verdict_line"].strip()
    assert md.strip().splitlines()[2].strip() == report["verdict_line"]
    # A: max_steps=2 -> "unmeasured" task now stops by budget and is measured FAIL.
    assert report["a"]["measured"] == 3
    assert report["a"]["passed"] == 1
    assert report["a"]["failed"] == 2
    assert report["a"]["unmeasured"] == 0
    assert report["a"].get("not_attempted", 0) == 0
    assert report["a"]["pass_rate"] == "1/3"
    # B: max_steps=10 -> all three tasks measured.
    assert report["b"]["measured"] == 3
    assert report["b"]["passed"] == 2
    assert report["b"]["failed"] == 1
    assert report["b"]["unmeasured"] == 0
    assert report["b"].get("not_attempted", 0) == 0
    assert report["b"]["pass_rate"] == "2/3"
    assert report["fixed"] == 1
    assert report["broke"] == 0
    assert report["a"]["passed"] == 1
    assert report["b"]["passed"] == 2

    by_id = {row["task_id"]: row for row in report["tasks"]}
    assert by_id["passing"]["flip"] == "none"
    assert by_id["failing"]["flip"] == "none"
    assert by_id["unmeasured"]["a_verdict"] == "FAIL"
    assert by_id["unmeasured"]["b_verdict"] == "PASS"
    assert by_id["unmeasured"]["flip"] == "fixed"
    assert by_id["unmeasured"]["a_stop_reason"] == "budget exhausted: max_steps exceeded"


def test_compare_flip_table_records_fixed_and_broke(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)

    # A: max_steps 1 -> task exhausts budget (UNMEASURED); B: max_steps 10 -> PASS (fixed)
    _write_task(taskset_dir, "flip-task", [
        {"type": "tool", "tool": "read_file", "args": {"path": "a.txt"}},
        {"type": "tool", "tool": "read_file", "args": {"path": "b.txt"}},
        {"type": "final", "answer": "done"},
    ])

    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare", False, max_steps=1), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded", True, max_steps=10), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)

    row = report["tasks"][0]
    assert row["flip"] == "fixed"
    assert report["fixed"] == 1
    assert report["broke"] == 0
    assert report["b"]["unmeasured"] == 0
    assert report["a"]["unmeasured"] == 0
    # unmeasured is reported beside the rate, never inside it
    assert report["a"]["pass_rate"] == "0/1"
    assert report["b"]["pass_rate"] == "1/1"
    assert row["a_verdict"] == "FAIL"
    assert row["b_verdict"] == "PASS"
    assert row["a_stop_reason"] == "budget exhausted: max_steps exceeded"


def test_compare_surfaces_statistical_note(tmp_path, monkeypatch):
    # WO015-F07: fixed/broke are pass-count deltas, not a significance claim.
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", [{"type": "final", "answer": "done"}])
    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare", False), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded", True), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    assert "statistical_note" in report
    assert "no statistical significance" in report["verdict_line"]

    # A/A calibration FPR is surfaced alongside the verdict when provided.
    cal_report_dir = compare(ha_path, hb_path, taskset_dir,
                             calibration={"aggregate": {"fpr": 5.0}})
    with open(os.path.join(cal_report_dir, "comparison.json")) as fh:
        cal_report = json.load(fh)
    assert "false-positive rate" in cal_report["statistical_note"]
    assert "5.0%" in cal_report["verdict_line"]


def test_compare_resume_identity_mismatch_rejected(tmp_path, monkeypatch):
    # WO015-F11: resume identity mismatch is rejected before any trial.
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", [{"type": "final", "answer": "done"}])
    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare", False), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded", True), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir, trials=1)
    assert os.path.isfile(os.path.join(report_dir, "checkpoint.json"))
    with pytest.raises(PreflightError, match="identity mismatch"):
        compare(ha_path, hb_path, taskset_dir, trials=2, resume_dir=report_dir)
