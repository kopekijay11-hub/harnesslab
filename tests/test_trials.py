"""Trials machinery: K trials per task per arm, paired seeds, aggregate.

Hermetic: scripted provider, temp dirs, no network, no Ollama, no corpus.
"""

import json
import os

import pytest

import harnesslab.compare as compare_mod
import harnesslab.runner as runner_mod
from harnesslab.config import parse_harness, parse_task
from harnesslab.loop import run_loop
from harnesslab.providers import ScriptedProvider
from harnesslab.sandbox import Sandbox

SEED_BASE = 20261227

HARNESS = {
    "name": "h", "version": "1", "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "instructions", "tools_allowed": ["read_file"],
    "permissions": {"sandbox_only": True, "allow_write": False, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}


def _task(task_id, script, checks=None, required_tools=None, write_approvals=None):
    return {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": checks or [{"type": "output_contains", "text": "done"}],
        "script": script,
        "required_tools": required_tools or [],
        "write_approvals": write_approvals or [],
    }


def test_trials_aggregation_per_task_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    for tid, script in [("t1", [{"type": "final", "answer": "done"}]),
                        ("t2", [{"type": "final", "answer": "nope"}])]:
        with open(os.path.join(taskset_dir, f"{tid}.json"), "w") as fh:
            json.dump(_task(tid, script), fh)
    ha = os.path.join(str(tmp_path), "a.json")
    hb = os.path.join(str(tmp_path), "b.json")
    with open(ha, "w") as fh:
        json.dump(HARNESS, fh)
    with open(hb, "w") as fh:
        json.dump(dict(HARNESS, name="b"), fh)

    report_dir = compare_mod.compare(ha, hb, taskset_dir, trials=3)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)

    assert report["trials"] == 3
    assert report["a"]["total"] == 6
    assert report["a"]["measured"] == 6
    assert report["a"]["passed"] == 3
    assert report["a"]["failed"] == 3
    assert report["a"]["unmeasured"] == 0
    assert report["b"]["passed"] == 3
    assert report["b"]["failed"] == 3

    by_id = {row["task_id"]: row for row in report["tasks"]}
    assert by_id["t1"]["a_passed"] == 3
    assert by_id["t1"]["a_measured"] == 3
    assert by_id["t1"]["b_passed"] == 3
    assert by_id["t2"]["a_passed"] == 0
    assert by_id["t2"]["a_measured"] == 3
    assert by_id["t1"]["flip"] == "none"
    assert by_id["t2"]["flip"] == "none"


def test_paired_seeds_identical_both_arms(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    with open(os.path.join(taskset_dir, "t1.json"), "w") as fh:
        json.dump(_task("t1", [{"type": "final", "answer": "done"}]), fh)
    ha = os.path.join(str(tmp_path), "a.json")
    hb = os.path.join(str(tmp_path), "b.json")
    with open(ha, "w") as fh:
        json.dump(HARNESS, fh)
    with open(hb, "w") as fh:
        json.dump(dict(HARNESS, name="b"), fh)

    report_dir = compare_mod.compare(ha, hb, taskset_dir, trials=2,
                                     seed_base=SEED_BASE)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)

    assert report["seed_base"] == SEED_BASE
    row = report["tasks"][0]
    assert row["a_trials"][0]["seed"] == SEED_BASE + 0 * 100 + 0
    assert row["a_trials"][1]["seed"] == SEED_BASE + 0 * 100 + 1
    assert row["b_trials"][0]["seed"] == SEED_BASE + 0 * 100 + 0
    assert row["b_trials"][1]["seed"] == SEED_BASE + 0 * 100 + 1
    assert row["a_trials"][0]["seed"] == row["b_trials"][0]["seed"]
    assert row["a_trials"][1]["seed"] == row["b_trials"][1]["seed"]


def test_k1_regression_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    with open(os.path.join(taskset_dir, "t1.json"), "w") as fh:
        json.dump(_task("t1", [{"type": "final", "answer": "done"}]), fh)
    ha = os.path.join(str(tmp_path), "a.json")
    hb = os.path.join(str(tmp_path), "b.json")
    with open(ha, "w") as fh:
        json.dump(HARNESS, fh)
    with open(hb, "w") as fh:
        json.dump(dict(HARNESS, name="b"), fh)

    r1 = compare_mod.compare(ha, hb, taskset_dir, trials=1)
    r2 = compare_mod.compare(ha, hb, taskset_dir)
    with open(os.path.join(r1, "comparison.json")) as fh:
        rep1 = json.load(fh)
    with open(os.path.join(r2, "comparison.json")) as fh:
        rep2 = json.load(fh)
    assert rep1["a"]["passed"] == rep2["a"]["passed"]
    assert rep1["a"]["measured"] == rep2["a"]["measured"]
    assert rep1["a"]["unmeasured"] == rep2["a"]["unmeasured"]
    assert rep1["b"]["passed"] == rep2["b"]["passed"]
    assert rep1["fixed"] == rep2["fixed"]
    assert rep1["broke"] == rep2["broke"]
    assert rep1["trials"] == 1
    assert rep2["trials"] == 1


def test_temperature_and_seed_recorded_in_trace(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_mod, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS))
    task = parse_task(_task("t1", [{"type": "final", "answer": "done"}]))
    run_dir = os.path.join(str(tmp_path), "run1")
    os.makedirs(run_dir, exist_ok=True)
    provider = ScriptedProvider(task.script)
    runner_mod.run_task(harness, task, run_dir, 0, trial_index=2,
                        provider=provider, temperature=0.7,
                        seed=SEED_BASE + 0 * 100 + 2)
    trace_files = [f for f in os.listdir(os.path.join(run_dir, "traces")) if f.endswith(".json")]
    assert len(trace_files) == 1
    assert "trial2" in trace_files[0]
    with open(os.path.join(run_dir, "traces", trace_files[0])) as fh:
        trace = json.load(fh)
    assert trace["temperature"] == 0.7
    assert trace["seed"] == SEED_BASE + 0 * 100 + 2
    assert trace["trial"] == 2


def test_scripted_provider_mixes_seed_temperature_into_answer():
    # WO015-F04: temperature/seed must no longer be ignored by design; they mix
    # a deterministic per-trial suffix into the final answer so trials are
    # meaningful on the scripted path. With no knobs, output is unchanged.
    base = [{"type": "final", "answer": "done"}]
    p_none = ScriptedProvider(list(base))
    r_none = p_none.next("ctx", temperature=None, seed=None)
    assert r_none.text == "done"
    p_s1 = ScriptedProvider(list(base))
    r_s1 = p_s1.next("ctx", temperature=0.7, seed=1)
    p_s2 = ScriptedProvider(list(base))
    r_s2 = p_s2.next("ctx", temperature=0.7, seed=2)
    assert r_s1.text.startswith("done") and r_s1.text != "done"
    assert r_s1.text != r_s2.text
    # same seed/temperature is deterministic across providers
    p_s1b = ScriptedProvider(list(base))
    r_s1b = p_s1b.next("ctx", temperature=0.7, seed=1)
    assert r_s1b.text == r_s1.text


def test_aggregate_verdict_line_plain_style(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    with open(os.path.join(taskset_dir, "t1.json"), "w") as fh:
        json.dump(_task("t1", [{"type": "final", "answer": "done"}]), fh)
    ha = os.path.join(str(tmp_path), "a.json")
    hb = os.path.join(str(tmp_path), "b.json")
    with open(ha, "w") as fh:
        json.dump(dict(HARNESS, name="bare", version="1.0.0"), fh)
    with open(hb, "w") as fh:
        json.dump(dict(HARNESS, name="guarded", version="1.0.0"), fh)

    report_dir = compare_mod.compare(ha, hb, taskset_dir, trials=2)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    line = report["verdict_line"]
    assert line.startswith("guarded v1.0.0 passed ")
    assert " measured (" in line
    assert " unmeasured" in line
    assert "not attempted" in line
    assert " bare v1.0.0 passed " in line
    assert " fixed 0 task(s), broke 0 task(s)." in line
