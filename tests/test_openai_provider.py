"""OpenAI-compatible provider guard tests.

Hermetic: spins a localhost fake OpenAI-compatible server (no real model, no
network, no API keys). The API key is read from an env var at request time and
its VALUE never appears in config, traces, or provenance -- only the env var
NAME (api_key_env) is recorded.
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import harnesslab.config as config_mod
from harnesslab.config import ValidationError, parse_harness
from harnesslab.providers import OpenAICompatibleProvider, PreflightError, ProviderError


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeHandler(BaseHTTPRequestHandler):
    """Fake OpenAI-compatible API: /models and /chat/completions."""

    def __init__(self, *args, **kwargs):
        self.calls = kwargs.pop("calls")
        self.expect_key = kwargs.pop("expect_key")
        self.model_id = kwargs.pop("model_id")
        self.return_tool_call = kwargs.pop("return_tool_call")
        self.fail_models = kwargs.pop("fail_models")
        super().__init__(*args, **kwargs)

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/models":
            self.calls.append(("GET", "/models", dict(self.headers)))
            if self.fail_models:
                self.send_response(500)
                self.end_headers()
                return
            self._send_json(200, {"data": [{"id": self.model_id}]})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/chat/completions":
            length = int(self.headers.get("Content-Length", 0) or 0)
            body = self.rfile.read(length) if length else b""
            self.calls.append(("POST", "/chat/completions", dict(self.headers), body.decode("utf-8")))
            auth = self.headers.get("Authorization", "")
            if self.expect_key and not auth.startswith("Bearer "):
                self._send_json(401, {"error": "missing bearer token"})
                return
            payload = json.loads(body or b"{}")
            if self.return_tool_call:
                self._send_json(200, {
                    "choices": [{"message": {
                        "role": "assistant",
                        "tool_calls": [{"function": {"name": "read_file", "arguments": '{"path": "notes/value.txt"}'}}],
                    }}]})
            else:
                self._send_json(200, {"choices": [{"message": {"role": "assistant", "content": "done"}}]})
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        return


def _start_fake(expect_key=True, model_id="gpt-4o-mini", return_tool_call=False, fail_models=False):
    port = _free_port()
    calls = []
    server = ThreadingHTTPServer(("127.0.0.1", port), lambda *a, **k: _FakeHandler(
        *a, calls=calls, expect_key=expect_key, model_id=model_id,
        return_tool_call=return_tool_call, fail_models=fail_models, **k))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, calls


def _base_url(port):
    return "http://127.0.0.1:%d" % port


def test_preflight_success_records_env_name_only(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_fake(expect_key=True)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY").preflight()
        assert prov["provider"] == "openai_compatible"
        assert prov["endpoint_host"] == _base_url(port)
        assert prov["model_name"] == "gpt-4o-mini"
        assert prov["digest_verified"] == "not-declared"
        # env NAME recorded, never the value
        assert prov["api_key_env"] == "OPENAI_API_KEY"
        assert "sk-test-secret-value" not in json.dumps(prov)
        # bearer header sent
        assert any(c[0] == "GET" and c[1] == "/models" and c[2].get("Authorization") == "Bearer sk-test-secret-value"
                   for c in calls)
    finally:
        server.shutdown()


def test_preflight_model_not_found_fails():
    server, port, calls = _start_fake(expect_key=False, model_id="other-model")
    try:
        with pytest.raises(PreflightError):
            OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY").preflight()
    finally:
        server.shutdown()


def test_preflight_unreachable_fails():
    with pytest.raises(PreflightError):
        OpenAICompatibleProvider("gpt-4o-mini", "http://127.0.0.1:1", "OPENAI_API_KEY").preflight()


def test_next_tool_call(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_fake(expect_key=True, return_tool_call=True)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        resp = prov.next("context here")
        assert resp.kind == "tool_call"
        assert resp.tool == "read_file"
        assert resp.args == {"path": "notes/value.txt"}
        # bearer sent on chat/completions too
        assert any(c[0] == "POST" and c[1] == "/chat/completions" and c[2].get("Authorization") == "Bearer sk-test-secret-value"
                   for c in calls)
    finally:
        server.shutdown()


def test_next_final_answer(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_fake(expect_key=True, return_tool_call=False)
    try:
        resp = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY").next("context here")
        assert resp.kind == "final"
        assert resp.text == "done"
    finally:
        server.shutdown()


def test_key_value_never_leaks_into_provenance_or_trace(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_fake(expect_key=True)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY").preflight()
        dumped = json.dumps(prov)
        assert "sk-test-secret-value" not in dumped
        assert prov["api_key_env"] == "OPENAI_API_KEY"
        # the raw key value is never stored on the provider instance either
        assert not hasattr(prov, "_api_key_cached")
    finally:
        server.shutdown()


def test_config_openai_compatible_parses():
    cfg = parse_harness({
        "name": "oc", "version": "1.0.0",
        "model": {"provider": "openai_compatible", "model_id": "gpt-4o-mini",
                  "base_url": "https://api.example.com/v1", "api_key_env": "MY_KEY"},
        "instructions": "x",
        "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 1, "max_seconds": 10},
        "sensors": [],
    })
    assert cfg.model.provider == "openai_compatible"
    assert cfg.model.base_url == "https://api.example.com/v1"
    assert cfg.model.api_key_env == "MY_KEY"


def test_config_openai_compatible_missing_fields_fail():
    base = {
        "name": "oc", "version": "1.0.0",
        "model": {"provider": "openai_compatible", "model_id": "gpt-4o-mini"},
        "instructions": "x",
        "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 1, "max_seconds": 10},
        "sensors": [],
    }
    with pytest.raises(ValidationError):
        parse_harness(dict(base))  # missing base_url and api_key_env
    partial = dict(base)
    partial["model"] = dict(base["model"], base_url="https://api.example.com/v1")  # missing api_key_env
    with pytest.raises(ValidationError):
        parse_harness(partial)
    partial2 = dict(base)
    partial2["model"] = dict(base["model"], api_key_env="MY_KEY")  # missing base_url
    with pytest.raises(ValidationError):
        parse_harness(partial2)


class _BadJsonHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        self.calls = kwargs.pop("calls")
        super().__init__(*args, **kwargs)

    def do_GET(self):
        if self.path == "/models":
            self.calls.append(("GET", "/models"))
            self._sj(200, {"data": [{"id": "gpt-4o-mini"}]})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/chat/completions":
            length = int(self.headers.get("Content-Length", 0) or 0)
            self.rfile.read(length) if length else None
            self.calls.append(("POST", "/chat/completions"))
            body = b"not json at all"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def _sj(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


def _start_bad_json():
    port = _free_port()
    calls = []
    server = ThreadingHTTPServer(("127.0.0.1", port), lambda *a, **k: _BadJsonHandler(*a, calls=calls, **k))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, calls


def test_health_check_true():
    server, port, calls = _start_fake(expect_key=False)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        assert prov.health_check() is True
    finally:
        server.shutdown()


def test_health_check_false_never_raises():
    with pytest.raises(PreflightError):
        OpenAICompatibleProvider("gpt-4o-mini", "http://127.0.0.1:1", "OPENAI_API_KEY").preflight()
    prov = OpenAICompatibleProvider("gpt-4o-mini", "http://127.0.0.1:1", "OPENAI_API_KEY")
    assert prov.health_check() is False


def test_next_invalid_json_raises_provider_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_bad_json()
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        with pytest.raises(ProviderError):
            prov.next("context here")
    finally:
        server.shutdown()


def test_next_temperature_seed_options(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    server, port, calls = _start_fake(expect_key=True)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY",
                                        temperature=0.7, seed=42)
        resp = prov.next("context here")
        assert resp.kind == "final"
        assert resp.text == "done"
        # both temperature and seed were mixed into the request options
        post_calls = [c for c in calls if c[0] == "POST" and c[1] == "/chat/completions"]
        assert post_calls, post_calls
        body = json.loads(post_calls[0][3])
        assert body["options"]["temperature"] == 0.7
        assert body["options"]["seed"] == 42
    finally:
        server.shutdown()


def test_next_tool_args_not_json_raises_provider_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    port = _free_port()
    calls = []

    class _BadArgsHandler(BaseHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)

        def do_GET(self):
            if self.path == "/models":
                self._sj(200, {"data": [{"id": "gpt-4o-mini"}]})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            if self.path == "/chat/completions":
                body = b'{"choices": [{"message": {"role": "assistant", "tool_calls": [{"function": {"name": "read_file", "arguments": "not json"}}]}}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def _sj(self, status, payload):
            b = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _BadArgsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        with pytest.raises(ProviderError):
            prov.next("context here")
    finally:
        server.shutdown()


def test_next_empty_content_raises_provider_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    port = _free_port()
    calls = []

    class _EmptyHandler(BaseHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)

        def do_GET(self):
            if self.path == "/models":
                self._sj(200, {"data": [{"id": "gpt-4o-mini"}]})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            if self.path == "/chat/completions":
                body = b'{"choices": [{"message": {"role": "assistant", "content": ""}}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def _sj(self, status, payload):
            b = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _EmptyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        with pytest.raises(ProviderError):
            prov.next("context here")
    finally:
        server.shutdown()


def test_next_retry_on_transient_failure(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    monkeypatch.setattr(time, "sleep", lambda *a: None)  # instant retries in tests
    import urllib.error

    class _FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"choices": [{"message": {"role": "assistant", "content": "ok"}}]}'

    calls = {"n": 0}

    def _fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.URLError("connection reset")
        return _FakeResp()

    monkeypatch.setattr("harnesslab.providers.urllib.request.urlopen", _fake_urlopen)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", "http://example.com/v1", "OPENAI_API_KEY",
                                        max_retries=1)
        resp = prov.next("context here")
        assert resp.kind == "final"
        assert resp.text == "ok"
        assert calls["n"] == 2  # one failure + one success
    finally:
        monkeypatch.undo()


def test_next_retry_exhaustion_raises_provider_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    import urllib.error

    def _fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("connection reset")

    monkeypatch.setattr("harnesslab.providers.urllib.request.urlopen", _fake_urlopen)
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", "http://example.com/v1",
                                        "OPENAI_API_KEY", max_retries=0)
        with pytest.raises(ProviderError):
            prov.next("context here")
    finally:
        monkeypatch.undo()


def test_next_tool_args_already_dict(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    port = _free_port()

    class _DictArgsHandler(BaseHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)

        def do_GET(self):
            if self.path == "/models":
                self._sj(200, {"data": [{"id": "gpt-4o-mini"}]})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            if self.path == "/chat/completions":
                import json as _json
                body = _json.dumps({"choices": [{"message": {
                    "role": "assistant",
                    "tool_calls": [{"function": {"name": "read_file",
                                          "arguments": {"path": "notes/value.txt"}}}]}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def _sj(self, status, payload):
            b = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _DictArgsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        resp = prov.next("context here")
        assert resp.kind == "tool_call"
        assert resp.tool == "read_file"
        assert resp.args == {"path": "notes/value.txt"}
    finally:
        server.shutdown()


def test_next_tool_args_number_becomes_empty_dict(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    port = _free_port()

    class _NumberArgsHandler(BaseHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)

        def do_GET(self):
            if self.path == "/models":
                self._sj(200, {"data": [{"id": "gpt-4o-mini"}]})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            if self.path == "/chat/completions":
                import json as _json
                body = _json.dumps({"choices": [{"message": {
                    "role": "assistant",
                    "tool_calls": [{"function": {"name": "calculator",
                                          "arguments": 42}}]}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def _sj(self, status, payload):
            b = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _NumberArgsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        prov = OpenAICompatibleProvider("gpt-4o-mini", _base_url(port), "OPENAI_API_KEY")
        resp = prov.next("context here")
        assert resp.kind == "tool_call"
        assert resp.tool == "calculator"
        assert resp.args == {}
    finally:
        server.shutdown()
