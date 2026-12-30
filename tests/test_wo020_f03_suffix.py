"""WO-020 F03: the scripted trial suffix must be off by default.

A default compare/run must not mutate scripted answers with a
" [trial:...]" suffix, so output_not_contains/exact-answer checks are not
spuriously failed. Explicit --temperature/--seed-base still apply the suffix.
"""

import json
import os

import pytest

import harnesslab.cli as cli_mod
import harnesslab.compare as compare_mod
from harnesslab.compare import compare


HARNESS = {
    "name": "scripted", "version": "1",
    "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "instructions",
    "tools_allowed": [],
    "permissions": {"sandbox_only": True, "allow_write": False,
                    "allow_network": False, "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 30},
    "sensors": [],
}


def _setup(tmp_path):
    ts = tmp_path / "tasks"
    ts.mkdir()
    task = {
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_not_contains", "text": "trial:"}],
        "script": [{"type": "final", "answer": "clean"}],
        "required_tools": [], "write_approvals": [],
    }
    with open(ts / "t1.json", "w") as fh:
        json.dump(task, fh)
    ha = tmp_path / "a.json"
    hb = tmp_path / "b.json"
    for p in (ha, hb):
        with open(p, "w") as fh:
            json.dump(HARNESS, fh)
    return str(ha), str(hb), str(ts)


def _final_answers(run_dir):
    answers = []
    traces_dir = os.path.join(run_dir, "a", "traces")
    if os.path.isdir(traces_dir):
        for name in sorted(os.listdir(traces_dir)):
            if name.endswith(".json"):
                with open(os.path.join(traces_dir, name)) as fh:
                    answers.append(json.load(fh).get("final_answer", ""))
    return answers


def test_default_compare_does_not_append_scripted_suffix(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    ha, hb, ts = _setup(tmp_path)
    report_dir = compare(ha, hb, ts, trials=1)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    assert report["a"]["passed"] == 1 and report["b"]["passed"] == 1
    assert report["a"]["failed"] == 0 and report["b"]["failed"] == 0
    assert report["seed_base"] is None
    answers = _final_answers(report_dir)
    assert answers == ["clean"]


def test_explicit_temperature_still_applies_suffix(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    ha, hb, ts = _setup(tmp_path)
    report_dir = compare(ha, hb, ts, trials=1, temperature=0.7, seed_base=1)
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    # The explicit knob is honest: the suffix is appended and the forbidden
    # token now fails, proving the knob is not silently ignored.
    assert report["a"]["passed"] == 0 and report["b"]["passed"] == 0
    assert any("trial:" in a for a in _final_answers(report_dir))


def test_cli_default_has_no_suffix(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    ha, hb, ts = _setup(tmp_path)
    rc = cli_mod.main(["compare", ha, hb, ts, "--trials", "1"])
    assert rc == 0
    runs = sorted(p for p in os.listdir(str(tmp_path / "runs")))
    assert runs
    report_dir = os.path.join(str(tmp_path / "runs"), runs[-1])
    with open(os.path.join(report_dir, "comparison.json")) as fh:
        report = json.load(fh)
    assert report["a"]["passed"] == 1 and report["b"]["passed"] == 1
    assert _final_answers(report_dir) == ["clean"]
