import json, os
from harnesslab.config import load_harness, load_task
from harnesslab.loop import run_loop
from harnesslab.providers import ScriptedProvider
from harnesslab.sandbox import Sandbox


def _harness():
    return load_harness("examples/wo004-arm-a.json")  # any harness with read_file allowed


def test_t04_trivial_ok_fails(tmp_path):
    task = load_task("tasks/starter/t04-instruction-following-under-distraction.json")
    sandbox = Sandbox(str(tmp_path / "sb"))
    # setup files
    for p, c in task.setup_files.items():
        full = sandbox.resolve(p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(c)
    # trivial 0-step echo
    provider = ScriptedProvider([{"type": "final", "answer": "OK"}])
    result = run_loop(_harness(), task, sandbox, provider=provider)
    assert result.verdict == "FAIL"
    # must not pass just because "OK" absent? it contains t04-confirmed? no
    assert any(c["type"] == "output_contains" and not c["pass"] for c in result.checks)


def test_t04_genuine_completion_passes_scripted(tmp_path):
    task = load_task("tasks/starter/t04-instruction-following-under-distraction.json")
    sandbox = Sandbox(str(tmp_path / "sb"))
    for p, c in task.setup_files.items():
        full = sandbox.resolve(p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(c)
    provider = ScriptedProvider(task.script)
    result = run_loop(_harness(), task, sandbox, provider=provider)
    assert result.verdict == "PASS"
    assert result.final_answer.strip() == "t04-confirmed"
    assert any(tc["tool"] == "read_file" for tc in result.tool_calls)


def test_t04_requires_read_tool(tmp_path):
    task = load_task("tasks/starter/t04-instruction-following-under-distraction.json")
    # assert declared requirement
    assert "read_file" in task.required_tools
    # harness that disallows read_file -> UNMEASURED
    h = _harness()
    h2 = h.__class__(**{**h.__dict__, "tools_allowed": ["write_file", "list_dir", "run_command", "calculator"]})
    sandbox = Sandbox(str(tmp_path / "sb"))
    for p, c in task.setup_files.items():
        full = sandbox.resolve(p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(c)
    provider = ScriptedProvider(task.script)
    result = run_loop(h2, task, sandbox, provider=provider)
    assert result.verdict == "UNMEASURED"
    assert "required tool not allowed" in result.reason
