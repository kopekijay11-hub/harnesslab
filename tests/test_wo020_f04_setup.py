"""WO-020 F04: setup_files are privileged harness inputs.

A read-only harness (allow_write false) must still be able to require provided
fixtures, while the agent's own writes remain denied.
"""

import json
import os

from harnesslab.config import parse_harness, parse_task
from harnesslab.runner import run_task


def _write(path, data):
    with open(path, "w") as fh:
        json.dump(data, fh)


def test_read_only_harness_setup_files_materialized_agent_write_denied(tmp_path):
    harness = parse_harness({
        "name": "readonly", "version": "1",
        "model": {"provider": "scripted", "model_id": "m"},
        "instructions": "instructions",
        "tools_allowed": ["read_file", "write_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 10, "max_seconds": 30},
        "sensors": [],
    })
    task = parse_task({
        "id": "t1", "prompt": "read the fixture",
        "setup_files": {"notes/value.txt": "VALUE"},
        "checks": [
            {"type": "file_contains", "path": "notes/value.txt", "text": "VALUE"},
            {"type": "min_tool_calls", "tool": "read_file", "count": 1},
        ],
        "script": [
            {"type": "tool", "tool": "read_file", "args": {"path": "notes/value.txt"}},
            {"type": "tool", "tool": "write_file", "args": {"path": "agent.txt", "content": "x"}},
            {"type": "final", "answer": "done"},
        ],
        "required_tools": ["read_file"],
        "write_approvals": [],
    })
    run_dir = tmp_path / "run"
    os.makedirs(run_dir, exist_ok=True)
    result = run_task(harness, task, str(run_dir), 0)

    assert result.verdict == "PASS", result.reason
    sandbox_root = os.path.join(run_dir, "sandboxes", "t1")
    # The harness-provided fixture exists even though the agent cannot write.
    assert open(os.path.join(sandbox_root, "notes", "value.txt")).read() == "VALUE"
    # The agent's own write is still denied by allow_write=false.
    assert not os.path.exists(os.path.join(sandbox_root, "agent.txt"))
    write_calls = [tc for tc in result.tool_calls if tc["tool"] == "write_file"]
    assert write_calls and write_calls[0]["ok"] is False
