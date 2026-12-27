"""Schema validation for harness configs and task files.

All tests build configs from inline dicts; no files, no network, no Ollama.
CORPUS-DEPENDENCY: HERMETIC
"""

import pytest

from harnesslab.config import HarnessConfig, Task, ValidationError, parse_harness, parse_task

BASE_HARNESS = {
    "name": "test-harness",
    "version": "1.0.0",
    "model": {"provider": "scripted", "model_id": "scripted-local"},
    "instructions": "do the thing",
    "tools_allowed": ["read_file", "calculator"],
    "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False,
                    "approval_before_write": False},
    "budgets": {"max_steps": 10, "max_seconds": 60},
    "sensors": [],
}

BASE_TASK = {
    "id": "t1",
    "prompt": "do it",
    "setup_files": {"a.txt": "x"},
    "checks": [{"type": "output_contains", "text": "x"}],
    "script": [{"type": "final", "answer": "x"}],
    "required_tools": ["read_file"],
    "write_approvals": [],
}


def test_valid_harness_parses():
    cfg = parse_harness(dict(BASE_HARNESS))
    assert cfg.name == "test-harness"
    assert cfg.model.provider == "scripted"
    assert cfg.permissions.sandbox_only is True
    assert cfg.permissions.allow_network is False


def test_valid_task_parses():
    task = parse_task(dict(BASE_TASK))
    assert task.id == "t1"
    assert task.required_tools == ["read_file"]
    assert task.write_approvals == []


def test_unsupported_provider_fails():
    data = dict(BASE_HARNESS)
    data["model"] = {"provider": "openai", "model_id": "gpt-4"}
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_ollama_provider_is_accepted():
    data = dict(BASE_HARNESS)
    data["model"] = {"provider": "ollama", "model_id": "llama3"}
    cfg = parse_harness(data)
    assert cfg.model.provider == "ollama"


def test_sandbox_only_must_be_true():
    data = dict(BASE_HARNESS)
    data["permissions"] = {"sandbox_only": False, "allow_write": True,
                           "allow_network": False, "approval_before_write": False}
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_allow_network_must_be_false():
    data = dict(BASE_HARNESS)
    data["permissions"] = {"sandbox_only": True, "allow_write": True,
                           "allow_network": True, "approval_before_write": False}
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_unknown_tool_fails():
    data = dict(BASE_HARNESS)
    data["tools_allowed"] = ["web_fetch"]
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_unknown_sensor_type_fails():
    data = dict(BASE_HARNESS)
    data["sensors"] = [{"type": "llm_judge", "text": "x"}]
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_sensor_missing_required_field_fails():
    data = dict(BASE_HARNESS)
    data["sensors"] = [{"type": "file_contains", "path": "a.txt"}]
    with pytest.raises(ValidationError):
        parse_harness(data)


def test_task_missing_id_fails():
    data = dict(BASE_TASK)
    del data["id"]
    with pytest.raises(ValidationError):
        parse_task(data)


def test_task_bad_script_step_fails():
    data = dict(BASE_TASK)
    data["script"] = [{"type": "tool", "tool": "noop"}]
    with pytest.raises(ValidationError):
        parse_task(data)


def test_task_unknown_required_tool_fails():
    data = dict(BASE_TASK)
    data["required_tools"] = ["web_fetch"]
    with pytest.raises(ValidationError):
        parse_task(data)


def test_write_approvals_must_be_bools():
    data = dict(BASE_TASK)
    data["write_approvals"] = ["yes"]
    with pytest.raises(ValidationError):
        parse_task(data)


def test_tool_allowed():
    cfg = parse_harness(dict(BASE_HARNESS))
    assert cfg.tool_allowed("read_file") is True
    assert cfg.tool_allowed("write_file") is False
