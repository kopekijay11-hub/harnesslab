"""Capture: failure-to-eval round-trip and refusals.

Builds traces from inline harnesses/tasks and runs run_loop against temp
sandboxes; capture operates on temp run/out dirs. No network, no Ollama,
no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import json
import os

import pytest

import harnesslab.capture as capture_mod
from harnesslab.config import parse_harness, parse_task
from harnesslab.capture import CaptureError, capture
from harnesslab.loop import run_loop
from harnesslab.sandbox import Sandbox

HARNESS = {
    "name": "cap-h", "version": "1.0.0",
    "model": {"provider": "scripted", "model_id": "scripted-local"},
    "instructions": "instructions",
    "tools_allowed": ["read_file", "write_file"],
    "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}


def _sandbox():
    import tempfile
    return Sandbox(tempfile.mkdtemp())


def _build_trace(tmp_path, harness, task, result, provider="scripted"):
    run_dir = os.path.join(str(tmp_path), "run")
    traces_dir = os.path.join(run_dir, "traces")
    os.makedirs(traces_dir, exist_ok=True)
    trace = {
        "task_id": result.task_id,
        "verdict": result.verdict,
        "reason": result.reason,
        "stop_reason": result.stop_reason,
        "steps": result.steps,
        "seconds": result.seconds,
        "final_answer": result.final_answer,
        "context_summary": result.context_summary,
        "tool_calls": result.tool_calls,
        "permission_events": result.permission_events,
        "approval_events": result.approval_events,
        "checks": result.checks,
        "prompt": task.prompt,
        "setup_files": task.setup_files,
        "checks_declared": task.checks,
        "script": task.script,
        "required_tools": task.required_tools,
        "write_approvals": task.write_approvals,
        "harness": {
            "name": harness.name, "version": harness.version,
            "model": f"{harness.model.provider}:{harness.model.model_id}",
        },
    }
    name = f"00-{task.id}.json"
    with open(os.path.join(traces_dir, name), "w") as fh:
        json.dump(trace, fh)
    return run_dir, task.id


def test_capture_round_trip_same_verdict(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "fail1", "prompt": "do it wrong", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [{"type": "final", "answer": "wrong"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "FAIL"
    run_dir, tid = _build_trace(tmp_path, harness, task, result)

    out_dir = os.path.join(str(tmp_path), "out")
    res = capture(run_dir, tid, out_dir)
    assert res["plain_english"]
    assert os.path.exists(res["task_path"])

    with open(res["task_path"]) as fh:
        captured = json.load(fh)
    prov = captured["provenance"]
    assert prov["original_verdict"] == "FAIL"
    assert prov["harness_name"] == "cap-h"
    assert prov["harness_version"] == "1.0.0"
    assert prov["source_run_dir"] == run_dir
    assert prov["trace_path"].endswith(f"00-{tid}.json")
    assert "capture_date" in prov
    assert captured["prompt"] == "do it wrong"
    assert captured["checks"] == task.checks
    assert captured["script"] == task.script

    # Rerun the captured task: same verdict.
    harness2 = parse_harness(dict(HARNESS))
    captured_task = parse_task(captured)
    result2 = run_loop(harness2, captured_task, _sandbox())
    assert result2.verdict == "FAIL"


def test_capture_refuses_pass(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "pass1", "prompt": "ok", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "ok"}],
        "script": [{"type": "final", "answer": "ok"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "PASS"
    run_dir, tid = _build_trace(tmp_path, harness, task, result)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    with pytest.raises(CaptureError) as exc:
        capture(run_dir, tid, out_dir)
    assert "PASS" in str(exc.value)


def test_capture_refuses_overwrite(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "fail2", "prompt": "x", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [{"type": "final", "answer": "wrong"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    run_dir, tid = _build_trace(tmp_path, harness, task, result)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    capture(run_dir, tid, out_dir, capture_id="keep-id")
    with pytest.raises(CaptureError) as exc:
        capture(run_dir, tid, out_dir, capture_id="keep-id")
    assert "overwrite" in str(exc.value).lower() or "existing" in str(exc.value).lower()


def test_capture_refuses_missing_fields(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "fail3", "prompt": "x", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [{"type": "final", "answer": "wrong"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    run_dir, tid = _build_trace(tmp_path, harness, task, result)
    # Strip a required reconstruction field.
    trace_path = os.path.join(run_dir, "traces", f"00-{tid}.json")
    with open(trace_path) as fh:
        trace = json.load(fh)
    del trace["script"]
    with open(trace_path, "w") as fh:
        json.dump(trace, fh)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    with pytest.raises(CaptureError) as exc:
        capture(run_dir, tid, out_dir)
    assert "script" in str(exc.value)
    assert "missing reconstruction fields" in str(exc.value)


def test_capture_accepts_ollama_fail_trace(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS, **{"model": {"provider": "ollama", "model_id": "llama3"}}))
    task = parse_task({
        "id": "ollfail", "prompt": "x", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [{"type": "final", "answer": "wrong"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    assert result.verdict == "FAIL"
    # Build an ollama-shaped trace with a script (FAIL verdict).
    run_dir = os.path.join(str(tmp_path), "run")
    traces_dir = os.path.join(run_dir, "traces")
    os.makedirs(traces_dir, exist_ok=True)
    trace = {
        "task_id": "ollfail", "verdict": "FAIL", "reason": "one or more checks failed",
        "stop_reason": None, "steps": 0, "seconds": 1.0, "final_answer": "",
        "context_summary": "", "tool_calls": [], "permission_events": [],
        "approval_events": [], "checks": [], "prompt": "x", "setup_files": {},
        "checks_declared": task.checks, "script": task.script,
        "required_tools": [], "write_approvals": [],
        "harness": {"name": harness.name, "version": harness.version,
                    "model": "ollama:llama3"},
    }
    trace_path = os.path.join(traces_dir, "00-ollfail.json")
    with open(trace_path, "w") as fh:
        json.dump(trace, fh)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    res = capture(run_dir, "ollfail", out_dir)
    assert res["plain_english"]
    assert os.path.exists(res["task_path"])
    assert res.get("deduped") is False
    with open(res["task_path"]) as fh:
        captured = json.load(fh)
    assert captured["provenance"]["original_verdict"] == "FAIL"
    assert captured["provenance"]["harness_model"] == "ollama:llama3"


def test_capture_dedupe_skips_duplicate(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS))
    task = parse_task({
        "id": "dedupe1", "prompt": "x", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [{"type": "final", "answer": "wrong"}],
        "required_tools": [], "write_approvals": [],
    })
    result = run_loop(harness, task, _sandbox())
    run_dir, tid = _build_trace(tmp_path, harness, task, result)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    # First capture.
    res1 = capture(run_dir, tid, out_dir)
    assert res1.get("deduped") is False
    # Second capture of same task + same artifact -> deduped, not overwritten.
    res2 = capture(run_dir, tid, out_dir)
    assert res2.get("deduped") is True
    assert "deduped" in res2["plain_english"].lower()
    # Only one file exists.
    files = [f for f in os.listdir(out_dir) if f.endswith(".json")]
    assert len(files) == 1


def test_capture_refuses_non_scripted_no_script(tmp_path, monkeypatch):
    harness = parse_harness(dict(HARNESS, **{"model": {"provider": "ollama", "model_id": "llama3"}}))
    task = parse_task({
        "id": "fail4", "prompt": "x", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "never"}],
        "script": [],  # empty script!
        "required_tools": [], "write_approvals": [],
    })
    # Build a FAIL trace with an ollama provider and an empty script directly.
    run_dir = os.path.join(str(tmp_path), "run")
    traces_dir = os.path.join(run_dir, "traces")
    os.makedirs(traces_dir, exist_ok=True)
    trace = {
        "task_id": "fail4", "verdict": "FAIL", "reason": "one or more checks failed",
        "stop_reason": None, "steps": 0, "seconds": 1.0, "final_answer": "",
        "context_summary": "", "tool_calls": [], "permission_events": [],
        "approval_events": [], "checks": [], "prompt": "x", "setup_files": {},
        "checks_declared": task.checks, "script": [],
        "required_tools": [], "write_approvals": [],
        "harness": {"name": harness.name, "version": harness.version,
                    "model": "ollama:llama3"},
    }
    trace_path = os.path.join(traces_dir, "00-fail4.json")
    with open(trace_path, "w") as fh:
        json.dump(trace, fh)
    out_dir = os.path.join(str(tmp_path), "out")
    os.makedirs(out_dir, exist_ok=True)
    with pytest.raises(CaptureError) as exc:
        capture(run_dir, "fail4", out_dir)
    assert "no script to replay" in str(exc.value)
