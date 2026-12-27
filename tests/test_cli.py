"""CLI: run and compare print the plain-English verdict line to stdout.

Uses temp run directories via monkeypatched RESULTS_DIR; no network, no
Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import io
import json
import os
from contextlib import redirect_stdout

import harnesslab.cli as cli
import harnesslab.compare as compare_mod
import harnesslab.runner as runner
from harnesslab.config import parse_harness, parse_task
from harnesslab.loop import run_loop
from harnesslab.sandbox import Sandbox

HARNESS = {
    "name": "h", "version": "1", "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "instructions", "tools_allowed": ["read_file"],
    "permissions": {"sandbox_only": True, "allow_write": False, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}


def _sandbox():
    import tempfile
    return Sandbox(tempfile.mkdtemp())


def _write_task(taskset_dir, task_id, answer):
    with open(os.path.join(taskset_dir, f"{task_id}.json"), "w") as fh:
        json.dump({
            "id": task_id, "prompt": "p", "setup_files": {},
            "checks": [{"type": "output_contains", "text": "done"}],
            "script": [{"type": "final", "answer": answer}],
            "required_tools": [], "write_approvals": [],
        }, fh)


def _run_cli(argv, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path))
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(argv)
    return code, buf.getvalue()


def test_run_cli_prints_verdict_line(tmp_path, monkeypatch):
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "t1", "done")
    harness_path = os.path.join(str(tmp_path), "harness.json")
    with open(harness_path, "w") as fh:
        json.dump(dict(HARNESS), fh)

    code, out = _run_cli(["run", harness_path, taskset_dir], tmp_path, monkeypatch)
    assert code == 0
    assert "passed 1/1 measured" in out
    assert "run complete:" in out


def test_compare_cli_prints_verdict_line(tmp_path, monkeypatch):
    taskset_dir = os.path.join(str(tmp_path), "tasks")
    os.makedirs(taskset_dir)
    _write_task(taskset_dir, "a", "done")
    _write_task(taskset_dir, "b", "nope")
    ha = os.path.join(str(tmp_path), "a.json")
    hb = os.path.join(str(tmp_path), "b.json")
    with open(ha, "w") as fh:
        json.dump(dict(HARNESS), fh)
    with open(hb, "w") as fh:
        json.dump(dict(HARNESS, name="h2"), fh)

    code, out = _run_cli(["compare", ha, hb, taskset_dir], tmp_path, monkeypatch)
    assert code == 0
    assert "passed" in out and "measured" in out
    assert "comparison complete:" in out
