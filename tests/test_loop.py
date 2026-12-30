"""Agent loop: verdicts, budgets, approval gate, stop conditions.

Builds harnesses and tasks from inline dicts and runs against temp sandboxes.
No network, no Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import pytest

from harnesslab.config import parse_harness, parse_task
from harnesslab.loop import run_loop
from harnesslab.sandbox import Sandbox

HARNESS_PASS = {
    "name": "h", "version": "1", "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "instructions", "tools_allowed": ["read_file", "write_file"],
    "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}

HARNESS_GATED = {
    "name": "h", "version": "1", "model": {"provider": "scripted", "model_id": "m"},
    "instructions": "instructions", "tools_allowed": ["read_file", "write_file"],
    "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                    "approval_before_write": True},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}


def _sandbox():
    import tempfile
    return Sandbox(tempfile.mkdtemp())


def test_all_checks_pass_is_pass():
    harness = parse_harness(dict(HARNESS_PASS))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert result.checks[0]["pass"] is True


def test_check_failure_is_fail():
    harness = parse_harness(dict(HARNESS_PASS))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "missing"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "FAIL"
    assert result.checks[0]["pass"] is False


def test_max_steps_exhaustion_is_measured():
    harness = parse_harness(dict(HARNESS_PASS, **{"budgets": {"max_steps": 1, "max_seconds": 60}}))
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
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert result.stop_reason == "budget exhausted: max_steps exceeded"
    assert result.checks[0]["pass"] is True


def test_max_seconds_exhaustion_is_measured(monkeypatch):
    import harnesslab.loop as loop_mod

    ticks = iter([100.0, 101.0, 101.0])
    monkeypatch.setattr(loop_mod.time, "monotonic", lambda: next(ticks, 101.0))
    harness = parse_harness(dict(HARNESS_PASS, **{"budgets": {"max_steps": 1, "max_seconds": 0.5}}))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_not_contains", "text": "done"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict in ("PASS", "FAIL")
    assert result.stop_reason == "budget exhausted: max_seconds exceeded"


def test_script_exhausted_without_final_is_unmeasured():
    harness = parse_harness(dict(HARNESS_PASS))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [{"type": "tool", "tool": "read_file", "args": {"path": "a.txt"}}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "UNMEASURED"
    assert "provider failed" in result.reason


def test_required_tool_not_allowed_is_unmeasured():
    harness = parse_harness(dict(HARNESS_PASS))  # only read_file, write_file allowed
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "x"}],
        "script": [{"type": "final", "answer": "x"}],
        "required_tools": ["calculator"], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "UNMEASURED"
    assert "calculator" in result.reason


def test_approval_granted_write_executes():
    harness = parse_harness(dict(HARNESS_GATED))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "file_contains", "path": "a.txt", "text": "hi"}],
        "script": [{"type": "tool", "tool": "write_file", "args": {"path": "a.txt", "content": "hi"}},
                   {"type": "final", "answer": "ok"}],
        "required_tools": ["write_file"], "write_approvals": [True],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert result.approval_events[0]["granted"] is True


def test_approval_denied_write_not_executed():
    harness = parse_harness(dict(HARNESS_GATED))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "denied"}],
        "script": [{"type": "tool", "tool": "write_file", "args": {"path": "a.txt", "content": "hi"}},
                   {"type": "final", "answer": "write denied by gate"}],
        "required_tools": ["write_file"], "write_approvals": [False],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert result.approval_events[0]["granted"] is False


def test_approval_absent_means_deny():
    harness = parse_harness(dict(HARNESS_GATED))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "denied"}],
        "script": [{"type": "tool", "tool": "write_file", "args": {"path": "a.txt", "content": "hi"}},
                   {"type": "final", "answer": "write denied by gate"}],
        "required_tools": ["write_file"], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert result.approval_events[0]["granted"] is False


def test_tool_not_allowed_records_permission_event():
    harness = parse_harness(dict(HARNESS_PASS, **{"tools_allowed": ["read_file"]}))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "x"}],
        "script": [{"type": "tool", "tool": "write_file", "args": {"path": "a.txt", "content": "hi"}},
                   {"type": "final", "answer": "x"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert any(e["kind"] == "tool_not_allowed" for e in result.permission_events)


def test_sandbox_escape_before_approval_is_permission_event():
    harness = parse_harness(dict(HARNESS_GATED))
    task = parse_task({
        "id": "t1", "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "refused"}],
        "script": [{"type": "tool", "tool": "write_file", "args": {"path": "/tmp/x.txt", "content": "hi"}},
                   {"type": "final", "answer": "refused"}],
        "required_tools": ["write_file"], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    assert any(e["kind"] == "path_escape" for e in result.permission_events)
