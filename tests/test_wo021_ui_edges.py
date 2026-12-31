"""WO-021: UI server error branches, history variants, and token auth edges.

Hermetic: temp project root via monkeypatched project_root/RESULTS_DIR, no
network, no Ollama, no corpus.
"""

import json
import os

import pytest

import harnesslab.capture as capture_mod
from harnesslab.capture import CaptureError
from tests.test_ui_server import (
    _request,
    _start_server,
    _write_harness,
    _write_taskset,
)


def _post_json(server, port, token, path, body):
    return _request(port, token, "POST", path, body)


def test_save_variant_error_branches(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    try:
        _write_harness(root, "base", allow_write=True)

        cases = [
            ({}, "harness name is required"),
            ({"name": "  "}, "harness name is required"),
            ({"name": "x", "provider": "bogus"}, "unknown provider"),
            ({"name": "x", "provider": "ollama"}, "cannot create an ollama"),
            ({"name": "x", "provider": "openai_compatible"}, "base_url is required"),
            ({"name": "x", "provider": "openai_compatible",
              "base_url": "http://x"}, "api_key_env"),
            ({"name": "x", "max_steps": "many"}, "must be numbers"),
            ({"name": "x", "max_steps": 0}, None),  # schema validation below
        ]
        for body, needle in cases[:-1]:
            code, res = _post_json(server, port, token, "/api/harness/save", body)
            assert code == 400, (body, code, res)
            if needle:
                assert needle in res["error"], (body, res)

        # Schema-invalid budget is refused by parse_harness.
        code, res = _post_json(server, port, token, "/api/harness/save",
                              {"name": "x", "max_steps": 0})
        assert code == 400

        # base_path preserves allow_write when the builder omits the control.
        code, saved = _post_json(server, port, token, "/api/harness/save", {
            "name": "From Base", "base_path": "examples/base.json",
        })
        assert code == 200, (code, saved)
        with open(os.path.join(root, saved["path"]), encoding="utf-8") as fh:
            saved_h = json.load(fh)
        assert saved_h["permissions"]["allow_write"] is True

        # Overwrite is refused.
        code, res = _post_json(server, port, token, "/api/harness/save", {
            "name": "From Base", "base_path": "examples/base.json",
        })
        assert code == 400 and "refusing to overwrite" in res["error"]
    finally:
        server.shutdown()


def test_save_import_errors_and_overwrite(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    try:
        code, res = _post_json(server, port, token, "/api/import/save", {
            "content": "id,prompt,expected_output\nt1,A,hi\n", "format": "csv"})
        assert code == 400 and "name is required" in res["error"]
        code, res = _post_json(server, port, token, "/api/import/save", {
            "name": "Same", "content": "id,prompt,expected_output\nt1,,hi\n",
            "format": "csv"})
        assert code == 400 and "row 1" in res["error"]
        body = {"name": "Same", "content": "id,prompt,expected_output\nt1,A,hi\n",
                "format": "csv"}
        assert _post_json(server, port, token, "/api/import/save", body)[0] == 200
        code, res = _post_json(server, port, token, "/api/import/save", body)
        assert code == 400 and "refusing to overwrite" in res["error"]
    finally:
        server.shutdown()


def test_history_variants(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    try:
        runs = os.path.join(root, "runs")
        os.makedirs(os.path.join(runs, "bad-scorecard"))
        with open(os.path.join(runs, "bad-scorecard", "scorecard.json"), "w") as fh:
            fh.write("{ not json")
        os.makedirs(os.path.join(runs, "bad-summary"))
        with open(os.path.join(runs, "bad-summary", "summary.json"), "w") as fh:
            fh.write("{ not json")
        os.makedirs(os.path.join(runs, "empty"))
        code, res = _request(port, token, "GET", "/api/history")
        assert code == 200
        by_id = {r["run_id"]: r for r in res["runs"]}
        assert by_id["bad-scorecard"]["type"] == "unreadable"
        assert "invalid scorecard.json" in by_id["bad-scorecard"]["verdict_line"]
        assert by_id["bad-summary"]["type"] == "unreadable"
        assert "invalid summary.json" in by_id["bad-summary"]["verdict_line"]
        assert by_id["empty"]["type"] == "unreadable"
        assert "no machine-readable summary" in by_id["empty"]["verdict_line"]
    finally:
        server.shutdown()


def test_trace_report_capture_error_edges(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    try:
        _write_harness(root, "bare", max_steps=2)
        _write_taskset(root, "t1", [{"type": "final", "answer": "done"}])
        code, cmp = _request(port, token, "POST", "/api/compare", {
            "harness_a": "examples/bare.json", "harness_b": "examples/bare.json",
            "taskset": "tasks/t1"})
        assert code == 200, cmp
        run_dir = cmp["report_dir"]

        # Traversal / missing paths are refused or 404, not served.
        for path in ("/api/trace?run_dir=../etc/passwd&task_id=t1",
                     "/api/report?run_dir=../etc/passwd",
                     "/api/capture?run_dir=../etc/passwd"):
            code, res = _request(port, token, "GET", path)
            assert code in (400, 404), (path, code, res)

        # Missing task/run and capture of an unknown task are errors.
        code, res = _request(port, token, "GET",
                             "/api/trace?run_dir=" + run_dir + "&task_id=nope")
        assert code == 404
        code, res = _request(port, token, "GET",
                             "/api/report?run_dir=" + run_dir + "/missing")
        assert code == 404
        code, res = _request(port, token, "POST", "/api/capture", {
            "run_dir": run_dir, "task_id": "nope", "out_dir": "tasks/captured"})
        assert code in (400, 404), (code, res)
    finally:
        server.shutdown()


def test_handler_auth_json_and_internal_errors(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    try:
        # POST without token -> 401.
        code, res = _request(port, None, "POST", "/api/compare", {})
        assert code == 401

        # Unknown GET/POST paths -> 404.
        assert _request(port, token, "GET", "/api/nope")[0] == 404
        assert _request(port, token, "POST", "/api/nope", {})[0] == 404

        # Invalid JSON body is tolerated as {} and then refused as 400.
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/compare", data=b"{not json",
            headers={"Content-Type": "application/json",
                     "X-HarnessLab-Token": token}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            assert False, "expected 400"
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # Internal error -> 500; CaptureError -> 400 (the handler's mapping).
        def boom(*a, **k):
            raise RuntimeError("boom")
        monkeypatch.setattr(server.app, "run_compare", boom)
        assert _request(port, token, "POST", "/api/compare",
                        {"harness_a": "examples/bare.json",
                         "harness_b": "examples/bare.json",
                         "taskset": "tasks/t1"})[0] == 500

        def cap_err(*a, **k):
            raise CaptureError("capture exploded")
        monkeypatch.setattr(server.app, "run_capture", cap_err)
        code, res = _request(port, token, "POST", "/api/capture",
                             {"run_dir": "runs/x", "task_id": "t",
                              "out_dir": "tasks/captured"})
        assert code == 400 and "capture exploded" in res["error"]
    finally:
        server.shutdown()
