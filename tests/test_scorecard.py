"""Scorecard: gap flags fire / do not fire; taskset-aware counts; no grade.

Builds harnesses from inline dicts written to temp files; task sets from
inline dicts. No network, no Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import json
import os

import pytest

import harnesslab.scorecard as scorecard_mod
from harnesslab.config import parse_harness
from harnesslab.scorecard import scorecard

BASE_HARNESS = {
    "name": "score-h", "version": "1",
    "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "do the thing",
    "tools_allowed": ["read_file", "write_file", "list_dir", "run_command", "calculator"],
    "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}


def _write_harness(tmp_path, data):
    path = os.path.join(str(tmp_path), "harness.json")
    with open(path, "w") as fh:
        json.dump(data, fh)
    return path


def _write_task(taskset_dir, task_id, required_tools):
    with open(os.path.join(taskset_dir, f"{task_id}.json"), "w") as fh:
        json.dump({
            "id": task_id, "prompt": "p", "setup_files": {},
            "checks": [{"type": "output_contains", "text": "done"}],
            "script": [{"type": "final", "answer": "done"}],
            "required_tools": required_tools, "write_approvals": [],
        }, fh)


def test_no_output_sensors_flag_fires(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    assert "no output sensors" in report["gaps"]
    assert report["gap_count"] >= 1


def test_no_output_sensors_flag_does_not_fire(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS, sensors=[{"type": "output_contains", "text": "x"}])
    report = scorecard(_write_harness(tmp_path, data))
    assert "no output sensors" not in report["gaps"]


def test_write_without_approval_gate_fires(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    assert "write allowed without approval gate" in report["gaps"]


def test_write_without_approval_gate_does_not_fire_when_gated(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS, **{"permissions": {"sandbox_only": True, "allow_write": True,
                          "allow_network": False, "approval_before_write": True}})
    report = scorecard(_write_harness(tmp_path, data))
    assert "write allowed without approval gate" not in report["gaps"]


def test_write_not_allowed_no_gate_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS, **{"permissions": {"sandbox_only": True, "allow_write": False,
                          "allow_network": False, "approval_before_write": False}})
    report = scorecard(_write_harness(tmp_path, data))
    assert "write allowed without approval gate" not in report["gaps"]


def test_no_sensors_flag_fires(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    assert "no sensors at all" in report["gaps"]


def test_no_sensors_flag_does_not_fire(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS, sensors=[{"type": "file_exists", "path": "a.txt"}])
    report = scorecard(_write_harness(tmp_path, data))
    assert "no sensors at all" not in report["gaps"]


def test_taskset_allowed_but_not_required_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", ["read_file", "write_file", "run_command", "calculator"])
    data = dict(BASE_HARNESS)  # list_dir allowed but not required
    report = scorecard(_write_harness(tmp_path, data), taskset_dir=taskset_dir)
    aware = report["taskset_aware"]
    assert aware["taskset_given"] is True
    assert aware["task_count"] == 1
    assert aware["allowed_but_unrequired"] == ["list_dir"]
    assert aware["allowed_but_unrequired_count"] == 1
    assert any("list_dir" in g for g in report["gaps"])


def test_taskset_required_but_not_allowed_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", ["calculator"])
    data = dict(BASE_HARNESS, **{"tools_allowed": ["read_file"]})
    report = scorecard(_write_harness(tmp_path, data), taskset_dir=taskset_dir)
    aware = report["taskset_aware"]
    assert "calculator" in aware["required_but_not_allowed"]
    assert aware["required_but_not_allowed_count"] == 1
    assert any("calculator" in g for g in report["gaps"])


def test_taskset_aware_flags_absent_without_taskset(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    assert report["taskset_aware"]["taskset_given"] is False


def test_no_numeric_grade_in_output(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    text = report["plain_english"]
    md_path = os.path.join(report["report_dir"], "scorecard.md")
    with open(md_path) as fh:
        md = fh.read()
    for t in (text, md):
        assert "/100" not in t
        assert "grade" not in t.lower()
        assert "score out of" not in t.lower()


def test_report_files_written(tmp_path, monkeypatch):
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path))
    data = dict(BASE_HARNESS)
    report = scorecard(_write_harness(tmp_path, data))
    assert os.path.exists(os.path.join(report["report_dir"], "scorecard.json"))
    assert os.path.exists(os.path.join(report["report_dir"], "scorecard.md"))
    assert report["plain_english"].strip()
    with open(os.path.join(report["report_dir"], "scorecard.json")) as fh:
        j = json.load(fh)
    assert j["plain_english"] == report["plain_english"]
    assert j["gap_count"] == len(j["gaps"])
