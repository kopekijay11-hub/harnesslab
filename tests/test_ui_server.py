"""UI server: token auth, path safety, compare, history, ollama gate.

Hermetic: ephemeral localhost port, temp project root via monkeypatched
project_root + RESULTS_DIR, no network, no Ollama, no corpus (inline
harnesses/task sets).
"""

import json
import os
import socket
import threading
import urllib.error
import urllib.request

import pytest

import harnesslab.compare as compare_mod
import harnesslab.runner as runner_mod
import harnesslab.scorecard as scorecard_mod
import harnesslab.ui_server as ui_mod
from harnesslab.cli import _ui_main


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(tmp_path, monkeypatch, allow_ollama=False):
    root = str(tmp_path)
    monkeypatch.setattr(ui_mod, "project_root", lambda: root)
    monkeypatch.setattr(runner_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path / "runs"))
    port = _free_port()
    token = "test-token-123"
    server = ui_mod.make_server("127.0.0.1", port, token, allow_ollama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, token, root


def _request(port, token, method, path, body=None):
    url = "http://127.0.0.1:%d%s" % (port, path)
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-HarnessLab-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _write_harness(root, name, provider="scripted", max_steps=None, **overrides):
    h = {
        "name": name, "version": "1",
        "model": {"provider": provider, "model_id": "m"},
        "instructions": "instructions",
        "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 10, "max_seconds": 60},
        "sensors": [],
    }
    if max_steps is not None:
        h["budgets"]["max_steps"] = max_steps
    h.update(overrides)
    d = os.path.join(root, "examples")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name + ".json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(h, fh)
    return p  # absolute path inside the (monkeypatched) project root


def _write_taskset(root, task_id, script, checks=None):
    d = os.path.join(root, "tasks", task_id)
    os.makedirs(d, exist_ok=True)
    task = {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": checks or [{"type": "output_contains", "text": "done"}],
        "script": script, "required_tools": [], "write_approvals": [],
    }
    with open(os.path.join(d, task_id + ".json"), "w", encoding="utf-8") as fh:
        json.dump(task, fh)
    return d


def test_harnesses_endpoint_requires_token(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    _write_harness(root, "bare")
    # no token -> 401
    status, body = _request(port, None, "GET", "/api/harnesses")
    assert status == 401 and "token" in body.get("error", "").lower()
    # wrong token -> 401
    status, body = _request(port, "wrong", "GET", "/api/harnesses")
    assert status == 401
    # right token -> 200
    status, body = _request(port, token, "GET", "/api/harnesses")
    assert status == 200 and len(body["harnesses"]) == 1
    assert body["harnesses"][0]["name"] == "bare"


def test_token_via_query_param(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    _write_harness(root, "bare")
    status, body = _request(port, None, "GET",
                            "/api/harnesses?token=" + token)
    assert status == 200


def test_path_traversal_refused(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    for evil in ["../../../etc/passwd", "/etc/passwd"]:
        status, body = _request(port, token, "GET",
                                "/api/scorecard?harness=" + evil)
        assert status == 400, (evil, status, body)
        assert "refused" in body.get("error", "").lower()


def test_compare_endpoint_verdict_line(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare", max_steps=10)
    hb = _write_harness(root, "guarded", max_steps=10, approval_before_write=True,
                        sensors=[{"type": "output_not_contains", "text": "done"}])
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])

    status, report = _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
    })
    assert status == 200, (status, report)
    assert "verdict_line" in report and report["verdict_line"].strip()
    assert report["a"]["measured"] == 1
    assert report["b"]["measured"] == 1
    assert report["a"]["unmeasured"] == 0
    assert report["b"]["unmeasured"] == 0
    assert "report_dir" in report

    # same verdict line as calling the engine directly (deterministic)
    report_dir = compare_mod.compare(ha, hb, ts)
    with open(os.path.join(report_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        direct = json.load(fh)
    assert report["verdict_line"] == direct["verdict_line"]


def test_history_lists_run_and_labels_corrupt(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare", max_steps=10)
    hb = _write_harness(root, "guarded", max_steps=10)
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])
    _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
    })

    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    runs = body["runs"]
    assert len(runs) >= 1
    latest = runs[0]
    assert latest["type"] == "compare"
    assert latest["readable"] is True
    assert latest["verdict_line"] != "unreadable"
    assert latest["verdict_line"].strip()

    # corrupt entry: a run dir with invalid comparison.json
    runs_dir = str(tmp_path / "runs")
    corrupt = os.path.join(runs_dir, "corrupt-entry")
    os.makedirs(corrupt, exist_ok=True)
    with open(os.path.join(corrupt, "comparison.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json")

    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    ids = [r["run_id"] for r in body["runs"]]
    assert "corrupt-entry" in ids
    corrupt_entry = next(r for r in body["runs"] if r["run_id"] == "corrupt-entry")
    assert corrupt_entry["readable"] is False
    assert corrupt_entry["verdict_line"] == "unreadable"


def test_ollama_harness_refused_without_flag(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch, allow_ollama=False)
    ha = _write_harness(root, "bare", max_steps=10)
    ho = _write_harness(root, "ollama-h", provider="ollama", max_steps=10)
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])

    status, body = _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(ho, root),
        "taskset": os.path.relpath(ts, root),
    })
    assert status == 403, (status, body)
    err = body.get("error", "").lower()
    assert "ollama" in err
    assert "go-ahead" in err or "--allow-ollama" in err

    # scorecard on ollama also refused
    status, body = _request(port, token, "GET",
                            "/api/scorecard?harness=" + os.path.relpath(ho, root))
    assert status == 403

    # scripted still works
    status, body = _request(port, token, "GET", "/api/harnesses")
    assert status == 200


def test_trace_and_capture_endpoints(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare", max_steps=1)
    hb = _write_harness(root, "guarded", max_steps=10)
    ts = _write_taskset(root, "t1", [
        {"type": "tool", "tool": "read_file", "args": {"path": "a.txt"}},
        {"type": "tool", "tool": "read_file", "args": {"path": "b.txt"}},
        {"type": "final", "answer": "done"},
    ], checks=[{"type": "output_contains", "text": "done"}])
    _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
    })

    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    latest = body["runs"][0]
    assert latest["type"] == "compare"

    run_dir_a = latest["dir"] + "/a"
    status, trace = _request(port, token, "GET",
                             "/api/trace?run_dir=" + run_dir_a + "&task_id=t1")
    assert status == 200, (status, trace)
    assert trace["task_id"] == "t1"
    assert "verdict" in trace

    status, body = _request(port, token, "GET",
                            "/api/trace?run_dir=" + run_dir_a + "&task_id=nonexistent")
    assert status == 404

    out_dir = os.path.join(str(tmp_path), "captured")
    status, result = _request(port, token, "POST", "/api/capture", {
        "run_dir": run_dir_a, "task_id": "t1", "out_dir": out_dir})
    assert status == 200, (status, result)
    assert "task_path" in result and result["task_path"]

    status, result = _request(port, token, "POST", "/api/capture", {
        "run_dir": run_dir_a, "task_id": "t1", "out_dir": out_dir})
    assert status == 400
    err = result.get("error", "").lower()
    assert "overwrite" in err or "refus" in err


def test_nonlocal_host_refused_without_allow_remote(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path / "runs"))
    rc = _ui_main(["--host", "192.168.1.1"])
    assert rc == 2
