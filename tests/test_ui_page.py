"""UI page: served with token, contains controls and verdict container,
references no external URL. Hermetic."""

import pytest

from tests.test_ui_server import _request, _start_server


def _fetch(page_port, token, path="/"):
    import urllib.request
    import urllib.error
    url = "http://127.0.0.1:%d%s" % (page_port, path)
    headers = {"X-HarnessLab-Token": token} if token is not None else {}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


def test_page_served_with_token_contains_controls(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, headers, html = _fetch(port, token, "/")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/html")
    for id_ in ("harnessA", "harnessB", "taskset", "runBtn", "verdictLine",
                "stats", "taskTable", "historyTable", "traceArea"):
        assert id_ in html, id_
    # plain English labels present
    assert "Harness A" in html and "Harness B" in html and "Task set" in html
    assert "Run comparison" in html
    # no external URLs / CDN anywhere in the page
    assert "http://" not in html
    assert "https://" not in html
    assert "cdn" not in html.lower()


def test_page_401_for_api_without_token(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    # The shell is served without a token; API endpoints are not.
    status, headers, html = _fetch(port, None, "/")
    assert status == 200
    assert "No UI token found" in html or "location.hash" in html
    status, body = _request(port, None, "GET", "/api/harnesses")
    assert status == 401


def test_page_uses_fragment_token_and_tokenless_reports(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, headers, html = _fetch(port, token, "/")
    assert status == 200
    # Token is read from the URL fragment and stripped from the address bar.
    assert "location.hash" in html
    assert "history.replaceState" in html
    assert "#token=" in html or "token=([^&]*)" in html
    # No token in query strings or report links. (The fragment regex itself
    # contains the literal "#?token="; the old query-based reader and any
    # "&token=" report link must be gone.)
    assert "location.search.match" not in html
    assert "&token=" not in html
    assert "/api/report?run_dir=" in html
    assert "encodeURIComponent(token)" not in html
    assert "reportUrl" not in html
    assert "fetchReportHtml" in html
    assert "openReport" in html
    # Compare-trace arm selector and wiring.
    assert 'id="traceArm"' in html
    assert 'value="auto"' in html
    assert 'arm === "b"' in html
    assert "data-report" in html
