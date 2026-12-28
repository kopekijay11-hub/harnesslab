import json, os, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from harnesslab.compare import compare
from harnesslab.providers import OllamaProvider, PreflightError


def _write_harness(path, name, script_mode=False, num_ctx=8192, digest="sha256:deadbeef"):
    model = {"provider": "scripted", "model_id": "fake"}
    if not script_mode:
        model = {"provider": "ollama", "model_id": "llama3.1:8b", "expected_digest": digest, "num_ctx": num_ctx}
    data = {
        "name": name, "version": "1.0.0", "model": model,
        "instructions": "x" if name=="a" else "x operating rules",
        "tools_allowed": ["read_file","write_file","list_dir","run_command","calculator"],
        "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False, "approval_before_write": True},
        "budgets": {"max_steps": 5, "max_seconds": 30},
        "sensors": []
    }
    with open(path,"w") as f: json.dump(data,f)


def _write_taskset(dirpath):
    os.makedirs(dirpath, exist_ok=True)
    # two simple tasks
    for i, tid in enumerate(["t1","t2"]):
        task = {"id": tid, "prompt": f"say {tid}", "setup_files": {}, "checks": [
            {"type":"output_contains","text": tid}
        ], "script": [{"type":"final","answer": tid}], "required_tools": [], "write_approvals": []}
        with open(os.path.join(dirpath, f"{i:02d}-{tid}.json"),"w") as f: json.dump(task,f)


class FakeOllamaHandler(BaseHTTPRequestHandler):
    # class vars configured per test
    mode = "ok"  # ok | timeout_then_ok | always_timeout
    calls = 0
    requests = []
    digest = "sha256:deadbeef"

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == "/api/version":
            body = json.dumps({"version":"fake-0.0.1"}).encode()
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        if self.path == "/api/tags":
            body = json.dumps({"models":[{"name":"llama3.1:8b","digest":self.digest}]}).encode()
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length","0"))
        raw = self.rfile.read(n)
        try:
            payload = json.loads(raw.decode())
        except Exception:
            payload = {}
        FakeOllamaHandler.calls += 1
        FakeOllamaHandler.requests.append(payload)
        if self.__class__.mode == "always_timeout":
            # simulate hang by sleeping longer than client timeout; but client timeout is short in tests
            import time as _t; _t.sleep(2)
        if self.__class__.mode == "timeout_then_ok" and FakeOllamaHandler.calls <= 3:
            import time as _t; _t.sleep(2)
        # return a final answer that passes t1/t2 depending on prompt
        prompt = payload.get("messages",[{}])[-1].get("content","")
        answer = "t2" if "t2" in prompt else "t1"
        body = json.dumps({"message":{"role":"assistant","content":answer}}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)


def _start_server(handler_cls):
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_num_ctx_sent_and_recorded(tmp_path, monkeypatch):
    # fake ollama server captures options
    FakeOllamaHandler.mode = "ok"; FakeOllamaHandler.calls = 0; FakeOllamaHandler.requests = []; FakeOllamaHandler.digest="sha256:deadbeef"
    server, host = _start_server(FakeOllamaHandler)
    try:
        ha = tmp_path/"a.json"; hb=tmp_path/"b.json"; ts=tmp_path/"tasks"
        _write_harness(ha, "a", num_ctx=8192, digest="sha256:deadbeef")
        _write_harness(hb, "b", num_ctx=8192, digest="sha256:deadbeef")
        _write_taskset(ts)
        # point provider host via monkeypatch
        import harnesslab.compare as cmpmod
        real_make = cmpmod._make_provider
        def make(harness, temperature, timeout=None, num_ctx=None):
            p = real_make(harness, temperature, timeout=timeout, num_ctx=num_ctx)
            if p is not None:
                p.host = host
            return p
        monkeypatch.setattr(cmpmod, "_make_provider", make)
        monkeypatch.setattr(cmpmod, "RESULTS_DIR", str(tmp_path/"runs"))
        report_dir = compare(str(ha), str(hb), str(ts), trials=1, temperature=0.0, seed_base=1, timeout=1.0, venue="test", session_id="s1", num_ctx=8192)
        # options recorded
        assert FakeOllamaHandler.requests, "no requests captured"
        for req in FakeOllamaHandler.requests:
            assert req.get("options",{}).get("num_ctx") == 8192
        report = json.load(open(os.path.join(report_dir,"comparison.json")))
        assert report["provenance"]["a"]["num_ctx"] == 8192
        assert report["provenance"]["b"]["num_ctx"] == 8192
        # trace has num_ctx
        traces = os.listdir(os.path.join(report_dir,"a","traces"))
        t = json.load(open(os.path.join(report_dir,"a","traces",traces[0])))
        assert t.get("num_ctx") == 8192
        assert t["provenance"]["num_ctx"] == 8192
    finally:
        server.shutdown()


def test_digest_mismatch_fails_preflight(tmp_path, monkeypatch):
    FakeOllamaHandler.mode = "ok"; FakeOllamaHandler.calls = 0; FakeOllamaHandler.requests = []; FakeOllamaHandler.digest="sha256:WRONG"
    server, host = _start_server(FakeOllamaHandler)
    try:
        ha = tmp_path/"a.json"; hb=tmp_path/"b.json"; ts=tmp_path/"tasks"
        _write_harness(ha, "a", num_ctx=8192, digest="sha256:deadbeef")
        _write_harness(hb, "b", num_ctx=8192, digest="sha256:deadbeef")
        _write_taskset(ts)
        import harnesslab.compare as cmpmod
        real_make = cmpmod._make_provider
        def make(harness, temperature, timeout=None, num_ctx=None):
            p = real_make(harness, temperature, timeout=timeout, num_ctx=num_ctx)
            if p is not None: p.host = host
            return p
        monkeypatch.setattr(cmpmod, "_make_provider", make)
        monkeypatch.setattr(cmpmod, "RESULTS_DIR", str(tmp_path/"runs"))
        with pytest.raises(PreflightError):
            compare(str(ha), str(hb), str(ts), trials=1, temperature=0.0, seed_base=1, timeout=1.0, venue="test", session_id="s1", num_ctx=8192)
        # no run dir created with traces
        runs = list((tmp_path/"runs").glob("*")) if (tmp_path/"runs").exists() else []
        # compare creates dir before preflight? actually in our code preflight happens before dir creation - good
        assert runs == []
    finally:
        server.shutdown()
