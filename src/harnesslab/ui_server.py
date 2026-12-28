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
<html lang="en"><head><meta charset="utf-8"><title>HarnessLab UI</title></head>
<body><h1>HarnessLab UI</h1><p>The UI page is served in Part 2 of WO-003.</p>
<p>API endpoints: <code>/api/harnesses</code>, <code>/api/tasksets</code>,
<code>/api/compare</code>, <code>/api/scorecard</code>, <code>/api/history</code>,
<code>/api/trace</code>, <code>/api/capture</code>. Every request carries the
launch token (header <code>X-HarnessLab-Token</code> or query <code>?token=</code>).</p></body></html>"""
