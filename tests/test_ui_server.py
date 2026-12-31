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


def _fetch(port, token, path="/"):
    url = "http://127.0.0.1:%d%s" % (port, path)
    headers = {"X-HarnessLab-Token": token} if token is not None else {}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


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
    # map convenience overrides into proper nested locations
    if "approval_before_write" in overrides:
        h["permissions"]["approval_before_write"] = overrides.pop("approval_before_write")
    if "allow_write" in overrides:
        h["permissions"]["allow_write"] = overrides.pop("allow_write")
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


def test_token_via_query_param_rejected(tmp_path, monkeypatch):
    # WO-021: query-string tokens are rejected; the token must be in the
    # X-HarnessLab-Token header (the UI uses the URL fragment, not the query).
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    _write_harness(root, "bare")
    status, body = _request(port, None, "GET",
                            "/api/harnesses?token=" + token)
    assert status == 401, (status, body)
    # The same token in the header is still accepted.
    status, body = _request(port, token, "GET", "/api/harnesses")
    assert status == 200


def test_page_served_without_token_but_api_requires_token(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    # The static shell is public (no token in it); the fragment token is read
    # by the page's JS and sent in headers.
    status, headers, html = _fetch(port, None, "/")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/html")
    assert "location.hash" in html
    # Every API endpoint still requires the token.
    status, body = _request(port, None, "GET", "/api/harnesses")
    assert status == 401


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
    assert corrupt_entry["type"] == "unreadable"
    assert corrupt_entry["verdict_line"].startswith("unreadable:")
    assert "comparison.json" in corrupt_entry["verdict_line"]


def _write_scorecard_dir(root, stamp, harness_name, harness_version, gap_count, gaps=None):
    d = os.path.join(root, "runs", stamp)
    os.makedirs(d, exist_ok=True)
    report = {
        "report_id": stamp,
        "harness": {"name": harness_name, "version": harness_version,
                    "model": "scripted:scripted-local"},
        "gaps": gaps or [],
        "gap_count": gap_count,
    }
    with open(os.path.join(d, "scorecard.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh)
    return d


def _write_summary_dir(root, stamp, harness_name, harness_version, model,
                       taskset, passed, measured, unmeasured):
    d = os.path.join(root, "runs", stamp)
    os.makedirs(d, exist_ok=True)
    summary = {
        "run_id": stamp,
        "harness": {"name": harness_name, "version": harness_version, "model": model},
        "taskset": taskset,
        "total": measured,
        "measured": measured,
        "passed": passed,
        "failed": measured - passed,
        "unmeasured": unmeasured,
        "pass_rate": "%d/%d" % (passed, measured) if measured else "0/0",
        "tasks": [],
    }
    with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh)
    return d


def test_history_types_scorecard(tmp_path, monkeypatch):
    _start_server(tmp_path, monkeypatch)
    _write_scorecard_dir(tmp_path, "20260101-000000-scorecard-bare", "bare", "1.0.0", 4,
                         ["no output sensors", "write allowed without approval gate",
                          "no sensors at all", "tool allowed but not required by any task: list_dir"])
    _write_scorecard_dir(tmp_path, "20260101-000001-scorecard-guarded", "guarded", "1.0.0", 1,
                         ["tool allowed but not required by any task: list_dir"])
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    runs = {r["run_id"]: r for r in body["runs"]}
    bare = runs["20260101-000000-scorecard-bare"]
    assert bare["type"] == "scorecard"
    assert bare["readable"] is True
    assert bare["verdict_line"] == "bare v1.0.0 scorecard: 4 gap flag(s)"
    guarded = runs["20260101-000001-scorecard-guarded"]
    assert guarded["type"] == "scorecard"
    assert guarded["readable"] is True
    assert guarded["verdict_line"] == "guarded v1.0.0 scorecard: 1 gap flag(s)"


def test_history_types_single_run(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    _write_summary_dir(tmp_path, "20260102-000000-run", "bare", "1.0.0",
                       "scripted:scripted-local", "starter", 12, 12, 0)
    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    runs = {r["run_id"]: r for r in body["runs"]}
    entry = runs["20260102-000000-run"]
    assert entry["type"] == "run"
    assert entry["readable"] is True
    assert entry["verdict_line"] == (
        "bare v1.0.0 (scripted:scripted-local) over task set starter: "
        "passed 12/12 measured (0 unmeasured), failed 0/12 measured."
    )


def test_history_unknown_shape_unreadable_with_reason(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    d = os.path.join(str(tmp_path / "runs"), "20260103-000000-weird")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "notes.txt"), "w", encoding="utf-8") as fh:
        fh.write("not a run summary")
    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    entry = next(r for r in body["runs"] if r["run_id"] == "20260103-000000-weird")
    assert entry["type"] == "unreadable"
    assert entry["readable"] is False
    assert entry["verdict_line"].startswith("unreadable:")
    assert "comparison.json" in entry["verdict_line"]
    assert "scorecard.json" in entry["verdict_line"]
    assert "summary.json" in entry["verdict_line"]


def test_history_corrupt_scorecard_unreadable_with_reason(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    d = os.path.join(str(tmp_path / "runs"), "20260104-000000-scorecard-bare")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "scorecard.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json")
    status, body = _request(port, token, "GET", "/api/history")
    assert status == 200
    entry = next(r for r in body["runs"] if r["run_id"] == "20260104-000000-scorecard-bare")
    assert entry["type"] == "unreadable"
    assert entry["readable"] is False
    assert entry["verdict_line"].startswith("unreadable:")
    assert "scorecard.json" in entry["verdict_line"]


def test_page_ships_bare_guarded_defaults(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    _write_harness(root, "bare")
    _write_harness(root, "guarded")
    _write_harness(root, "decoy-variant")
    status, headers, html = _fetch(port, token, "/")
    assert status == 200
    # the page's default-selection logic names bare and guarded explicitly
    assert 'h.name === "bare"' in html, "page must default Harness A to bare"
    assert 'h.name === "guarded"' in html, "page must default Harness B to guarded"
    assert 't.name === "starter"' in html, "page must default task set to starter"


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
    assert status == 200, (status, result)
    assert "task_path" in result and result["task_path"]

    # Second capture of same task+artifact: deduped (200), not overwrite (400).
    status, result = _request(port, token, "POST", "/api/capture", {
        "run_dir": run_dir_a, "task_id": "t1", "out_dir": out_dir})
    assert status == 200, (status, result)
    assert result.get("deduped") is True
    assert "deduped" in result.get("plain_english", "").lower()


def test_ui_project_root_anchored_to_source_tree():
    # WO015-F10: project_root() anchors to the source tree (examples/ + tasks/)
    # rather than the launch cwd.
    root = ui_mod.project_root()
    assert os.path.isdir(os.path.join(root, "examples"))
    assert os.path.isdir(os.path.join(root, "tasks"))


def test_nonlocal_host_refused_without_allow_remote(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(scorecard_mod, "REPORT_PARENT", str(tmp_path / "runs"))
    rc = _ui_main(["--host", "192.168.1.1"])
    assert rc == 2


def test_compare_endpoint_passes_trials_and_seed(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare")
    hb = _write_harness(root, "guarded")
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])
    status, report = _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
        "trials": 2, "seed_base": 7,
    })
    assert status == 200, (status, report)
    assert report["trials"] == 2
    assert report["seed_base"] == 7
    row = report["tasks"][0]
    assert row["a_trials"][0]["seed"] == 7
    assert row["b_trials"][0]["seed"] == 7
    assert row["a_trials"][1]["seed"] == 8
    assert row["b_trials"][1]["seed"] == 8


def test_compare_endpoint_trials_zero_rejected(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare")
    hb = _write_harness(root, "guarded")
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])
    status, body = _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
        "trials": 0,
    })
    assert status == 400, (status, body)
    assert "trials" in body.get("error", "").lower()


def test_trace_top_level_compare_and_arm_selection(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    ha = _write_harness(root, "bare")
    hb = _write_harness(root, "guarded")
    ts = _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])
    _request(port, token, "POST", "/api/compare", {
        "harness_a": os.path.relpath(ha, root),
        "harness_b": os.path.relpath(hb, root),
        "taskset": os.path.relpath(ts, root),
    })
    latest = _request(port, token, "GET", "/api/history")[1]["runs"][0]
    assert latest["type"] == "compare"
    top = latest["dir"]
    # Top-level compare dir resolves arm a by default (WO-020 F07).
    status, trace_a = _request(port, token, "GET",
                              "/api/trace?run_dir=" + top + "&task_id=t1")
    assert status == 200, (status, trace_a)
    assert trace_a["task_id"] == "t1"
    assert trace_a["harness"]["name"] == "bare"
    # Explicit arm selection reads b/traces.
    status, trace_b = _request(port, token, "GET",
                              "/api/trace?run_dir=" + top + "&task_id=t1&arm=b")
    assert status == 200, (status, trace_b)
    assert trace_b["harness"]["name"] == "guarded"
    # Direct arm dirs still work.
    status, trace_ad = _request(port, token, "GET",
                               "/api/trace?run_dir=" + top + "/a&task_id=t1")
    assert status == 200 and trace_ad["harness"]["name"] == "bare"


def test_ui_page_has_trials_temp_seed_controls(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, headers, html = _fetch(port, token, "/")
    assert status == 200
    assert 'id="trials"' in html and 'id="temperature"' in html and 'id="seedBase"' in html
    assert "body.trials" in html and "body.seed_base" in html
