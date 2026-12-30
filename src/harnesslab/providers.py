"""Model providers.

scripted: deterministic fake model driven by a per-task script (ordered
steps: tool call or final answer). Used by tests and acceptance.
ollama: HTTP to a local Ollama server, tool-calling via JSON in the reply,
minimal and honest about failures. Unit-tested with fakes only; never
used in acceptance unless Joshua approves a real-model run.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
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


class PreflightError(Exception):
    """Raised when provider preflight fails before any trial is attempted."""


class ScriptedProvider:
    """Deterministic fake model. Consumes the task script in order.

    temperature and seed are no longer ignored: when either is provided they
    mix a deterministic per-trial suffix into the final answer so --trials /
    --temperature / --seed_base are honest measurement knobs (WO015-F04).
    """

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self._script = list(script)
        self._index = 0

    def _trial_suffix(self, temperature: float | None, seed: int | None) -> str:
        if temperature is None and seed is None:
            return ""
        h = hashlib.sha256()
        h.update(str(self._index).encode("utf-8"))
        h.update(b"|")
        h.update(str(temperature).encode("utf-8"))
        h.update(b"|")
        h.update(str(seed).encode("utf-8"))
        return " [trial:" + h.hexdigest()[:8] + "]"

    def preflight(self) -> dict[str, Any]:
        """Scripted provider needs no network/model preflight."""
        return {"provider": "scripted", "endpoint_host": None, "model_name": None,
                "ollama_version": None, "model_digest_actual": None,
                "model_digest_expected": None, "digest_verified": "not-declared"}

    def next(self, context: str, temperature: float | None = None,
             seed: int | None = None) -> ModelResponse:
        if self._index >= len(self._script):
            raise ProviderError("script exhausted: no final answer produced")
        step = self._script[self._index]
        self._index += 1
        step_type = step.get("type")
        if step_type == "tool":
            return ModelResponse(kind="tool_call", tool=step.get("tool"),
                                 args=step.get("args") or {})
        text = step.get("answer", "")
        suffix = self._trial_suffix(temperature, seed)
        if suffix:
            text = text + " " + suffix
        return ModelResponse(kind="final", text=text)


class OllamaProvider:
    """Minimal Ollama client.

    POSTs to {host}/api/chat with the conversation and tool schemas, parses
    tool calls from the reply, falls back to parsing JSON embedded in the
    reply content. All failures raise ProviderError; nothing is guessed.
    """

    def __init__(self, model_id: str, host: str | None = None,
                 timeout: float = 120.0, temperature: float | None = None,
                 seed: int | None = None, expected_digest: str | None = None,
                 max_retries: int = 0, retry_delay: float = 1.0,
                 num_ctx: int | None = 8192) -> None:
        self.model_id = model_id
        resolved_host = host if host is not None else os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        if not resolved_host.startswith(("http://", "https://")):
            resolved_host = "http://" + resolved_host
        self.host = resolved_host.rstrip("/")
        self.timeout = timeout
        self.temperature = temperature
        self.seed = seed
        self.expected_digest = expected_digest
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.num_ctx = num_ctx if num_ctx is not None else 8192
        self._last_retries = 0

    def preflight(self) -> dict[str, Any]:
        """Check endpoint health and model presence/digest before any trial.

        Returns a provenance dict. Raises PreflightError on any failure.
        Never starts a trial and never produces a verdict-shaped result.
        """
        prov: dict[str, Any] = {
            "provider": "ollama",
            "endpoint_host": self.host,
            "model_name": self.model_id,
            "ollama_version": None,
            "model_digest_actual": None,
            "model_digest_expected": self.expected_digest,
            "digest_verified": "not-declared" if not self.expected_digest else False,
            "num_ctx": self.num_ctx,
        }
        # /api/version
        try:
            req = urllib.request.Request(self.host + "/api/version", method="GET")
            with urllib.request.urlopen(req, timeout=min(self.timeout, 10.0)) as resp:
                vbody = json.loads(resp.read().decode("utf-8"))
            if isinstance(vbody, dict):
                prov["ollama_version"] = vbody.get("version")
        except Exception as exc:  # noqa: BLE001
            raise PreflightError(
                f"ollama preflight failed: cannot reach {self.host}/api/version ({exc}). "
                f"No trials were attempted.") from exc
        # /api/tags
        try:
            req = urllib.request.Request(self.host + "/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=min(self.timeout, 10.0)) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise PreflightError(
                f"ollama preflight failed: cannot list models at {self.host}/api/tags ({exc}). "
                f"No trials were attempted.") from exc
        models = tags.get("models", []) if isinstance(tags, dict) else []
        found = None
        for m in models:
            if isinstance(m, dict) and m.get("name") == self.model_id:
                found = m
                break
        if found is None:
            names = [m.get("name") for m in models if isinstance(m, dict)]
            raise PreflightError(
                f"ollama preflight failed: model {self.model_id!r} not found at {self.host}. "
                f"Available: {names}. No trials were attempted.")
        digest = found.get("digest")
        prov["model_digest_actual"] = digest
        if self.expected_digest:
            # Exact digest equality: a truncated/weak expected prefix must NOT
            # match a different model (WO015-F03).
            if not digest or str(digest) != self.expected_digest:
                prov["digest_verified"] = False
                raise PreflightError(
                    f"ollama preflight failed: model digest mismatch for {self.model_id!r}: "
                    f"expected {self.expected_digest!r}, actual {digest!r}. "
                    f"No trials were attempted.")
            prov["digest_verified"] = True
        return prov

    def health_check(self) -> bool:
        """Lightweight health check: GET /api/version with a short timeout.

        Returns True if the endpoint responds, False otherwise. Never raises;
        callers treat False as unhealthy and record provider-failure UNMEASURED
        through the existing fail-fast accounting.
        """
        try:
            req = urllib.request.Request(self.host + "/api/version", method="GET")
            with urllib.request.urlopen(req, timeout=min(self.timeout, 5.0)) as resp:
                resp.read()
            return True
        except Exception:  # noqa: BLE001
            return False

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
        if self.num_ctx is not None:
            options["num_ctx"] = self.num_ctx
        if options:
            payload["options"] = options
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.host + "/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        self._last_retries = 0
        attempt = 0
        while True:
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read().decode("utf-8")
                break
            except (urllib.error.URLError, OSError) as exc:
                attempt += 1
                if attempt > self.max_retries:
                    raise ProviderError(f"ollama request failed: {exc}") from exc
                self._last_retries = attempt
                time.sleep(self.retry_delay)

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


class OpenAICompatibleProvider:
    """OpenAI-compatible provider (any endpoint speaking the OpenAI chat
    completions API: POST {base_url}/chat/completions, GET {base_url}/models).

    Config: model_id, base_url, api_key_env. The API key is read from the
    environment variable named by api_key_env at request time -- the key value
    is never stored in config, traces, or provenance (only the env var NAME is
    recorded). Tool calling is sent as OpenAI function schemas and parsed from
    choices[0].message.tool_calls. All failures raise ProviderError; nothing is
    guessed.
    """

    def __init__(self, model_id: str, base_url: str, api_key_env: str,
                 timeout: float = 120.0, temperature: float | None = None,
                 seed: int | None = None, max_retries: int = 0,
                 retry_delay: float = 1.0, num_ctx: int | None = 8192) -> None:
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.temperature = temperature
        self.seed = seed
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.num_ctx = num_ctx if num_ctx is not None else 8192
        self._last_retries = 0

    def _api_key(self) -> str | None:
        # env NAME only; the value is never cached or logged.
        return os.environ.get(self.api_key_env)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self._api_key()
        if key:
            headers["Authorization"] = "Bearer " + key
        return headers

    def preflight(self) -> dict[str, Any]:
        """Confirm the endpoint is reachable and the named model exists.

        Returns a provenance dict (api_key_env = env NAME only, never the
        value). Raises PreflightError on any failure. Never starts a trial.
        """
        prov: dict[str, Any] = {
            "provider": "openai_compatible",
            "endpoint_host": self.base_url,
            "model_name": self.model_id,
            "ollama_version": None,
            "model_digest_actual": None,
            "model_digest_expected": None,
            "digest_verified": "not-declared",
            "num_ctx": self.num_ctx,
            "api_key_env": self.api_key_env,
        }
        try:
            req = urllib.request.Request(self.base_url + "/models", method="GET",
                                         headers=self._headers())
            with urllib.request.urlopen(req, timeout=min(self.timeout, 10.0)) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise PreflightError(
                f"openai_compatible preflight failed: cannot reach {self.base_url}/models ({exc}). "
                f"No trials were attempted.") from exc
        models = body.get("data", []) if isinstance(body, dict) else []
        found = any(isinstance(m, dict) and m.get("id") == self.model_id for m in models)
        if not found:
            ids = [m.get("id") for m in models if isinstance(m, dict)]
            raise PreflightError(
                f"openai_compatible preflight failed: model {self.model_id!r} not found at {self.base_url}. "
                f"Available: {ids}. No trials were attempted.")
        return prov

    def health_check(self) -> bool:
        """Lightweight health check: GET /models with a short timeout.

        Returns True if the endpoint responds, False otherwise. Never raises;
        callers treat False as unhealthy and record provider-failure UNMEASURED
        through the existing fail-fast accounting.
        """
        try:
            req = urllib.request.Request(self.base_url + "/models", method="GET",
                                         headers=self._headers())
            with urllib.request.urlopen(req, timeout=min(self.timeout, 5.0)) as resp:
                resp.read()
            return True
        except Exception:  # noqa: BLE001
            return False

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
        if self.num_ctx is not None:
            options["num_ctx"] = self.num_ctx
        if options:
            payload["options"] = options
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=data,
            headers=self._headers(),
            method="POST",
        )
        self._last_retries = 0
        attempt = 0
        while True:
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read().decode("utf-8")
                break
            except (urllib.error.URLError, OSError) as exc:
                attempt += 1
                if attempt > self.max_retries:
                    raise ProviderError(f"openai_compatible request failed: {exc}") from exc
                self._last_retries = attempt
                time.sleep(self.retry_delay)

        try:
            reply = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"openai_compatible reply not valid JSON: {exc}") from exc

        choices = reply.get("choices") if isinstance(reply, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices else None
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
                        raise ProviderError(f"openai_compatible tool arguments not JSON: {exc}") from exc
                elif isinstance(args_raw, dict):
                    args = args_raw
                else:
                    args = {}
                return ModelResponse(kind="tool_call", tool=func.get("name"), args=args)

        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and content.strip():
            return ModelResponse(kind="final", text=content.strip())

        raise ProviderError("openai_compatible reply contained neither tool calls nor text")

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
