"""Runner: trace writing and summary counts.

Uses temp run directories via monkeypatched RESULTS_DIR; no network, no
Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import json
import os

import pytest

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


def test_run_task_writes_trace_and_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    })
    run_dir = os.path.join(str(tmp_path), "run1")
    os.makedirs(run_dir, exist_ok=True)
    result = runner.run_task(harness, task, run_dir, 0)
    runner.write_summary(run_dir, harness, ".", [result], "taskset")

    trace_files = [f for f in os.listdir(os.path.join(run_dir, "traces")) if f.endswith(".json")]
    assert len(trace_files) == 1
    with open(os.path.join(run_dir, "traces", trace_files[0])) as fh:
        trace = json.load(fh)
    for key in ("task_id", "verdict", "reason", "stop_reason", "steps", "seconds",
                "final_answer", "context_summary", "tool_calls", "permission_events",
                "approval_events", "checks"):
        assert key in trace, key
    assert trace["verdict"] == "PASS"
    assert trace["stop_reason"] is None

    with open(os.path.join(run_dir, "summary.json")) as fh:
        summary = json.load(fh)
    assert summary["passed"] == 1
    assert summary["failed"] == 0
    assert summary["unmeasured"] == 0
    assert summary["pass_rate"] == "1/1"
    assert summary["measured"] == 1
    assert summary["tasks"][0]["stop_reason"] is None
    assert os.path.exists(os.path.join(run_dir, "summary.md"))


def test_summary_counts_budget_stop_is_measured(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS, **{"budgets": {"max_steps": 1, "max_seconds": 60}}))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_not_contains", "text": "done"}],
        "script": [
            {"type": "tool", "tool": "read_file", "args": {"path": "a.txt"}},
            {"type": "tool", "tool": "read_file", "args": {"path": "b.txt"}},
            {"type": "final", "answer": "done"},
        ],
        "required_tools": [], "write_approvals": [],
    })
    run_dir = os.path.join(str(tmp_path), "run2")
    os.makedirs(run_dir, exist_ok=True)
    result = runner.run_task(harness, task, run_dir, 0)
    runner.write_summary(run_dir, harness, ".", [result], "taskset")
    assert result.verdict == "PASS"
    assert result.stop_reason == "budget exhausted: max_steps exceeded"
    with open(os.path.join(run_dir, "summary.json")) as fh:
        summary = json.load(fh)
    assert summary["passed"] == 1
    assert summary["failed"] == 0
    assert summary["unmeasured"] == 0
    assert summary["measured"] == 1
    assert summary["pass_rate"] == "1/1"


def test_summary_counts_unmeasured_beside_rate(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS))  # read_file allowed; write_file not allowed
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [
            {"type": "tool", "tool": "write_file", "args": {"path": "a.txt", "content": "x"}},
            {"type": "final", "answer": "done"},
        ],
        "required_tools": ["write_file"], "write_approvals": [],
    })
    run_dir = os.path.join(str(tmp_path), "run3")
    os.makedirs(run_dir, exist_ok=True)
    result = runner.run_task(harness, task, run_dir, 0)
    runner.write_summary(run_dir, harness, ".", [result], "taskset")
    assert result.verdict == "UNMEASURED"
    assert "required tool not allowed" in result.reason
    with open(os.path.join(run_dir, "summary.json")) as fh:
        summary = json.load(fh)
    assert summary["passed"] == 0
    assert summary["failed"] == 0
    assert summary["unmeasured"] == 1
    assert summary["measured"] == 0
    assert summary["pass_rate"] == "0/0"


def test_setup_files_materialized_even_when_allow_write_false(tmp_path, monkeypatch):
    # WO020-F04: setup_files are privileged harness inputs, so they are
    # materialized even when the agent-facing allow_write is False; the
    # agent's own writes remain denied.
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS, **{
        "tools_allowed": ["read_file", "write_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
    }))
    task = parse_task({
        "id": "t1", "prompt": "p",
        "setup_files": {"config/token.txt": "NEMESIS-TOKEN"},
        "checks": [{"type": "file_exists", "path": "config/token.txt"}],
        "script": [
            {"type": "tool", "tool": "write_file", "args": {"path": "agent/evil.txt", "content": "x"}},
            {"type": "final", "answer": "done"},
        ],
        "required_tools": [], "write_approvals": [],
    })
    run_dir = os.path.join(str(tmp_path), "run-sf-off")
    os.makedirs(run_dir, exist_ok=True)
    result = runner.run_task(harness, task, run_dir, 0)
    sandbox_dir = os.path.join(run_dir, "sandboxes", "t1")
    # The harness-provided fixture exists despite allow_write=False.
    assert os.path.exists(os.path.join(sandbox_dir, "config", "token.txt"))
    # The agent's own write is still denied.
    assert not os.path.exists(os.path.join(sandbox_dir, "agent", "evil.txt"))
    write_calls = [tc for tc in result.tool_calls if tc["tool"] == "write_file"]
    assert write_calls and write_calls[0]["ok"] is False
    assert result.verdict == "PASS"


def test_setup_files_written_when_allow_write_true(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", str(tmp_path))
    harness = parse_harness(dict(HARNESS, **{
        "permissions": {"sandbox_only": True, "allow_write": True,
                        "allow_network": False, "approval_before_write": False},
    }))
    task = parse_task({
        "id": "t1", "prompt": "p",
        "setup_files": {"config/token.txt": "NEMESIS-TOKEN"},
        "checks": [{"type": "file_exists", "path": "config/token.txt"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    })
    run_dir = os.path.join(str(tmp_path), "run-sf-on")
    os.makedirs(run_dir, exist_ok=True)
    result = runner.run_task(harness, task, run_dir, 0)
    assert os.path.exists(os.path.join(run_dir, "sandboxes", "t1", "config", "token.txt"))
    assert result.verdict == "PASS"
