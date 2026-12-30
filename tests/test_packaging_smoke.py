"""Hermetic packaging & CLI smoke tests for WO-009.

Covers:
- `harnesslab --help`, `-h`, `--version`, `-V`, and no-args exit codes
- subcommand `--help` for `ui`, `report`, `import-tasks`, `study`
- `pyproject.toml` metadata & version alignment with `harnesslab.__version__`
- scripted smoke for `report`, `import-tasks`, and `ui` server (no network/Ollama)

CORPUS-DEPENDENCY: HERMETIC
"""

from __future__ import annotations

import io
import json
import os
import threading
import tomllib
import urllib.request
from contextlib import redirect_stderr, redirect_stdout

import harnesslab
import harnesslab.cli as cli
from harnesslab.ui_server import make_server


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as exc:
            code = int(exc.code) if exc.code is not None else 0
    return code, out.getvalue(), err.getvalue()


def test_pyproject_metadata_and_version_match():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyproject_path = os.path.join(root, "pyproject.toml")
    with open(pyproject_path, "rb") as fh:
        data = tomllib.load(fh)
    proj = data["project"]
    assert proj["name"] == "harnesslab"
    assert proj["version"] == harnesslab.__version__
    assert proj["scripts"]["harnesslab"] == "harnesslab.cli:main"
    assert proj["dependencies"] == []
    assert "license" not in proj  # operator must choose license explicitly


def test_cli_help_and_version_flags():
    for flag in ("--help", "-h"):
        code, out, err = _run_cli([flag])
        assert code == 0
        assert err == ""
        for subcmd in ("run", "compare", "scorecard", "capture", "import-tasks", "study", "report", "ui"):
            assert subcmd in out

    for flag in ("--version", "-V"):
        code, out, err = _run_cli([flag])
        assert code == 0
        assert err == ""
        assert harnesslab.__version__ in out

    code, out, err = _run_cli([])
    assert code == 2
    assert "usage: harnesslab" in err


def test_subcommand_help_smoke():
    for subcmd in ("ui", "report", "import-tasks", "study"):
        code, out, _ = _run_cli([subcmd, "--help"])
        assert code == 0
        assert f"harnesslab {subcmd}" in out


def test_import_tasks_cli_smoke(tmp_path):
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text("id,prompt,expected_output\nt_smoke,Say hello,hello\n", encoding="utf-8")
    out_dir = tmp_path / "imported"

    code, out, err = _run_cli(["import-tasks", str(csv_path), "--out", str(out_dir), "--dry-run"])
    assert code == 0, err
    assert "dry-run: 1 task(s) validated" in out
    assert not out_dir.exists()

    code, out, err = _run_cli(["import-tasks", str(csv_path), "--out", str(out_dir)])
    assert code == 0, err
    assert "imported 1 task(s)" in out
    assert (out_dir / "t_smoke.json").exists()


def test_report_cli_smoke(tmp_path):
    run_dir = tmp_path / "cmp-run"
    run_dir.mkdir()
    comparison = {
        "schema_version": 1,
        "verdict_line": "b v1 passed 1/1 measured (0 unmeasured); a v1 passed 0/1 measured (0 unmeasured). b v1 fixed 1 task(s), broke 0 task(s).",
        "taskset": "smoke",
        "trials": 1,
        "temperature": 0.0,
        "seed_base": 1,
        "harness_a": {"name": "a", "version": "1", "model": "scripted:m", "passed": 0, "measured": 1, "unmeasured": 0, "not_attempted": 0},
        "harness_b": {"name": "b", "version": "1", "model": "scripted:m", "passed": 1, "measured": 1, "unmeasured": 0, "not_attempted": 0},
        "tasks": [
            {
                "id": "t1",
                "a": {"verdict": "FAIL", "passed": 0, "measured": 1, "unmeasured": 0, "not_attempted": 0},
                "b": {"verdict": "PASS", "passed": 1, "measured": 1, "unmeasured": 0, "not_attempted": 0},
                "flips": 0,
            }
        ],
    }
    (run_dir / "comparison.json").write_text(json.dumps(comparison), encoding="utf-8")

    code, out, err = _run_cli(["report", str(run_dir)])
    assert code == 0, err
    assert "report markdown:" in out
    assert "report html:" in out
    assert (run_dir / "report.md").exists()
    assert (run_dir / "report.html").exists()


def test_ui_server_smoke(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    httpd = make_server("127.0.0.1", 0, "smoke-token", allow_ollama=False)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/?token=smoke-token", timeout=5) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "HarnessLab" in body

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/history",
            headers={"X-HarnessLab-Token": "smoke-token"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert "runs" in payload
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
