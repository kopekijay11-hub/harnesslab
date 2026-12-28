"""UI page: served with token, contains controls and verdict container,
references no external URL. Hermetic."""

import pytest

from tests.test_ui_server import _start_server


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


def test_page_401_without_token(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, headers, html = _fetch(port, None, "/")
    assert status == 401
