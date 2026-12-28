"""HarnessLab UI server: a local http.server front door over the existing engine.

Stdlib only (http.server). Binds 127.0.0.1 by default. One random token per
launch gates every API request (header or query, constant-time compare).
Drives compare/scorecard/capture/runner functions directly -- never shells out,
never reimplements verdict logic.

Part 1 of WO-003: core server, token auth, path safety, ollama gate, and the
API endpoints (list/compare/scorecard/history/trace/capture) plus the `ui`
CLI command. The page and variant builder are added in Parts 2 and 3.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .compare import compare as _engine_compare
from .capture import capture as _engine_capture, CaptureError
from .config import ValidationError, load_harness, load_task_set
from . import runner as _runner_mod

EXAMPLES_DIR = "examples"
TASKS_DIR = "tasks"
CAPTURED_DIR = os.path.join(TASKS_DIR, "captured")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def project_root() -> str:
    return os.path.abspath(os.path.curdir)


def _resolve_safe(path_str: str, must_exist: bool = True, must_be: str | None = None) -> str:
    """Resolve path_str relative to the project root; refuse anything escaping it.

    Handles ../ traversal, absolute paths outside the project, and symlinks
    that escape (realpath follows them). must_be: "file", "dir", or None.
    """
    if not path_str or not isinstance(path_str, str):
        raise UiError(400, "path parameter is required")
    root_real = os.path.realpath(project_root())
    resolved = os.path.realpath(os.path.join(project_root(), path_str))
    if resolved != root_real and not resolved.startswith(root_real + os.sep):
        raise UiError(400, f"refused: path escapes the project directory: {path_str!r}")
    if must_exist and not os.path.exists(resolved):
        raise UiError(404, f"not found: {path_str!r}")
    if must_be == "file" and not os.path.isfile(resolved):
        raise UiError(400, f"not a file: {path_str!r}")
    if must_be == "dir" and not os.path.isdir(resolved):
        raise UiError(400, f"not a directory: {path_str!r}")
    return resolved


def _token_ok(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)


def _extract_token(headers, query) -> str:
    provided = headers.get("X-HarnessLab-Token")
    if provided:
        return provided
    return query.get("token", [""])[0]


def _run_verdict_line_from_summary(summary: dict) -> str:
    harness = summary["harness"]["name"]
    version = summary["harness"]["version"]
    model = summary["harness"]["model"]
    taskset = summary["taskset"]
    return (
        f"{harness} v{version} ({model}) over task set {taskset}: "
        f"passed {summary['passed']}/{summary['measured']} measured "
        f"({summary['unmeasured']} unmeasured), "
        f"failed {summary['failed']}/{summary['measured']} measured."
    )


class UiError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


class HarnessLabUI:
    """Server logic: token, ollama gate, path safety, API endpoints."""

    def __init__(self, token: str, allow_ollama: bool):
        self.token = token
        self.allow_ollama = allow_ollama

    # -- auth -----------------------------------------------------------
    def require_token(self, headers, query) -> None:
        if not _token_ok(_extract_token(headers, query), self.token):
            raise UiError(401, "missing or invalid token: open the printed URL to run the UI")

    # -- ollama gate ----------------------------------------------------
    def require_not_ollama(self, harness_path_resolved: str) -> None:
        if not self.allow_ollama:
            try:
                harness = load_harness(harness_path_resolved)
            except (OSError, ValueError, ValidationError):
                return
            if harness.model.provider == "ollama":
                raise UiError(
                    403,
                    "ollama harness: real-model runs need Joshua's go-ahead; "
                    "launch the UI with --allow-ollama.",
                )

    # -- listing --------------------------------------------------------
    def list_harnesses(self) -> list[dict]:
        out: list[dict] = []
        root = project_root()
        ex = os.path.join(root, EXAMPLES_DIR)
        if os.path.isdir(ex):
            for name in sorted(os.listdir(ex)):
                if not name.endswith(".json"):
                    continue
                p = os.path.join(ex, name)
                try:
                    h = load_harness(p)
                except (OSError, ValueError, ValidationError):
                    continue
                out.append({
                    "path": os.path.relpath(p, root),
                    "name": h.name,
                    "version": h.version,
                    "model": f"{h.model.provider}:{h.model.model_id}",
                    "provider": h.model.provider,
                    "tools_allowed": list(h.tools_allowed),
                    "sensors": [s.get("type") for s in h.sensors],
                    "approval_before_write": h.permissions.approval_before_write,
                    "max_steps": h.budgets.max_steps,
                    "max_seconds": h.budgets.max_seconds,
                })
        return out

    def list_tasksets(self) -> list[dict]:
        out: list[dict] = []
        root = project_root()
        tr = os.path.join(root, TASKS_DIR)
        if os.path.isdir(tr):
            for name in sorted(os.listdir(tr)):
                p = os.path.join(tr, name)
                if not os.path.isdir(p):
                    continue
                task_ids: list[str] = []
                try:
                    for tname in sorted(os.listdir(p)):
                        if tname.endswith(".json"):
                            task_ids.append(tname[:-5])
                except OSError:
                    continue
                out.append({
                    "path": os.path.relpath(p, root),
                    "name": name,
                    "task_count": len(task_ids),
                    "task_ids": task_ids,
                })
        return out

    # -- compare --------------------------------------------------------
    def run_compare(self, harness_a: str, harness_b: str, taskset: str) -> dict:
        ra = _resolve_safe(harness_a, must_be="file")
        rb = _resolve_safe(harness_b, must_be="file")
        ts = _resolve_safe(taskset, must_be="dir")
        self.require_not_ollama(ra)
        self.require_not_ollama(rb)
        report_dir = _engine_compare(ra, rb, ts)
        with open(os.path.join(report_dir, "comparison.json"), "r", encoding="utf-8") as fh:
            report = json.load(fh)
        report["report_dir"] = os.path.relpath(report_dir, project_root())
        return report

    # -- scorecard ------------------------------------------------------
    def run_scorecard(self, harness_path: str, taskset_dir: str | None = None) -> dict:
        resolved = _resolve_safe(harness_path, must_be="file")
        self.require_not_ollama(resolved)
        ts = _resolve_safe(taskset_dir, must_be="dir") if taskset_dir else None
        from .scorecard import scorecard as _engine_scorecard
        report = _engine_scorecard(resolved, ts)
        report["report_dir"] = os.path.relpath(report["report_dir"], project_root())
        return report

    # -- history --------------------------------------------------------
    def history(self) -> list[dict]:
        entries: list[dict] = []
        root = project_root()
        runs_root = os.path.join(root, _runner_mod.RESULTS_DIR)
        if not os.path.isdir(runs_root):
            return entries
        dirs: list[tuple[float, str, str]] = []
        for name in sorted(os.listdir(runs_root)):
            p = os.path.join(runs_root, name)
            if os.path.isdir(p):
                try:
                    dirs.append((os.path.getmtime(p), name, p))
                except OSError:
                    continue
        dirs.sort(reverse=True)
        for _mtime, name, p in dirs:
            entry: dict = {"run_id": name, "dir": os.path.relpath(p, root), "type": "?"}
            comp = os.path.join(p, "comparison.json")
            summ = os.path.join(p, "summary.json")
            verdict_line = None
            readable = True
            if os.path.isfile(comp):
                try:
                    with open(comp, "r", encoding="utf-8") as fh:
                        report = json.load(fh)
                    verdict_line = report.get("verdict_line")
                    entry["type"] = "compare"
                except (OSError, ValueError):
                    readable = False
            elif os.path.isfile(summ):
                try:
                    with open(summ, "r", encoding="utf-8") as fh:
                        summary = json.load(fh)
                    verdict_line = _run_verdict_line_from_summary(summary)
                    entry["type"] = "run"
                except (OSError, ValueError):
                    readable = False
            else:
                readable = False
            entry["readable"] = readable
            entry["verdict_line"] = verdict_line if readable else "unreadable"
            entries.append(entry)
        return entries

    # -- trace ----------------------------------------------------------
    def get_trace(self, run_dir: str, task_id: str) -> dict:
        rdir = _resolve_safe(run_dir, must_be="dir")
        traces_dir = os.path.join(rdir, "traces")
        if not os.path.isdir(traces_dir):
            raise UiError(404, f"no traces in {run_dir}")
        for name in sorted(os.listdir(traces_dir)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(traces_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    trace = json.load(fh)
            except (OSError, ValueError):
                continue
            if trace.get("task_id") == task_id:
                return trace
        raise UiError(404, f"no trace for task {task_id!r} in {run_dir}")

    # -- capture --------------------------------------------------------
    def run_capture(self, run_dir: str, task_id: str, out_dir: str,
                    capture_id: str | None = None) -> dict:
        rdir = _resolve_safe(run_dir, must_be="dir")
        out = _resolve_safe(out_dir, must_exist=False, must_be=None)
        os.makedirs(out, exist_ok=True)
        result = _engine_capture(rdir, task_id, out, capture_id)
        result["task_path"] = os.path.relpath(result["task_path"], project_root())
        return result


class _Handler(BaseHTTPRequestHandler):
    server_version = "HarnessLabUI/0.1"

    def _app(self) -> HarnessLabUI:
        return self.server.app  # type: ignore[attr-defined]

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    def _query(self) -> dict:
        return parse_qs(urlparse(self.path).query)

    def _authenticated(self) -> bool:
        try:
            self._app().require_token(self.headers, self._query())
            return True
        except UiError as exc:
            self._send_json(exc.status, {"error": exc.message})
            return False

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(exc, UiError):
            self._send_json(exc.status, {"error": exc.message})
        elif isinstance(exc, (CaptureError, ValidationError, ValueError, OSError)):
            self._send_json(400, {"error": str(exc)})
        else:
            self._send_json(500, {"error": "internal server error"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/" or path == "/index.html":
            if not self._authenticated():
                return
            self._send_html(PAGE_HTML)
            return
        if not self._authenticated():
            return
        if path == "/api/harnesses":
            try:
                self._send_json(200, {"harnesses": self._app().list_harnesses()})
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        if path == "/api/tasksets":
            try:
                self._send_json(200, {"tasksets": self._app().list_tasksets()})
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        if path == "/api/scorecard":
            q = self._query()
            harness = q.get("harness", [""])[0]
            taskset = q.get("taskset", [None])[0]
            try:
                report = self._app().run_scorecard(harness, taskset)
                self._send_json(200, report)
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        if path == "/api/history":
            try:
                self._send_json(200, {"runs": self._app().history()})
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        if path == "/api/trace":
            q = self._query()
            run_dir = q.get("run_dir", [""])[0]
            task_id = q.get("task_id", [""])[0]
            try:
                trace = self._app().get_trace(run_dir, task_id)
                self._send_json(200, trace)
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._authenticated():
            return
        try:
            body = json.loads(self._read_body() or b"{}")
        except (ValueError, json.JSONDecodeError):
            body = {}
        if path == "/api/compare":
            try:
                report = self._app().run_compare(
                    body.get("harness_a", ""), body.get("harness_b", ""),
                    body.get("taskset", ""))
                self._send_json(200, report)
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        if path == "/api/capture":
            try:
                result = self._app().run_capture(
                    body.get("run_dir", ""), body.get("task_id", ""),
                    body.get("out_dir", CAPTURED_DIR), body.get("id"))
                self._send_json(200, result)
            except Exception as exc:  # noqa: BLE001
                self._handle_error(exc)
            return
        self._send_json(404, {"error": "not found"})

    def log_message(self, fmt, *args):  # noqa: N802
        return  # silence default stderr logging


def make_server(host: str, port: int, token: str, allow_ollama: bool) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), _Handler)
    server.app = HarnessLabUI(token, allow_ollama)  # type: ignore[attr-defined]
    server.daemon_threads = True
    return server


# --------------------------------------------------------------------------- page (Part 1: minimal stub; full page added in Part 2)
PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HarnessLab &mdash; compare two harnesses</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         margin: 0; padding: 0; color: #1f2937; background: #f8fafc; }
  header { background: #0f172a; color: #fff; padding: 16px 24px; }
  header h1 { margin: 0; font-size: 18px; letter-spacing: 0.4px; }
  header p { margin: 4px 0 0; font-size: 13px; color: #94a3b8; }
  .container { max-width: 1100px; margin: 24px auto; padding: 0 20px; }
  .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 8px;
          padding: 20px; margin-bottom: 20px; box-shadow: 0 1px 2px rgba(0,0,0,0.03); }
  .card h2 { margin: 0 0 12px; font-size: 16px; color: #0f172a; border-bottom: 1px solid #e2e8f0;
             padding-bottom: 8px; }
  .card h3 { margin: 0 0 10px; font-size: 15px; color: #0f172a; }
  .controls { display: flex; gap: 12px; align-items: end; flex-wrap: wrap; }
  label { font-size: 13px; font-weight: 600; color: #334155; display: block; margin-bottom: 6px; }
  select { padding: 8px 10px; font-size: 14px; border: 1px solid #cbd5e1; border-radius: 6px;
           background: #fff; min-width: 220px; }
  input[type="text"], input[type="number"], textarea { padding: 8px 10px; font-size: 14px;
           border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; width: 100%; }
  textarea { resize: vertical; }
  button { padding: 10px 18px; font-size: 14px; font-weight: 600; border: none;
           border-radius: 6px; cursor: pointer; }
  button.run { background: #0f172a; color: #fff; }
  button.run:disabled { background: #94a3b8; cursor: not-allowed; }
  button.capture { background: #0f172a; color: #fff; font-size: 12px; padding: 4px 10px; }
  button.capture:disabled { background: #94a3b8; cursor: not-allowed; }
  .status { margin-left: 12px; font-size: 14px; color: #64748b; }
  .error { color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca;
           border-radius: 6px; padding: 10px 14px; margin-top: 10px; display: none; }
  .verdict { font-size: 22px; font-weight: 700; color: #0f172a; margin: 14px 0 8px;
             line-height: 1.35; }
  .stats { display: flex; gap: 24px; margin: 8px 0 16px; flex-wrap: wrap; }
  .stat { font-size: 14px; color: #334155; }
  .stat b { color: #0f172a; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px; }
  th, td { border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; }
  th { background: #f1f5f9; font-weight: 700; color: #334155; }
  tr.flip-fixed td.flip { color: #15803d; font-weight: 700; }
  tr.flip-broke td.flip { color: #b91c1c; font-weight: 700; }
  tr.flip-none td.flip { color: #64748b; }
  .badge { font-size: 11px; font-weight: 700; border-radius: 4px; padding: 2px 7px;
           text-transform: uppercase; }
  .badge-pass { background: #dcfce7; color: #166534; }
  .badge-fail { background: #fee2e2; color: #991b1b; }
  .badge-unmeasured { background: #fef3c7; color: #92400e; }
  .expand { color: #0f172a; text-decoration: none; font-size: 12px; cursor: pointer;
            font-weight: 600; border-bottom: 1px solid #0f172a; }
  .trace { display: none; margin-top: 8px; border: 1px solid #e2e8f0;
           border-radius: 6px; background: #f8fafc; padding: 12px; font-size: 12px;
           font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  .trace.open { display: block; }
  .trace h4 { margin: 0 0 8px; font-size: 13px; color: #0f172a; }
  .trace pre { margin: 0; white-space: pre-wrap; word-wrap: break-word; }
  .trace table { font-size: 11px; }
  .history { margin-top: 10px; }
  .history h3 { font-size: 13px; margin: 0 0 8px; color: #334155; }
  .history table { font-size: 12px; }
  .history tr { cursor: pointer; }
  .history tr:hover { background: #f1f5f9; }
  .unreadable { color: #92400e; font-style: italic; }
  .muted { color: #64748b; font-size: 12px; }
  .gapflags { margin-top: 10px; font-size: 13px; color: #334155; }
  .gapflags b { color: #0f172a; }
  code { background: #f1f5f9; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
</style>
</head>
<body>
<header>
  <h1>HarnessLab</h1>
  <p>Plain-English front door &mdash; pick harness A, harness B, a task set, press Run.</p>
</header>
<div class="container">
  <div class="card">
    <h2>Run a comparison</h2>
    <div class="controls">
      <div style="flex:1; min-width:200px;">
        <label>Harness A</label>
        <select id="harnessA"></select>
      </div>
      <div style="flex:1; min-width:200px;">
        <label>Harness B</label>
        <select id="harnessB"></select>
      </div>
      <div style="flex:1; min-width:200px;">
        <label>Task set</label>
        <select id="taskset"></select>
      </div>
      <button class="run" id="runBtn">Run comparison</button>
      <span id="status" class="status">Ready.</span>
    </div>
    <div id="errorBox" class="error"></div>
  </div>

  <div class="card" id="resultsCard" style="display:none;">
    <h2>Results</h2>
    <div class="verdict" id="verdictLine"></div>
    <div class="stats" id="stats"></div>
    <div class="gapflags" id="gapFlags"></div>
    <table id="taskTable">
      <thead>
        <tr>
          <th>Task</th><th>A verdict</th><th>B verdict</th><th>Flip</th>
          <th>A steps</th><th>B steps</th><th>A seconds</th><th>B seconds</th>
          <th>A tool calls</th><th>B tool calls</th><th>Capture</th>
        </tr>
      </thead>
      <tbody id="taskBody"></tbody>
    </table>
    <div id="traceArea"></div>
  </div>

  <div class="card history">
    <h3>Past runs (newest first)</h3>
    <div id="historyError" class="error" style="margin-bottom:8px;"></div>
    <table id="historyTable">
      <thead>
        <tr><th>Run</th><th>Type</th><th>Verdict line</th></tr>
      </thead>
      <tbody id="historyBody"></tbody>
    </table>
    <p class="muted" id="historyEmpty" style="display:none;">No past runs yet.</p>
  </div>
</div>
<script>
(function () {
  var token = (function () {
    var m = window.location.search.match(/[?&]token=([^&]*)/);
    return m ? decodeURIComponent(m[1]) : "";
  })();

  function api(path, method, body) {
    var url = path + (path.indexOf("?") === -1 ? "?" : "&") + "token=" + encodeURIComponent(token);
    var init = { method: method, headers: { "X-HarnessLab-Token": token } };
    if (body) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(url, init).then(function (resp) {
      return resp.json().then(function (json) {
        if (!resp.ok) { throw new Error(json && json.error ? json.error : "request failed (" + resp.status + ")"); }
        return json;
      });
    });
  }

  function $ (id) { return document.getElementById(id); }
  function escapeHtml(text) {
    if (text == null) return "";
    var div = document.createElement("div");
    div.textContent = String(text);
    return div.innerHTML;
  }

  var runBtn = $("runBtn");
  var status = $("status");
  var errorBox = $("errorBox");
  var resultsCard = $("resultsCard");
  var verdictLine = $("verdictLine");
  var statsEl = $("stats");
  var gapFlagsEl = $("gapFlags");
  var taskBody = $("taskBody");
  var traceArea = $("traceArea");
  var historyBody = $("historyBody");
  var historyError = $("historyError");
  var historyEmpty = $("historyEmpty");

  function setError(msg) {
    errorBox.textContent = msg || "";
    errorBox.style.display = msg ? "block" : "none";
  }
  function setStatus(msg) { status.textContent = msg || "Ready."; }

  function loadOptions() {
    setStatus("Loading harnesses and task sets...");
    Promise.all([
      api("/api/harnesses", "GET"),
      api("/api/tasksets", "GET"),
    ]).then(function (res) {
      var harnesses = res[0].harnesses || [];
      var tasksets = res[1].tasksets || [];
      var selA = $("harnessA");
      var selB = $("harnessB");
      var selT = $("taskset");
      selA.innerHTML = ""; selB.innerHTML = ""; selT.innerHTML = "";
      harnesses.forEach(function (h) {
        var label = h.name + " v" + h.version + " (" + h.model + ")";
        var optA = new Option(label, h.path);
        var optB = new Option(label, h.path);
        selA.add(optA); selB.add(optB);
      });
      tasksets.forEach(function (t) {
        var label = t.name + " (" + t.task_count + " task" + (t.task_count !== 1 ? "s" : "") + ")";
        selT.add(new Option(label, t.path));
      });
      if (harnesses.length >= 2) { selB.selectedIndex = 1; }
      setStatus("Ready. Pick harnesses and a task set, then press Run.");
    }).catch(function (err) {
      setError("Failed to load options: " + escapeHtml(err.message));
      setStatus("Error loading options.");
    });
  }

  function verdictBadge(verdict) {
    var v = String(verdict).toUpperCase();
    if (v === "PASS") return '<span class="badge badge-pass">pass</span>';
    if (v === "FAIL") return '<span class="badge badge-fail">fail</span>';
    return '<span class="badge badge-unmeasured">unmeasured</span>';
  }

  function renderCompare(report) {
    verdictLine.textContent = report.verdict_line || "";
    resultsCard.style.display = "block";
    taskBody.innerHTML = "";
    traceArea.innerHTML = "";

    var a = report.a || {};
    var b = report.b || {};
    statsEl.innerHTML = '' +
      '<div class="stat"><b>' + escapeHtml((report.harness_b || {}).name || "B") + ' v' + escapeHtml((report.harness_b || {}).version || "") + '</b>: passed ' + (b.passed || 0) + '/' + (b.measured || 0) + ' measured, ' + (b.unmeasured || 0) + ' unmeasured</div>' +
      '<div class="stat"><b>' + escapeHtml((report.harness_a || {}).name || "A") + ' v' + escapeHtml((report.harness_a || {}).version || "") + '</b>: passed ' + (a.passed || 0) + '/' + (a.measured || 0) + ' measured, ' + (a.unmeasured || 0) + ' unmeasured</div>' +
      '<div class="stat">fixed ' + (report.fixed || 0) + ', broke ' + (report.broke || 0) + '</div>' +
      '<div class="stat">steps A ' + (a.steps || 0) + ' / B ' + (b.steps || 0) + ' &middot; tool calls A ' + (a.tool_calls || 0) + ' / B ' + (b.tool_calls || 0) + '</div>';

    var tasks = report.tasks || [];
    tasks.forEach(function (row) {
      var flipClass = "flip-" + (row.flip || "none");
      var tr = document.createElement("tr");
      tr.className = flipClass;
      var captureHtml = "";
      var av = String(row.a_verdict || "").toUpperCase();
      var bv = String(row.b_verdict || "").toUpperCase();
      if (av === "FAIL" || av === "UNMEASURED" || bv === "FAIL" || bv === "UNMEASURED") {
        captureHtml = '<button class="capture" data-task="' + escapeHtml(row.task_id) + '" data-harness="a" data-verdict="' + escapeHtml(row.a_verdict || "") + '">capture A</button>' +
                      ' <button class="capture" data-task="' + escapeHtml(row.task_id) + '" data-harness="b" data-verdict="' + escapeHtml(row.b_verdict || "") + '">capture B</button>' +
                      ' <span class="capture-msg" style="margin-left:8px;font-size:12px;"></span>';
      }
      tr.innerHTML = '' +
        '<td>' + escapeHtml(row.task_id) + '</td>' +
        '<td>' + verdictBadge(row.a_verdict) + '</td>' +
        '<td>' + verdictBadge(row.b_verdict) + '</td>' +
        '<td class="flip">' + escapeHtml(row.flip || "none") + '</td>' +
        '<td>' + (row.a_steps != null ? row.a_steps : "\u2014") + '</td>' +
        '<td>' + (row.b_steps != null ? row.b_steps : "\u2014") + '</td>' +
        '<td>' + (row.a_seconds != null ? row.a_seconds.toFixed(2) : "\u2014") + '</td>' +
        '<td>' + (row.b_seconds != null ? row.b_seconds.toFixed(2) : "\u2014") + '</td>' +
        '<td>' + (row.a_tool_calls != null ? row.a_tool_calls : "\u2014") + '</td>' +
        '<td>' + (row.b_tool_calls != null ? row.b_tool_calls : "\u2014") + '</td>' +
        '<td>' + captureHtml + '</td>';
      var firstTd = tr.children[0];
      var expand = document.createElement("a");
      expand.href = "#";
      expand.className = "expand";
      expand.textContent = "  show trace \u25bc";
      expand.onclick = function (e) {
        e.preventDefault();
        showTrace(row.task_id);
      };
      firstTd.appendChild(document.createTextNode(" "));
      firstTd.appendChild(expand);
      taskBody.appendChild(tr);
    });

    gapFlagsEl.innerHTML = "";
    if (report.harness_a && report.harness_b) {
      Promise.all([
        api("/api/scorecard?harness=" + encodeURIComponent(report.harness_a.path || "") + "&taskset=" + encodeURIComponent(report.taskset || ""), "GET"),
        api("/api/scorecard?harness=" + encodeURIComponent(report.harness_b.path || "") + "&taskset=" + encodeURIComponent(report.taskset || ""), "GET"),
      ]).then(function (scores) {
        var ga = scores[0].gaps || [];
        var gb = scores[1].gaps || [];
        gapFlagsEl.innerHTML = '' +
          '<b>' + escapeHtml((report.harness_a.name || "A")) + ' gap flags: ' + ga.length + '</b> ' + (ga.length ? ga.map(function (g) { return "&middot; " + escapeHtml(g); }).join(" ") : "none") +
          ' &nbsp;&middot;&nbsp; ' +
          '<b>' + escapeHtml((report.harness_b.name || "B")) + ' gap flags: ' + gb.length + '</b> ' + (gb.length ? gb.map(function (g) { return "&middot; " + escapeHtml(g); }).join(" ") : "none");
      }).catch(function (err) {
        gapFlagsEl.textContent = "Scorecard unavailable: " + escapeHtml(err.message);
      });
    }

    setStatus("Comparison complete.");
  }

  function showTrace(taskId) {
    traceArea.innerHTML = "";
    api("/api/history", "GET").then(function (res) {
      var runs = res.runs || [];
      var latest = runs.find(function (r) { return r.type === "compare" && r.readable; });
      if (!latest) {
        traceArea.innerHTML = '<div class="error">No compare run dir available for trace.</div>';
        traceArea.className = "trace open";
        return;
      }
      var base = latest.dir;
      fetchTrace(taskId, base + "/a").then(function () {}, function () {
        fetchTrace(taskId, base + "/b").then(function () {}, function () {
          traceArea.innerHTML = '<div class="error">Trace not found for task ' + escapeHtml(taskId) + '.</div>';
          traceArea.className = "trace open";
        });
      });
    }).catch(function (err) {
      traceArea.innerHTML = '<div class="error">Could not load run history: ' + escapeHtml(err.message) + '</div>';
      traceArea.className = "trace open";
    });
  }

  function fetchTrace(taskId, runDir) {
    return api("/api/trace?run_dir=" + encodeURIComponent(runDir) + "&task_id=" + encodeURIComponent(taskId), "GET").then(function (trace) {
      traceArea.className = "trace open";
      var html = '<h4>Trace: ' + escapeHtml(trace.task_id) + ' &middot; verdict <b>' + escapeHtml(trace.verdict) + '</b>' +
        (trace.stop_reason ? ' &middot; stop_reason: ' + escapeHtml(trace.stop_reason) : '') + '</h4>';
      html += '<div>steps: ' + trace.steps + ' &middot; seconds: ' + (trace.seconds != null ? trace.seconds.toFixed(3) : "\u2014") + '</div>';
      if (trace.tool_calls && trace.tool_calls.length) {
        html += '<table><thead><tr><th>Step</th><th>Tool</th><th>Args</th><th>OK</th><th>Error</th></tr></thead><tbody>';
        trace.tool_calls.forEach(function (c) {
          html += '<tr><td>' + (c.step != null ? c.step : "") + '</td><td>' + escapeHtml(c.tool) + '</td>' +
            '<td>' + escapeHtml(JSON.stringify(c.args || {})) + '</td>' +
            '<td>' + (c.ok ? "yes" : "no") + '</td><td>' + escapeHtml(c.error || "") + '</td></tr>';
        });
        html += '</tbody></table>';
      }
      if (trace.permission_events && trace.permission_events.length) {
        html += '<div><b>Permission events:</b> ' + trace.permission_events.map(function (e) { return escapeHtml(e.kind + (e.detail ? " (" + e.detail + ")": "")) + " allowed=" + e.allowed; }).join("; ") + '</div>';
      }
      if (trace.approval_events && trace.approval_events.length) {
        html += '<div><b>Approval events:</b> ' + trace.approval_events.map(function (e) { return escapeHtml(e.tool + " " + e.path + " granted=" + e.granted); }).join("; ") + '</div>';
      }
      if (trace.checks && trace.checks.length) {
        html += '<div><b>Checks:</b> ' + trace.checks.map(function (c) { return escapeHtml(c.type + ": " + (c.pass ? "PASS" : "FAIL") + (c.reason ? " (" + c.reason + ")" : "")); }).join("; ") + '</div>';
      }
      traceArea.innerHTML = html;
    });
  }

  function runCompare() {
    setError("");
    traceArea.innerHTML = "";
    resultsCard.style.display = "none";
    var a = $("harnessA").value;
    var b = $("harnessB").value;
    var t = $("taskset").value;
    if (!a || !b || !t) { setError("Choose harness A, harness B, and a task set."); return; }
    runBtn.disabled = true;
    setStatus("Running comparison...");
    api("/api/compare", "POST", { harness_a: a, harness_b: b, taskset: t }).then(function (report) {
      report.harness_a = { name: (report.harness_a || {}).name, version: (report.harness_a || {}).version, path: a };
      report.harness_b = { name: (report.harness_b || {}).name, version: (report.harness_b || {}).version, path: b };
      renderCompare(report);
      loadHistory();
    }).catch(function (err) {
      setError("Comparison failed: " + escapeHtml(err.message));
      setStatus("Comparison failed.");
    }).finally(function () {
      runBtn.disabled = false;
    });
  }

  function loadHistory() {
    historyBody.innerHTML = "";
    historyEmpty.style.display = "none";
    historyError.style.display = "none";
    api("/api/history", "GET").then(function (res) {
      var runs = res.runs || [];
      if (!runs.length) { historyEmpty.style.display = "block"; return; }
      runs.forEach(function (r) {
        var tr = document.createElement("tr");
        var verdictHtml = r.readable ? escapeHtml(r.verdict_line || "") : '<span class="unreadable">unreadable</span>';
        tr.innerHTML = '<td>' + escapeHtml(r.run_id) + '</td><td>' + escapeHtml(r.type || "") + '</td><td>' + verdictHtml + '</td>';
        if (r.type === "compare" && r.readable) {
          tr.onclick = function () {
            runBtn.disabled = true;
            setStatus("Reloading " + escapeHtml(r.run_id) + "...");
            api("/api/compare", "POST", {
              harness_a: r.harness_a_path || "", harness_b: r.harness_b_path || "", taskset: r.taskset_path || ""
            }).then(function (report) {
              report.harness_a = { name: (report.harness_a || {}).name, version: (report.harness_a || {}).version, path: r.harness_a_path || "" };
              report.harness_b = { name: (report.harness_b || {}).name, version: (report.harness_b || {}).version, path: r.harness_b_path || "" };
              renderCompare(report);
            }).catch(function (err) {
              setError("Reload failed: " + escapeHtml(err.message));
            }).finally(function () { runBtn.disabled = false; });
          };
        }
        historyBody.appendChild(tr);
      });
    }).catch(function (err) {
      historyError.textContent = "Failed to load history: " + escapeHtml(err.message);
      historyError.style.display = "block";
    });
  }

  function captureTask(btn) {
    var taskId = btn.getAttribute("data-task");
    var harness = btn.getAttribute("data-harness");
    var verdict = btn.getAttribute("data-verdict");
    if (verdict !== "FAIL" && verdict !== "UNMEASURED") return;
    var td = btn.parentElement;
    var msg = td.querySelector(".capture-msg");
    msg.textContent = "capturing...";
    msg.style.color = "#64748b";
    btn.disabled = true;
    api("/api/history", "GET").then(function (res) {
      var runs = res.runs || [];
      var latest = runs.find(function (r) { return r.type === "compare" && r.readable; });
      if (!latest) {
        msg.textContent = "no compare run available";
        msg.style.color = "#b91c1c";
        btn.disabled = false;
        return;
      }
      var runDir = latest.dir + "/" + harness;
      api("/api/capture", "POST", {
        run_dir: runDir, task_id: taskId, out_dir: "tasks/captured"
      }).then(function (result) {
        msg.textContent = "captured -> " + escapeHtml(result.task_path);
        msg.style.color = "#166534";
        setStatus("Captured " + escapeHtml(taskId) + " as " + escapeHtml(result.task_path));
        loadHistory();
      }).catch(function (err) {
        msg.textContent = "refused: " + escapeHtml(err.message);
        msg.style.color = "#b91c1c";
        setStatus("Capture refused: " + escapeHtml(err.message));
      }).finally(function () { btn.disabled = false; });
    }).catch(function (err) {
      msg.textContent = "setup failed: " + escapeHtml(err.message);
      msg.style.color = "#b91c1c";
      setError("Capture setup failed: " + escapeHtml(err.message));
      btn.disabled = false;
    });
  }

  // wire capture buttons via delegation
  taskBody.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest("button.capture") : null;
    if (!btn) return;
    e.preventDefault();
    captureTask(btn);
  });

  runBtn.addEventListener("click", runCompare);
  loadOptions();
  loadHistory();
})();
</script>
</body>
</html>"""
