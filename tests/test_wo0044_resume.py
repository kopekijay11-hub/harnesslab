import json, os, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from harnesslab.compare import compare


def _write_harness(path, name, num_ctx=8192, digest="sha256:deadbeef"):
    data = {
        "name": name, "version": "1.0.0",
        "model": {"provider": "ollama", "model_id": "llama3.1:8b", "expected_digest": digest, "num_ctx": num_ctx},
        "instructions": "x",
        "tools_allowed": ["read_file","write_file","list_dir","run_command","calculator"],
        "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False, "approval_before_write": True},
        "budgets": {"max_steps": 5, "max_seconds": 30},
        "sensors": []
    }
    with open(path,"w") as f: json.dump(data,f)


def _write_taskset(dirpath):
    os.makedirs(dirpath, exist_ok=True)
    for i, tid in enumerate(["t1","t2","t3"]):
        task = {"id": tid, "prompt": f"say {tid}", "setup_files": {}, "checks": [
            {"type":"output_contains","text": tid}
        ], "script": [{"type":"final","answer": tid}], "required_tools": [], "write_approvals": []}
        with open(os.path.join(dirpath, f"{i:02d}-{tid}.json"),"w") as f: json.dump(task,f)


class Handler(BaseHTTPRequestHandler):
    mode = "ok"  # ok | fail_after_n
    calls = 0
    fail_after = 999
    digest = "sha256:deadbeef"
    def log_message(self, fmt, *args): return
    def do_GET(self):
        if self.path == "/api/version":
            body = json.dumps({"version":"fake-0.0.1"}).encode()
        elif self.path == "/api/tags":
            body = json.dumps({"models":[{"name":"llama3.1:8b","digest":self.__class__.digest}]}).encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length","0"))
        raw = self.rfile.read(n)
        payload = json.loads(raw.decode())
        self.__class__.calls += 1
        if self.__class__.mode == "fail_after_n" and self.__class__.calls > self.__class__.fail_after:
            import time as _t; _t.sleep(2)
        prompt = payload.get("messages",[{}])[-1].get("content","")
        answer = "t3" if "t3" in prompt else ("t2" if "t2" in prompt else "t1")
        body = json.dumps({"message":{"role":"assistant","content":answer}}).encode()
        try:
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
        except BrokenPipeError:
            return


def _start(handler):
    server = HTTPServer(("127.0.0.1",0), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True); t.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_resume_reruns_only_not_attempted(tmp_path, monkeypatch):
    # First run: fail after 2 chat calls (so t1a,t1b succeed? actually each call is a chat)
    # 3 tasks * 1 trial * 2 arms = 6 calls. We'll fail after 3 calls => t1a ok, t1b ok, t2a ok then t2b timeout => fail-fast maybe
    Handler.mode="fail_after_n"; Handler.calls=0; Handler.fail_after=3; Handler.digest="sha256:deadbeef"
    server, host = _start(Handler)
    import harnesslab.compare as cmpmod
    real_make = cmpmod._make_provider
    def make(harness, temperature, timeout=None, num_ctx=None):
        p = real_make(harness, temperature, timeout=timeout, num_ctx=num_ctx)
        if p is not None: p.host = host
        return p
    monkeypatch.setattr(cmpmod, "_make_provider", make)
    monkeypatch.setattr(cmpmod, "RESULTS_DIR", str(tmp_path/"runs"))
    ha=tmp_path/"a.json"; hb=tmp_path/"b.json"; ts=tmp_path/"tasks"
    _write_harness(ha,'a'); _write_harness(hb,'b'); _write_taskset(ts)
    try:
        report_dir = compare(str(ha),str(hb),str(ts),trials=1,temperature=0.0,seed_base=1,fail_fast_consecutive_unmeasured=2,timeout=0.5,venue='test',session_id='s1',num_ctx=8192)
    finally:
        server.shutdown()

    report = json.load(open(os.path.join(report_dir,'comparison.json')))
    # some not attempted due to abort
    assert report['aborted'] is True
    a_na = report['a']['not_attempted']
    b_na = report['b']['not_attempted']
    assert a_na + b_na > 0
    # record which traces exist
    a_traces = sorted(os.listdir(os.path.join(report_dir,'a','traces')))
    b_traces = sorted(os.listdir(os.path.join(report_dir,'b','traces'))) if os.path.isdir(os.path.join(report_dir,'b','traces')) else []

    # Resume with healthy server
    Handler2 = type('Handler2', (Handler,), {})
    Handler2.mode='ok'; Handler2.calls=0; Handler2.fail_after=999; Handler2.digest="sha256:deadbeef"
    server2, host2 = _start(Handler2)
    def make2(harness, temperature, timeout=None, num_ctx=None):
        p = real_make(harness, temperature, timeout=timeout, num_ctx=num_ctx)
        if p is not None: p.host = host2
        return p
    monkeypatch.setattr(cmpmod, '_make_provider', make2)
    try:
        report_dir2 = compare(str(ha),str(hb),str(ts),trials=1,temperature=0.0,seed_base=1,fail_fast_consecutive_unmeasured=2,timeout=1.0,venue='test',session_id='s1',num_ctx=8192,resume_dir=report_dir)
    finally:
        server2.shutdown()
    assert report_dir2 == report_dir
    report2 = json.load(open(os.path.join(report_dir,'comparison.json')))
    assert report2['aborted'] is False
    assert report2['a']['not_attempted'] == 0
    assert report2['b']['not_attempted'] == 0
    # Measured/unmeasured from first run are preserved (never re-rolled); only not-attempted rerun.
    assert report2['a']['measured'] == report['a']['measured']
    assert report2['a']['unmeasured'] == report['a']['unmeasured']
    assert report2['b']['measured'] >= report['b']['measured']
    assert report2['b']['unmeasured'] == report['b']['unmeasured']
    # original traces unchanged
    a_traces2 = sorted(os.listdir(os.path.join(report_dir,'a','traces')))
    b_traces2 = sorted(os.listdir(os.path.join(report_dir,'b','traces')))
    assert len(a_traces2) == 3
    assert len(b_traces2) == 3
    for n in a_traces:
        assert n in a_traces2
    for n in b_traces:
        assert n in b_traces2
    # only not-attempted were rerun: total new chat calls on resume server <= number of not_attempted units
    assert Handler2.calls <= (a_na + b_na) + 2  # small slack for preflight health checks if any
