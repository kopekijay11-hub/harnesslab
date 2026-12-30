"""WO-020 LOW: validate --trials >= 1 (CLI exit 2, engine ValidationError).

Zero/negative trials previously produced an exit-0 empty 0/0 report.
"""

import json
import os

import pytest

import harnesslab.cli as cli_mod
import harnesslab.compare as compare_mod
from harnesslab.compare import compare
from harnesslab.config import ValidationError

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
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    }
    with open(ts / "t1.json", "w") as fh:
        json.dump(task, fh)
    ha, hb = tmp_path / "a.json", tmp_path / "b.json"
    for p in (ha, hb):
        with open(p, "w") as fh:
            json.dump(HARNESS, fh)
    return str(ha), str(hb), str(ts)


def test_compare_rejects_nonpositive_trials(tmp_path):
    ha, hb, ts = _setup(tmp_path)
    for trials in (0, -1):
        with pytest.raises(ValidationError, match="trials"):
            compare(ha, hb, ts, trials=trials)


def test_cli_rejects_nonpositive_trials_with_exit_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    ha, hb, ts = _setup(tmp_path)
    for trials in ("0", "-1"):
        rc = cli_mod.main(["compare", ha, hb, ts, "--trials", trials])
        assert rc == 2
        err = capsys.readouterr().err
        assert "must be >= 1" in err
    # No comparison report was produced for the invalid invocations.
    runs_dir = tmp_path / "runs"
    if runs_dir.exists():
        assert list(runs_dir.iterdir()) == []


def test_cli_accepts_valid_trials(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    ha, hb, ts = _setup(tmp_path)
    rc = cli_mod.main(["compare", ha, hb, ts, "--trials", "1"])
    assert rc == 0
    assert "comparison complete" in capsys.readouterr().out
