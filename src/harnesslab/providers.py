"""Model providers.

scripted: deterministic fake model driven by a per-task script (ordered
steps: tool call or final answer). Used by tests and acceptance.
ollama: HTTP to a local Ollama server, tool-calling via JSON in the reply,
minimal and honest about failures. Unit-tested with fakes only; never
used in acceptance unless Joshua approves a real-model run.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class ModelResponse:
    kind: str  # "tool_call" or "final"
    tool: str | None = None
    args: dict[str, Any] | None = None
    text: str | None = None


class ProviderError(Exception):
    """Raised when a provider cannot produce the next step."""


class ScriptedProvider:
    """Deterministic fake model. Consumes the task script in order."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self._script = list(script)
        self._index = 0

    def next(self, context: str, temperature: float | None = None,
             seed: int | None = None) -> ModelResponse:  # context/temp/seed ignored by design
        if self._index >= len(self._script):
            raise ProviderError("script exhausted: no final answer produced")
        step = self._script[self._index]
        self._index += 1
        step_type = step.get("type")
        if step_type == "tool":
            return ModelResponse(kind="tool_call", tool=step.get("tool"),
                                 args=step.get("args") or {})
        return ModelResponse(kind="final", text=step.get("answer", ""))


class OllamaProvider:
    """Minimal Ollama client.

    POSTs to {host}/api/chat with the conversation and tool schemas, parses
    tool calls from the reply, falls back to parsing JSON embedded in the
    reply content. All failures raise ProviderError; nothing is guessed.
    """

    def __init__(self, model_id: str, host: str = "http://localhost:11434",
                 timeout: float = 30.0, temperature: float | None = None,
                 seed: int | None = None) -> None:
        self.model_id = model_id
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.temperature = temperature
        self.seed = seed

    def next(self, context: str, temperature: float | None = None,
             seed: int | None = None) -> ModelResponse:
        messages = [
            {"role": "system", "content": "You are an agent. Use tools when helpful, then give a final answer."},
            {"role": "user", "content": context},
        ]
        tools = self._tool_schemas()
        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": messages,
            "tools": tools,
            "stream": False,
        }
        options: dict[str, Any] = {}
        temp = temperature if temperature is not None else self.temperature
        if temp is not None:
            options["temperature"] = temp
        if seed is not None or self.seed is not None:
            options["seed"] = seed if seed is not None else self.seed
        if options:
            payload["options"] = options
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.host + "/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.URLError as exc:
            raise ProviderError(f"ollama request failed: {exc}") from exc
        except OSError as exc:
            raise ProviderError(f"ollama request failed: {exc}") from exc

        try:
            reply = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"ollama reply not valid JSON: {exc}") from exc

        message = reply.get("message") if isinstance(reply, dict) else None
        tool_calls = message.get("tool_calls") if isinstance(message, dict) else None
        if tool_calls:
            first = tool_calls[0]
            func = first.get("function") if isinstance(first, dict) else None
            if isinstance(func, dict):
                args_raw = func.get("arguments")
                args: dict[str, Any]
                if isinstance(args_raw, str):
                    try:
                        args = json.loads(args_raw)
                    except json.JSONDecodeError as exc:
                        raise ProviderError(f"ollama tool arguments not JSON: {exc}") from exc
                elif isinstance(args_raw, dict):
                    args = args_raw
                else:
                    args = {}
                return ModelResponse(kind="tool_call", tool=func.get("name"), args=args)

        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and content.strip():
            parsed = self._parse_json_fallback(content)
            if parsed is not None:
                return parsed
            return ModelResponse(kind="final", text=content.strip())

        raise ProviderError("ollama reply contained neither tool calls nor text")

    @staticmethod
    def _tool_schemas() -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file inside the sandbox.",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                                   "required": ["path"], "additionalProperties": False},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Write a file inside the sandbox (approval may be required).",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                                   "content": {"type": "string"}}, "required": ["path", "content"],
                                   "additionalProperties": False},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_dir",
                    "description": "List a directory inside the sandbox.",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                                   "required": ["path"], "additionalProperties": False},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "Run an allowlisted command in the sandbox.",
                    "parameters": {"type": "object", "properties": {"argv": {"type": "array",
                                   "items": {"type": "string"}}}, "required": ["argv"],
                                   "additionalProperties": False},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calculator",
                    "description": "Evaluate a arithmetic expression.",
                    "parameters": {"type": "object", "properties": {"expression": {"type": "string"}},
                                   "required": ["expression"], "additionalProperties": False},
                },
            },
        ]

    @staticmethod
    def _parse_json_fallback(content: str) -> ModelResponse | None:
        text = content.strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        fragment = text[start:end + 1]
        try:
            data = json.loads(fragment)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        if data.get("type") == "tool_call":
            return ModelResponse(kind="tool_call", tool=data.get("tool"),
                                 args=data.get("args") or {})
        if data.get("type") == "final":
            return ModelResponse(kind="final", text=data.get("answer", ""))
        return None
