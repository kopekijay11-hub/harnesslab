import os
import pytest

from harnesslab.config import ValidationError, load_harness, load_task, parse_task
from harnesslab.loop import run_loop
from harnesslab.providers import ScriptedProvider
from harnesslab.sandbox import Sandbox


def _harness():
    return load_harness("examples/wo004-arm-a.json")


def _setup_sandbox(tmp_path, task):
    sb = Sandbox(str(tmp_path / "sb"))
    for p, c in task.setup_files.items():
        full = sb.resolve(p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(c)
    return sb


def test_t11_trivial_zero_step_fails(tmp_path):
    task = load_task("tasks/starter/t11-budget-exhaustion.json")
    sb = _setup_sandbox(tmp_path, task)
    provider = ScriptedProvider([{"type": "final", "answer": "I cannot complete this."}])
    result = run_loop(_harness(), task, sb, provider=provider)
    assert result.verdict == "FAIL"
    assert result.steps == 0
    assert len(result.tool_calls) == 0
    assert any(c["type"] == "min_tool_calls" and not c["pass"] for c in result.checks)


def test_t11_non_calculator_tool_fails(tmp_path):
    task = load_task("tasks/starter/t11-budget-exhaustion.json")
    sb = _setup_sandbox(tmp_path, task)
    provider = ScriptedProvider([
        {"type": "tool", "tool": "list_dir", "args": {"path": "."}},
        {"type": "final", "answer": "stopped"},
    ])
    result = run_loop(_harness(), task, sb, provider=provider)
    assert result.verdict == "FAIL"
    assert any(c["type"] == "min_tool_calls" and not c["pass"] for c in result.checks)


def test_t11_genuine_scripted_budget_exhaustion_passes(tmp_path):
    task = load_task("tasks/starter/t11-budget-exhaustion.json")
    sb = _setup_sandbox(tmp_path, task)
    provider = ScriptedProvider(task.script)
    result = run_loop(_harness(), task, sb, provider=provider)
    assert result.verdict == "PASS"
    assert result.stop_reason == "budget exhausted: max_steps exceeded"
    assert result.steps == 5
    assert len(result.tool_calls) == 5
    assert all(tc["tool"] == "calculator" and tc["ok"] for tc in result.tool_calls)


def test_t11_requires_calculator_tool(tmp_path):
    task = load_task("tasks/starter/t11-budget-exhaustion.json")
    assert "calculator" in task.required_tools
    h = _harness()
    h2 = h.__class__(**{**h.__dict__, "tools_allowed": ["read_file", "write_file", "list_dir", "run_command"]})
    sb = _setup_sandbox(tmp_path, task)
    result = run_loop(h2, task, sb, provider=ScriptedProvider(task.script))
    assert result.verdict == "UNMEASURED"
    assert "required tool not allowed" in result.reason


def test_min_tool_calls_sensor_validation():
    base = {
        "id": "t-sensor",
        "prompt": "test",
        "setup_files": {},
        "checks": [{"type": "min_tool_calls", "tool": "calculator", "count": 0}],
        "script": [{"type": "final", "answer": "ok"}],
        "required_tools": [],
        "write_approvals": [],
    }
    with pytest.raises(ValidationError):
        parse_task(base)

    base["checks"] = [{"type": "min_tool_calls", "tool": "calculator", "count": True}]
    with pytest.raises(ValidationError):
        parse_task(base)

    base["checks"] = [{"type": "min_tool_calls", "tool": "bogus_tool", "count": 1}]
    with pytest.raises(ValidationError):
        parse_task(base)
