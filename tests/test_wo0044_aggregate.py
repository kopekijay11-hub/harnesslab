import json, os, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from harnesslab.compare import compare

def _write_harness(path, name, num_ctx=8192, digest="sha256:deadbeef"):
    data = {"name": name, "version": "1.0.0",
        "model": {"provider": "ollama", "model_id": "llama3.1:8b", "expected_digest": digest, "num_ctx": num_ctx},
        "instructions": "x","tools_allowed":["read_file","write_file","list_dir","run_command","calculator"],
        "permissions":{"sandbox_only":True,"allow_write":True,"allow_network":False,"approval_before_write":True},
        "budgets":{"max_steps":5,"max_seconds":30},"sensors":[]}
    json.dump(data, open(path,'w'))

def _write_taskset(dirpath):
    os.makedirs(dirpath, exist_ok=True)
    for i, tid in enumerate(["t1","t2","t3"]):
        task = {"id": tid, "prompt": f"say {tid}", "setup_files": {}, "checks":[{"type":"output_contains","text": tid}],
                "script":[{"type":"final","answer": tid}], "required_tools": [], "write_approvals": []}
        json.dump(task, open(os.path.join(dirpath, f"{i:02d}-{tid}.json"),"w"))

class H(BaseHTTPRequestHandler):
    calls=0; fail_after=999; digest="sha256:deadbeef"; mode="ok"
    def log_message(self,*a): return
    def do_GET(self):
        b=json.dumps({"version":"v","models":[{"name":"llama3.1:8b","digest":self.__class__.digest}]} if self.path=="/api/tags" else {"version":"v"}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        n=int(self.headers.get("Content-Length","0")); payload=json.loads(self.rfile.read(n).decode())
        type(self).calls+=1
        if type(self).mode=="fail_after_n" and type(self).calls>type(self).fail_after:
            import time; time.sleep(2)
        prompt=payload.get("messages",[{}])[-1].get("content","")
        ans="t3" if "t3" in prompt else ("t2" if "t2" in prompt else "t1")
        b=json.dumps({"message":{"role":"assistant","content":ans}}).encode()
        try:
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
        except BrokenPipeError:
            pass

def start(h):
    s=HTTPServer(("127.0.0.1",0),h); threading.Thread(target=s.serve_forever,daemon=True).start(); return s, f"http://127.0.0.1:{s.server_port}"

def test_abort_partial_aggregate_matches_traces(tmp_path, monkeypatch):
    # 3 tasks * 1 trial *2 arms = 6 units. fail after 3 chat calls -> abort midstream.
    H.calls=0; H.fail_after=3; H.digest="sha256:deadbeef"; H.mode="fail_after_n"
    srv, host = start(H)
    import harnesslab.compare as cmpmod
    real_make=cmpmod._make_provider
    def make(harness, temperature, timeout=None, num_ctx=None):
        p=real_make(harness,temperature,timeout=timeout,num_ctx=num_ctx)
        if p: p.host=host
        return p
    monkeypatch.setattr(cmpmod,'_make_provider',make)
    monkeypatch.setattr(cmpmod,'RESULTS_DIR',str(tmp_path/'runs'))
    ha=tmp_path/'a.json'; hb=tmp_path/'b.json'; ts=tmp_path/'tasks'
    _write_harness(ha,'a'); _write_harness(hb,'b'); _write_taskset(ts)
    try:
        report_dir=compare(str(ha),str(hb),str(ts),trials=1,temperature=0.0,seed_base=1,fail_fast_consecutive_unmeasured=2,timeout=0.5,venue='test',session_id='s',num_ctx=8192)
    finally:
        srv.shutdown()
    report=json.load(open(os.path.join(report_dir,'comparison.json')))
    # derive counts from traces
    def count_arm(arm):
        d=os.path.join(report_dir,arm,'traces')
        files=sorted(os.listdir(d)) if os.path.isdir(d) else []
        verdicts={}
        for fn in files:
            t=json.load(open(os.path.join(d,fn)))
            v=t['verdict']; verdicts[v]=verdicts.get(v,0)+1
        return len(files), verdicts
    a_n, a_v = count_arm('a')
    b_n, b_v = count_arm('b')
    # every trace is an executed unit; report must match exactly
    assert report['a']['measured'] == a_v.get('PASS',0)+a_v.get('FAIL',0)
    assert report['a']['unmeasured'] == a_v.get('UNMEASURED',0)
    assert report['a']['passed'] == a_v.get('PASS',0)
    assert report['a']['failed'] == a_v.get('FAIL',0)
    assert report['a']['not_attempted'] == 3 - a_n
    assert report['b']['measured'] == b_v.get('PASS',0)+b_v.get('FAIL',0)
    assert report['b']['unmeasured'] == b_v.get('UNMEASURED',0)
    assert report['b']['not_attempted'] == 3 - b_n
    # totals
    assert report['a']['total'] == 3
    assert report['b']['total'] == 3
    # no NOT_ATTEMPTED traces written
    for arm in ['a','b']:
        d=os.path.join(report_dir,arm,'traces')
        if not os.path.isdir(d): continue
        for fn in os.listdir(d):
            t=json.load(open(os.path.join(d,fn)))
            assert t['verdict'] != 'NOT_ATTEMPTED'
