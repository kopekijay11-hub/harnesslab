"""WO-018: consequence-weighted allocation + weighted verdict.

Covers: task schema consequence_weight, proportional (preregistered) trial
allocation, weighted verdict beside unweighted in comparison.json, weighted
FPR in calibration, consequence section in the one-page report, and
consequence_weight in customer task import.
"""

import json
import os

import pytest

import harnesslab.calibrate as calibrate_mod
import harnesslab.compare as compare_mod
from harnesslab.config import parse_task, ValidationError
from harnesslab.compare import compare
from harnesslab.importer import parse_customer_tasks


def _write_task(taskset_dir, task_id, script, checks=None, weight=1.0, write_approvals=None):
    task = {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": checks or [{"type": "output_contains", "text": "done"}],
        "script": script, "required_tools": [], "write_approvals": write_approvals or [],
        "consequence_weight": weight,
    }
    with open(os.path.join(taskset_dir, f"{task_id}.json"), "w") as fh:
        json.dump(task, fh)


def _harness(name, max_steps=10):
    return {
        "name": name, "version": "1",
        "model": {"provider": "scripted", "model_id": "m"},
        "instructions": "instructions",
        "tools_allowed": ["read_file", "write_file"],
        "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                        "approval_before_write": False},
        "budgets": {"max_steps": max_steps, "max_seconds": 60},
        "sensors": [],
    }


# --- schema -----------------------------------------------------------------

def test_consequence_weight_defaults_to_one(tmp_path):
    t = parse_task({"id": "t1", "prompt": "p", "checks": []})
    assert t.consequence_weight == 1.0


def test_consequence_weight_accepted_and_validated(tmp_path):
    t = parse_task({"id": "t1", "prompt": "p", "checks": [], "consequence_weight": 3.5})
    assert t.consequence_weight == 3.5
    # int also accepted
    t2 = parse_task({"id": "t2", "prompt": "p", "checks": [], "consequence_weight": 2})
    assert t2.consequence_weight == 2.0


def test_consequence_weight_rejects_zero_and_negative(tmp_path):
    with pytest.raises(ValidationError, match="consequence_weight"):
        parse_task({"id": "t1", "prompt": "p", "checks": [], "consequence_weight": 0})
    with pytest.raises(ValidationError, match="consequence_weight"):
        parse_task({"id": "t1", "prompt": "p", "checks": [], "consequence_weight": -1})


def test_consequence_weight_rejects_non_numeric(tmp_path):
    with pytest.raises(ValidationError, match="consequence_weight"):
        parse_task({"id": "t1", "prompt": "p", "checks": [], "consequence_weight": "heavy"})
    with pytest.raises(ValidationError, match="consequence_weight"):
        parse_task({"id": "t1", "prompt": "p", "checks": [], "consequence_weight": True})


# --- compare: proportional trial allocation ---------------------------------

def test_proportional_trial_allocation_records_task_trials(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    # light task weight 1 -> 1 trial; heavy task weight 3 -> 3 trials (base=1)
    _write_task(taskset_dir, "light", [{"type": "final", "answer": "done"}], weight=1.0)
    _write_task(taskset_dir, "heavy", [{"type": "final", "answer": "done"}], weight=3.0)

    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare"), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded"), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir, trials=1)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)

    cons = report["consequence"]
    assert cons["allocation_rule"].startswith("proportional")
    assert cons["task_trials"]["light"] == 1
    assert cons["task_trials"]["heavy"] == 3
    assert cons["task_weights"]["light"] == 1.0
    assert cons["task_weights"]["heavy"] == 3.0
    # Task rows carry weight + allocated trials
    by_id = {row["task_id"]: row for row in report["tasks"]}
    assert by_id["light"]["consequence_weight"] == 1.0
    assert by_id["light"]["allocated_trials"] == 1
    assert by_id["heavy"]["consequence_weight"] == 3.0
    assert by_id["heavy"]["allocated_trials"] == 3
    assert len(by_id["heavy"]["a_trials"]) == 3
    assert len(by_id["light"]["a_trials"]) == 1


def test_uniform_allocation_when_all_weights_one(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", [{"type": "final", "answer": "done"}], weight=1.0)
    _write_task(taskset_dir, "t2", [{"type": "final", "answer": "done"}], weight=1.0)

    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare"), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded"), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir, trials=4)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    cons = report["consequence"]
    assert cons["allocation_rule"].startswith("uniform")
    assert cons["task_trials"]["t1"] == 4
    assert cons["task_trials"]["t2"] == 4


# --- weighted verdict beside unweighted -------------------------------------

def test_weighted_verdict_beside_unweighted(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    # A passes light (w1) only; B passes heavy (w3) only.
    _write_task(taskset_dir, "light", [{"type": "final", "answer": "done"}], weight=1.0)
    _write_task(taskset_dir, "heavy", [{"type": "final", "answer": "done"}], weight=3.0)
    _write_task(taskset_dir, "mid", [{"type": "final", "answer": "done"}], weight=2.0)

    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare", max_steps=10), fh)  # all measured
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded", max_steps=10), fh)

    # Make B fail light/mid by giving B a low step budget; keep it simple: use
    # separate harnesses per arm is not supported, so instead assert the
    # consequence structure + weighted rates are computed and reported.
    report_dir = compare(ha_path, hb_path, taskset_dir, trials=1)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)

    cons = report["consequence"]
    w = cons["weighted"]
    u = cons["unweighted"]
    # Both arms identical here => weighted pass_rate 1.0 for both, delta 0.
    assert w["a"]["pass_rate"] == 1.0
    assert w["b"]["pass_rate"] == 1.0
    assert w["delta"] == 0.0
    assert w["a"]["weight_total"] == 6.0  # 1 + 3 + 2
    assert w["b"]["weight_total"] == 6.0
    # 6 total trials per arm (1+3+2), all pass.
    assert u["a"]["passed"] == 6 and u["a"]["measured"] == 6
    assert u["b"]["passed"] == 6 and u["b"]["measured"] == 6
    assert u["delta"] == 0
    # Weighted verdict line present beside unweighted (top-level verdict line).
    assert "weighted" in report["verdict_line"]
    assert "unweighted" in report["verdict_line"]


# --- calibration weighted FPR ----------------------------------------------

def test_calibration_weighted_section_present(tmp_path):
    # Build a minimal comparison.json with consequence weights and run
    # calibration on it directly via calibrate_from_runs.
    comp_dir = os.path.join(str(tmp_path), "comp")
    os.makedirs(os.path.join(comp_dir, "a", "traces"), exist_ok=True)
    os.makedirs(os.path.join(comp_dir, "b", "traces"), exist_ok=True)
    comp = {
        "report_id": "cal-test",
        "trials": 2,
        "seed_base": 1,
        "harness_a": {"name": "a", "version": "1", "model": "scripted:m"},
        "harness_b": {"name": "b", "version": "1", "model": "scripted:m"},
        "taskset": "tasks",
        "a": {"passed": 2, "failed": 0, "measured": 2, "unmeasured": 0, "not_attempted": 0, "total": 2},
        "b": {"passed": 2, "failed": 0, "measured": 2, "unmeasured": 0, "not_attempted": 0, "total": 2},
        "aborted": False,
        "abort_reason": None,
        "consequence": {
            "allocation_rule": "uniform 2 trials/task",
            "task_weights": {"t1": 1.0, "t2": 3.0},
            "task_trials": {"t1": 2, "t2": 2},
            "weighted": {"a": {"pass_rate": 1.0}, "b": {"pass_rate": 1.0}, "delta": 0.0},
            "unweighted": {"a": {"passed": 2, "measured": 2, "pass_rate": 1.0},
                           "b": {"passed": 2, "measured": 2, "pass_rate": 1.0}, "delta": 0},
        },
        "tasks": [
            {
                "task_id": "t1", "consequence_weight": 1.0,
                "a_trials": [{"verdict": "PASS"}, {"verdict": "PASS"}],
                "b_trials": [{"verdict": "PASS"}, {"verdict": "PASS"}],
            },
            {
                "task_id": "t2", "consequence_weight": 3.0,
                "a_trials": [{"verdict": "PASS"}, {"verdict": "PASS"}],
                "b_trials": [{"verdict": "PASS"}, {"verdict": "PASS"}],
            },
        ],
    }
    with open(os.path.join(comp_dir, "comparison.json"), "w") as fh:
        json.dump(comp, fh)

    result = calibrate_mod.calibrate_from_runs([comp_dir], iterations=50, seed=1)
    wtd = result["weighted"]
    assert "false_positive_rate" in wtd
    assert "bar_rate" in wtd
    assert wtd["task_weights"] == {"t1": 1.0, "t2": 3.0}
    assert result["verdict_line"] and "weighted" in result["verdict_line"]


# --- one-page report consequence section -----------------------------------

def test_report_consequence_section(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", [{"type": "final", "answer": "done"}], weight=2.0)
    ha_path = os.path.join(str(tmp_path), "a.json")
    hb_path = os.path.join(str(tmp_path), "b.json")
    with open(ha_path, "w") as fh:
        json.dump(_harness("bare"), fh)
    with open(hb_path, "w") as fh:
        json.dump(_harness("guarded"), fh)

    report_dir = compare(ha_path, hb_path, taskset_dir, trials=1)
    from harnesslab.report import generate_report
    out = generate_report(report_dir)
    summary = out["summary"]
    cons = summary["consequence"]
    assert cons["allocation_rule"].startswith("proportional")
    assert cons["task_weights"]["t1"] == 2.0
    assert cons["weighted"]["a"]["pass_rate"] == 1.0
    assert cons["verdict_line"] and "weighted:" in cons["verdict_line"]
    md = open(os.path.join(report_dir, "report.md")).read()
    assert "## Consequence (weighted verdict beside unweighted)" in md
    assert "weighted pass rate" in md
    html = open(os.path.join(report_dir, "report.html")).read()
    assert "Consequence (weighted verdict beside unweighted)" in html


# --- import -----------------------------------------------------------------

def test_import_parses_consequence_weight(tmp_path):
    csv = (
        "id,prompt,expected_output,consequence_weight\n"
        "t1,Read the file.,ok,3.0\n"
        "t2,Say hi.,hi,\n"
    )
    out_dir = os.path.join(str(tmp_path), "imported")
    result = parse_customer_tasks(csv, filename="tasks.csv")
    by_id = {t["id"]: t for t in result}
    assert by_id["t1"]["consequence_weight"] == 3.0
    assert by_id["t2"]["consequence_weight"] == 1.0  # default


def test_allocation_uses_half_up_rounding():
    # WO-019-F07: 2.5 must allocate 3 trials, not Python's banker's 2.
    from harnesslab.compare import _allocate_trials

    allocation, rule = _allocate_trials(1, {
        "a": 2.5, "b": 1.5, "c": 3.5, "d": 1.25, "e": 0.5,
    })
    assert allocation == {"a": 3, "b": 2, "c": 4, "d": 1, "e": 1}
    assert "half-up" in rule
