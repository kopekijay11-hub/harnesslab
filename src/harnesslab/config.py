"""HarnessLab configuration schemas and validation.

Declared schemas for harness configs and task files. Unsupported values
fail loudly: they raise ValidationError and are never silently ignored.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any

BUILTIN_TOOLS = ("read_file", "write_file", "list_dir", "run_command", "calculator")
SENSOR_TYPES = ("output_contains", "output_not_contains", "file_exists", "file_contains", "command_exit_zero", "min_tool_calls")
PROVIDERS = ("scripted", "ollama", "openai_compatible")

# Consequence weights must be finite and bounded so a malformed/imported task
# cannot crash allocation or attempt an unbounded number of trials (WO-020-F02).
MAX_CONSEQUENCE_WEIGHT = 1000.0


class ValidationError(Exception):
    """Raised when a config or task file violates the declared schema."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_dict(value: Any) -> bool:
    return isinstance(value, dict)


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


def _check_check(check: Any) -> dict[str, Any]:
    _require(_is_dict(check), f"check must be an object, got {check!r}")
    ctype = check.get("type")
    _require(ctype in SENSOR_TYPES, f"unknown sensor type {ctype!r}; supported: {SENSOR_TYPES}")
    if ctype == "output_contains":
        _reject_unknown(check, {"type","text"}, "sensor")
        _require(_is_str(check.get("text")), "output_contains requires 'text'")
    elif ctype == "output_not_contains":
        _reject_unknown(check, {"type","text"}, "sensor")
        _require(_is_str(check.get("text")), "output_not_contains requires 'text'")
    elif ctype == "file_exists":
        _reject_unknown(check, {"type","path"}, "sensor")
        _require(_is_str(check.get("path")), "file_exists requires 'path'")
    elif ctype == "file_contains":
        _reject_unknown(check, {"type","path","text"}, "sensor")
        _require(_is_str(check.get("path")), "file_contains requires 'path'")
        _require(_is_str(check.get("text")), "file_contains requires 'text'")
    elif ctype == "command_exit_zero":
        _reject_unknown(check, {"type","command"}, "sensor")
        cmd = check.get("command")
        _require(_is_list(cmd) and cmd and all(_is_str(a) for a in cmd),
                 "command_exit_zero requires non-empty 'command' list of strings")
    elif ctype == "min_tool_calls":
        _reject_unknown(check, {"type", "count", "tool"}, "sensor")
        count = check.get("count")
        _require(isinstance(count, int) and not isinstance(count, bool) and count >= 1,
                 "min_tool_calls requires integer 'count' >= 1")
        if "tool" in check and check["tool"] is not None:
            _require(_is_str(check["tool"]) and check["tool"] in BUILTIN_TOOLS,
                     f"min_tool_calls 'tool' must be one of {BUILTIN_TOOLS}")
    return check


@dataclass
class ModelConfig:
    provider: str
    model_id: str
    expected_digest: str | None = None
    timeout: float | None = None
    num_ctx: int | None = None
    base_url: str | None = None
    api_key_env: str | None = None


@dataclass
class Permissions:
    sandbox_only: bool
    allow_write: bool
    allow_network: bool
    approval_before_write: bool


@dataclass
class Budgets:
    max_steps: int
    max_seconds: float


@dataclass
class HarnessConfig:
    name: str
    version: str
    model: ModelConfig
    instructions: str
    tools_allowed: list[str]
    permissions: Permissions
    budgets: Budgets
    sensors: list[dict[str, Any]]
    raw: dict[str, Any] = field(default_factory=dict)

    def tool_allowed(self, name: str) -> bool:
        return name in self.tools_allowed


@dataclass
class Task:
    id: str
    prompt: str
    setup_files: dict[str, str]
    checks: list[dict[str, Any]]
    script: list[dict[str, Any]]
    required_tools: list[str]
    write_approvals: list[bool]
    consequence_weight: float = 1.0
    raw: dict[str, Any] = field(default_factory=dict)


def load_harness(path: str) -> HarnessConfig:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return parse_harness(data)


SCHEMA_EXAMPLES: dict[str, str] = {
    "harness": '{"name": "arm-a", "version": "1.0.0", "model": {"provider": "ollama", "model_id": "qwen3:14b"}, "instructions": "You are a helpful assistant."}',
    "harness.model": '{"provider": "ollama", "model_id": "qwen3:14b", "expected_digest": null, "num_ctx": 8192, "timeout": 180}',
    "harness.model.openai_compatible": '{"provider": "openai_compatible", "model_id": "gpt-4o-mini", "base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY"}',
    "harness.permissions": '{"sandbox_only": true, "allow_write": true, "allow_network": false, "approval_before_write": true}',
    "harness.budgets": '{"max_steps": 5, "max_seconds": 180}',
    "sensor": '{"type": "output_contains", "text": "done"}',
    "task": '{"id": "t01", "prompt": "Read file.", "checks": [{"type": "output_contains", "text": "ok"}], "consequence_weight": 1.0}',
}


def _reject_unknown(data: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(data.keys()) - allowed)
    if unknown:
        example = SCHEMA_EXAMPLES.get(label, "")
        ex_part = f"; example: {example}" if example else ""
        raise ValidationError(
            f"unknown {label} key(s): {unknown}; allowed keys: {sorted(allowed)}{ex_part}"
        )


def parse_harness(data: Any) -> HarnessConfig:
    _require(_is_dict(data), f"harness config must be a JSON object, got {data!r}")
    _reject_unknown(data, {"name","version","model","instructions","tools_allowed","permissions","budgets","sensors"}, "harness")

    name = data.get("name")
    _require(_is_str(name) and name.strip(), "harness 'name' must be a non-empty string")
    version = data.get("version")
    _require(_is_str(version) and version.strip(), "harness 'version' must be a non-empty string")

    model_data = data.get("model")
    _require(_is_dict(model_data), "harness 'model' must be an object")
    _reject_unknown(model_data, {"provider","model_id","expected_digest","digest","timeout","num_ctx","base_url","api_key_env"}, "harness.model")
    provider = model_data.get("provider")
    _require(provider in PROVIDERS, f"unsupported model provider {provider!r}; supported: {PROVIDERS}")
    model_id = model_data.get("model_id")
    _require(_is_str(model_id) and model_id.strip(), "harness 'model.model_id' must be a non-empty string")
    expected_digest = model_data.get("expected_digest", model_data.get("digest"))
    if expected_digest is not None:
        _require(_is_str(expected_digest) and expected_digest.strip(),
                 "harness 'model.expected_digest' must be a non-empty string when provided")
        expected_digest = expected_digest.strip()

    base_url = model_data.get("base_url")
    if base_url is not None:
        _require(_is_str(base_url) and base_url.strip(),
                 "harness 'model.base_url' must be a non-empty string when provided")
        base_url = base_url.strip()

    api_key_env = model_data.get("api_key_env")
    if api_key_env is not None:
        _require(_is_str(api_key_env) and api_key_env.strip(),
                 "harness 'model.api_key_env' must be a non-empty environment-variable name when provided")
        api_key_env = api_key_env.strip()

    if provider == "openai_compatible":
        _require(_is_str(base_url) and base_url.strip(),
                 "harness 'model.base_url' is required for the openai_compatible provider")
        _require(_is_str(api_key_env) and api_key_env.strip(),
                 "harness 'model.api_key_env' is required for the openai_compatible provider (env var NAME only, never the value)")

    timeout = model_data.get("timeout")
    if timeout is not None:
        _require(isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0,
                 "harness 'model.timeout' must be a positive number when provided")
        timeout = float(timeout)

    num_ctx = model_data.get("num_ctx")
    if num_ctx is not None:
        _require(isinstance(num_ctx, int) and not isinstance(num_ctx, bool) and num_ctx >= 1,
                 "harness 'model.num_ctx' must be an integer >= 1 when provided")
    

    instructions = data.get("instructions")
    _require(_is_str(instructions), "harness 'instructions' must be a string")

    tools_allowed = data.get("tools_allowed", list(BUILTIN_TOOLS))
    _require(_is_list(tools_allowed), "harness 'tools_allowed' must be a list")
    for tool in tools_allowed:
        _require(tool in BUILTIN_TOOLS, f"unsupported tool {tool!r}; supported: {BUILTIN_TOOLS}")
    tools_allowed = list(dict.fromkeys(tools_allowed))

    perm_data = data.get("permissions", {})
    _require(_is_dict(perm_data), "harness 'permissions' must be an object")
    _reject_unknown(perm_data, {"sandbox_only","allow_write","allow_network","approval_before_write"}, "harness.permissions")
    sandbox_only = perm_data.get("sandbox_only", True)
    _require(sandbox_only is True, "permissions.sandbox_only must be true (only supported value in v1)")
    allow_write = perm_data.get("allow_write", False)
    _require(isinstance(allow_write, bool), "permissions.allow_write must be a boolean")
    allow_network = perm_data.get("allow_network", False)
    _require(allow_network is False, "permissions.allow_network must be false (only supported value in v1)")
    approval_before_write = perm_data.get("approval_before_write", False)
    _require(isinstance(approval_before_write, bool), "permissions.approval_before_write must be a boolean")
    permissions = Permissions(sandbox_only=True, allow_write=allow_write,
                              allow_network=False, approval_before_write=approval_before_write)

    budget_data = data.get("budgets", {})
    _require(_is_dict(budget_data), "harness 'budgets' must be an object")
    _reject_unknown(budget_data, {"max_steps","max_seconds"}, "harness.budgets")
    max_steps = budget_data.get("max_steps", 25)
    _require(isinstance(max_steps, int) and not isinstance(max_steps, bool) and max_steps >= 1,
             "budgets.max_steps must be an integer >= 1")
    max_seconds = budget_data.get("max_seconds", 300.0)
    _require(isinstance(max_seconds, (int, float)) and not isinstance(max_seconds, bool) and max_seconds > 0,
             "budgets.max_seconds must be a number > 0")
    budgets = Budgets(max_steps=max_steps, max_seconds=float(max_seconds))

    sensors = data.get("sensors", [])
    _require(_is_list(sensors), "harness 'sensors' must be a list")
    sensors = [_check_check(c) for c in sensors]

    return HarnessConfig(
        name=name.strip(),
        version=version.strip(),
        model=ModelConfig(provider=provider, model_id=model_id.strip(),
                          expected_digest=expected_digest, timeout=timeout, num_ctx=num_ctx,
                          base_url=base_url, api_key_env=api_key_env),
        instructions=instructions,
        tools_allowed=tools_allowed,
        permissions=permissions,
        budgets=budgets,
        sensors=sensors,
        raw=data,
    )


def load_task(path: str) -> Task:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return parse_task(data)


def parse_task(data: Any) -> Task:
    _require(_is_dict(data), f"task must be a JSON object, got {data!r}")
    _reject_unknown(data, {"id","prompt","setup_files","checks","script","required_tools","write_approvals","consequence_weight","provenance"}, "task")

    tid = data.get("id")
    _require(_is_str(tid) and tid.strip(), "task 'id' must be a non-empty string")
    prompt = data.get("prompt")
    _require(_is_str(prompt), "task 'prompt' must be a string")

    setup_files = data.get("setup_files", {})
    _require(_is_dict(setup_files), "task 'setup_files' must be an object")
    for path, content in setup_files.items():
        _require(_is_str(path) and _is_str(content),
                 f"setup_files entry {path!r} must map path to string content")

    checks = data.get("checks", [])
    _require(_is_list(checks), "task 'checks' must be a list")
    checks = [_check_check(c) for c in checks]

    script = data.get("script", [])
    _require(_is_list(script), "task 'script' must be a list")
    for step in script:
        _require(_is_dict(step), f"script step must be an object, got {step!r}")
        step_type = step.get("type")
        _require(step_type in ("tool", "final"),
                 f"script step 'type' must be 'tool' or 'final', got {step_type!r}")
        if step_type == "tool":
            _require(_is_str(step.get("tool")) and step.get("tool") in BUILTIN_TOOLS,
                     f"script tool step requires 'tool' in {BUILTIN_TOOLS}")
            args = step.get("args", {})
            _require(_is_dict(args), f"script tool step 'args' must be an object, got {args!r}")
        else:
            _require(_is_str(step.get("answer")), "script final step requires 'answer'")

    required_tools = data.get("required_tools", [])
    _require(_is_list(required_tools), "task 'required_tools' must be a list")
    for tool in required_tools:
        _require(tool in BUILTIN_TOOLS, f"unsupported required tool {tool!r}; supported: {BUILTIN_TOOLS}")
    required_tools = list(dict.fromkeys(required_tools))

    write_approvals = data.get("write_approvals", [])
    _require(_is_list(write_approvals), "task 'write_approvals' must be a list")
    for i, decision in enumerate(write_approvals):
        _require(isinstance(decision, bool),
                 f"write_approvals[{i}] must be a boolean, got {decision!r}")

    consequence_weight = data.get("consequence_weight", 1.0)
    if consequence_weight is None:
        consequence_weight = 1.0
    _require(isinstance(consequence_weight, (int, float)) and not isinstance(consequence_weight, bool),
             f"task 'consequence_weight' must be a positive number, got {consequence_weight!r}")
    consequence_weight = float(consequence_weight)
    if not math.isfinite(consequence_weight):
        raise ValidationError(f"task 'consequence_weight' must be finite, got {consequence_weight!r}")
    _require(consequence_weight > 0,
             f"task 'consequence_weight' must be > 0, got {consequence_weight}")
    _require(consequence_weight <= MAX_CONSEQUENCE_WEIGHT,
             f"task 'consequence_weight' must be <= {MAX_CONSEQUENCE_WEIGHT}, got {consequence_weight}")

    return Task(
        id=tid.strip(),
        prompt=prompt,
        setup_files=setup_files,
        checks=checks,
        script=script,
        required_tools=required_tools,
        write_approvals=list(write_approvals),
        consequence_weight=consequence_weight,
        raw=data,
    )


def load_task_set(taskset_dir: str) -> list[Task]:
    """Load all task JSON files from a directory, sorted by filename."""
    if not os.path.isdir(taskset_dir):
        raise ValidationError(f"taskset directory not found: {taskset_dir}")
    tasks: list[Task] = []
    for name in sorted(os.listdir(taskset_dir)):
        if not name.endswith(".json"):
            continue
        tasks.append(load_task(os.path.join(taskset_dir, name)))
    return tasks
