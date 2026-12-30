import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import harnesslab.compare as compare_mod
from harnesslab.compare import compare
from harnesslab.config import parse_harness
from harnesslab.providers import OllamaProvider, PreflightError


def _write_task(taskset_dir, task_id, script, checks=None):
    task = {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": checks or [{"type": "output_contains", "text": "ok"}],
        "script": script, "required_tools": [], "write_approvals": [],
    }
    with open(os.path.join(taskset_dir, f"{task_id}.json"), "w") as fh:
        json.dump(task, fh)


def _harness(name, provider="scripted", model_id="scripted-local", digest=None):
    model = {"provider": provider, "model_id": model_id}
    if digest is not None:
        model["expected_digest"] = digest
    return {
        "name": name, "version": "1.0.0", "model": model,
        "instructions": "Do the task.", "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": False, "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 5, "max_seconds": 30}, "sensors": [],
    }


class _OllamaHandler(BaseHTTPRequestHandler):
    model_name = "llama3.1:8b"
    digest = "sha256:good"
    version = "0.test"
    fail_chat = False

    def do_GET(self):  # noqa: N802
        if self.path == "/api/version":
            body = json.dumps({"version": self.version}).encode()
        elif self.path == "/api/tags":
            body = json.dumps({"models": [{"name": self.model_name, "digest": self.digest}]}).encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        if length:
            self.rfile.read(length)
        if self.fail_chat:
            self.send_response(500)
            body = b'{"error":"boom"}'
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        payload = {"message": {"role": "assistant", "content": "ok"}, "done": True}
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def _start_server(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def test_preflight_refuses_dead_endpoint():
    p = OllamaProvider("llama3.1:8b", host="http://127.0.0.1:59999", timeout=0.2)
    with pytest.raises(PreflightError) as e:
        p.preflight()
    assert "No trials were attempted" in str(e.value)
    assert "cannot reach" in str(e.value)


def test_preflight_refuses_digest_mismatch():
    handler = type("H", (_OllamaHandler,), {"digest": "sha256:actual"})
    srv = _start_server(handler)
    try:
        host = f"http://127.0.0.1:{srv.server_port}"
        p = OllamaProvider("llama3.1:8b", host=host, timeout=1.0, expected_digest="sha256:expected")
        with pytest.raises(PreflightError) as e:
            p.preflight()
        msg = str(e.value)
        assert "digest mismatch" in msg
        assert "No trials were attempted" in msg
    finally:
        srv.shutdown(); srv.server_close()


def test_preflight_success_records_provenance():
    handler = type("H", (_OllamaHandler,), {"digest": "sha256:gooddigest", "version": "0.9.9"})
    srv = _start_server(handler)
    try:
        host = f"http://127.0.0.1:{srv.server_port}"
        p = OllamaProvider("llama3.1:8b", host=host, timeout=1.0, expected_digest="sha256:gooddigest")
        prov = p.preflight()
        assert prov["model_digest_actual"] == "sha256:gooddigest"
        assert prov["digest_verified"] is True
        assert prov["ollama_version"] == "0.9.9"
        assert prov["endpoint_host"] == host
    finally:
        srv.shutdown(); srv.server_close()


def test_ollama_digest_prefix_must_not_match_exact(tmp_path):
    # WO015-F03: an expected digest that is only a PREFIX of the actual digest
    # must NOT match under exact equality (the old startswith would accept it).
    handler = type("H", (_OllamaHandler,), {"digest": "sha256:abcdef0123456789", "version": "0.9.9"})
    srv = _start_server(handler)
    try:
        host = f"http://127.0.0.1:{srv.server_port}"
        p = OllamaProvider("llama3.1:8b", host=host, timeout=1.0, expected_digest="sha256:abcdef")
        with pytest.raises(PreflightError, match="digest mismatch"):
            p.preflight()
    finally:
        srv.shutdown(); srv.server_close()


def test_ollama_health_check_fail_path_dead_host():
    # WO015-F11: ollama health-check fail path returns False, never raises.
    p = OllamaProvider("m", host="http://127.0.0.1:1", timeout=0.2)
    assert p.health_check() is False


def test_compare_preflight_dead_endpoint_no_trials(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    _write_task(str(taskset), "t1", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a", provider="ollama", model_id="llama3.1:8b")))
    hb.write_text(json.dumps(_harness("b", provider="ollama", model_id="llama3.1:8b")))
    # point providers at dead port by monkeypatching _make_provider
    real_make = compare_mod._make_provider
    def fake_make(harness, temperature, timeout=None, num_ctx=None):
        if harness.model.provider == "ollama":
            return OllamaProvider(harness.model.model_id, host="http://127.0.0.1:59999", timeout=0.2, temperature=temperature)
        return None
    monkeypatch.setattr(compare_mod, "_make_provider", fake_make)
    with pytest.raises(PreflightError) as e:
        compare(str(ha), str(hb), str(taskset), trials=2)
    assert "No trials were attempted" in str(e.value)
    # no comparison dir with results created
    runs = list((tmp_path / "runs").glob("*-compare")) if (tmp_path / "runs").exists() else []
    # may have created dir? preflight happens before dir creation in our impl
    assert runs == []


def test_fail_fast_aborts_and_marks_not_attempted(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    # 5 tasks, trials=1 => 5 per arm
    for i in range(5):
        _write_task(str(taskset), f"t{i}", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a", provider="ollama", model_id="llama3.1:8b")))
    hb.write_text(json.dumps(_harness("b", provider="ollama", model_id="llama3.1:8b")))

    # preflight passes, chat fails
    handler = type("H", (_OllamaHandler,), {"fail_chat": True})
    srv = _start_server(handler)
    try:
        host = f"http://127.0.0.1:{srv.server_port}"
        def fake_make(harness, temperature, timeout=None, num_ctx=None):
            return OllamaProvider(harness.model.model_id, host=host, timeout=1.0, temperature=temperature,
                                  expected_digest=getattr(harness.model, "expected_digest", None))
        monkeypatch.setattr(compare_mod, "_make_provider", fake_make)
        report_dir = compare(str(ha), str(hb), str(taskset), trials=1, fail_fast_consecutive_unmeasured=3)
    finally:
        srv.shutdown(); srv.server_close()

    report = json.load(open(os.path.join(report_dir, "comparison.json")))
    assert report["aborted"] is True
    assert "fail_fast=3" in report["abort_reason"]
    # Interleaved order: A-t0 fail, B-t0 fail, A-t1 fail -> abort at 3rd consecutive.
    # Arm A: t0, t1 unmeasured; t2-t4 not attempted. Arm B: t0 unmeasured; t1-t4 not attempted.
    assert report["a"]["unmeasured"] == 2
    assert report["a"]["not_attempted"] == 3
    assert report["a"]["measured"] == 0
    assert report["b"]["unmeasured"] == 1
    assert report["b"]["not_attempted"] == 4
    assert report["b"]["measured"] == 0
    # Counts balanced within one paired unit at abort.
    assert abs(report["a"]["unmeasured"] - report["b"]["unmeasured"]) <= 1
    assert abs(report["a"]["not_attempted"] - report["b"]["not_attempted"]) <= 1
    assert "not attempted" in report["verdict_line"].lower()


def test_checkpoint_resume_equals_uninterrupted(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    for i in range(3):
        _write_task(str(taskset), f"t{i}", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a")))
    hb.write_text(json.dumps(_harness("b")))

    # uninterrupted
    d1 = compare(str(ha), str(hb), str(taskset), trials=2, seed_base=99)
    r1 = json.load(open(os.path.join(d1, "comparison.json")))

    # interrupted after 2 trials of arm a: monkeypatch run_task to raise on 3rd call
    call = {"n": 0}
    real = compare_mod.run_task
    def flaky(*a, **k):
        call["n"] += 1
        if call["n"] == 3:
            raise RuntimeError("boom")
        return real(*a, **k)
    monkeypatch.setattr(compare_mod, "run_task", flaky)
    with pytest.raises(RuntimeError):
        compare(str(ha), str(hb), str(taskset), trials=2, seed_base=99)
    # find partial dir (has checkpoint)
    dirs = sorted((tmp_path / "runs").glob("*-compare"))
    partial = [d for d in dirs if d.as_posix() != d1][-1]
    # resume
    monkeypatch.setattr(compare_mod, "run_task", real)
    d2 = compare(str(ha), str(hb), str(taskset), trials=2, seed_base=99, resume_dir=str(partial))
    r2 = json.load(open(os.path.join(d2, "comparison.json")))
    assert d2 == str(partial)
    # compare key stats (seconds differ on rerun; verdict-relevant fields must match)
    for arm in ("a","b"):
        for k in ("passed","failed","unmeasured","not_attempted","measured","total","pass_rate","steps","tool_calls"):
            assert r1[arm][k] == r2[arm][k]
    assert len(r1["tasks"]) == len(r2["tasks"])
    for t1,t2 in zip(r1["tasks"], r2["tasks"]):
        for k in ("task_id","a_verdict","b_verdict","a_passed","b_passed","a_measured","b_measured","a_unmeasured","b_unmeasured","a_not_attempted","b_not_attempted","flip"):
            assert t1[k] == t2[k]


def test_interleaved_order_proves_ab_alternation(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    for i in range(3):
        _write_task(str(taskset), f"t{i}", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a")))
    hb.write_text(json.dumps(_harness("b")))

    order = []
    real = compare_mod.run_task
    def recording(harness, task, run_dir, task_index, trial_index=0, provider=None,
                  temperature=None, seed=None, provenance=None):
        arm = "a" if harness.name == "a" else "b"
        order.append((arm, task.id, trial_index))
        return real(harness, task, run_dir, task_index, trial_index=trial_index,
                    provider=provider, temperature=temperature, seed=seed,
                    provenance=provenance)
    monkeypatch.setattr(compare_mod, "run_task", recording)
    d = compare(str(ha), str(hb), str(taskset), trials=2, seed_base=99)
    # Expected: for each task i, trial j: A then B
    expected = []
    for i in range(3):
        for j in range(2):
            expected.append(("a", f"t{i}", j))
            expected.append(("b", f"t{i}", j))
    assert order == expected, f"order not interleaved: {order}"
    report = json.load(open(os.path.join(d, "comparison.json")))
    assert report["a"]["measured"] == 6
    assert report["b"]["measured"] == 6
    assert report["aborted"] is False


def test_interleaved_aggregate_equals_sequential(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    for i in range(3):
        _write_task(str(taskset), f"t{i}", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a")))
    hb.write_text(json.dumps(_harness("b")))
    d = compare(str(ha), str(hb), str(taskset), trials=2, seed_base=99)
    report = json.load(open(os.path.join(d, "comparison.json")))
    # Scripted, no failures: aggregate identical to sequential execution.
    assert report["a"]["passed"] == 6 and report["a"]["failed"] == 0
    assert report["b"]["passed"] == 6 and report["b"]["failed"] == 0
    assert report["a"]["unmeasured"] == 0 and report["b"]["unmeasured"] == 0
    assert report["a"]["not_attempted"] == 0 and report["b"]["not_attempted"] == 0
    assert report["fixed"] == 0 and report["broke"] == 0
    assert report["aborted"] is False


def test_resume_refuses_hash_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    _write_task(str(taskset), "t0", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a")))
    hb.write_text(json.dumps(_harness("b")))
    # create partial by interrupting? easier: run once then tamper checkpoint
    d1 = compare(str(ha), str(hb), str(taskset), trials=1)
    # change taskset
    _write_task(str(taskset), "t0", [{"type":"final","answer":"DIFFERENT"}])
    with pytest.raises(PreflightError) as e:
        compare(str(ha), str(hb), str(taskset), trials=1, resume_dir=d1)
    assert "identity mismatch" in str(e.value)


def test_provenance_fields_in_trace_and_report(tmp_path, monkeypatch):
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    _write_task(str(taskset), "t0", [{"type":"final","answer":"ok"}])
    ha = tmp_path / "a.json"; hb = tmp_path / "b.json"
    ha.write_text(json.dumps(_harness("a")))
    hb.write_text(json.dumps(_harness("b")))
    d = compare(str(ha), str(hb), str(taskset), trials=1, venue="colab", session_id="sess-1")
    report = json.load(open(os.path.join(d, "comparison.json")))
    assert report["provenance"]["a"]["venue"] == "colab"
    assert report["provenance"]["a"]["session_id"] == "sess-1"
    assert report["provenance"]["a"]["provider"] == "scripted"
    # trace has provenance
    traces_dir = os.path.join(d, "a", "traces")
    names = sorted(os.listdir(traces_dir))
    tr = json.load(open(os.path.join(traces_dir, names[0])))
    assert tr["provenance"]["venue"] == "colab"
    assert tr["provenance"]["session_id"] == "sess-1"
    assert "digest_verified" in tr["provenance"]

