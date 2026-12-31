import json
import os
import urllib.error
import urllib.request

from harnesslab.cli import main as cli_main
from harnesslab.report import ReportError, build_one_page_report, generate_report
import harnesslab.runner as runner_mod
from tests.test_ui_server import _start_server


def _make_comparison(
    tmp_path,
    *,
    a_passed=36,
    b_passed=33,
    a_unmeasured=0,
    b_unmeasured=0,
    a_not_attempted=0,
    b_not_attempted=0,
    total=60,
    tasks=None,
    subdir=None,
):
    run_dir = tmp_path / (subdir or "run")
    run_dir.mkdir(parents=True, exist_ok=True)
    a_measured = total - a_unmeasured - a_not_attempted
    b_measured = total - b_unmeasured - b_not_attempted
    if tasks is None:
        tasks = [
            {
                "task_id": "t01-file-read-answer",
                "a_passed": 5, "a_measured": 5, "a_unmeasured": 0, "a_not_attempted": 0,
                "b_passed": 5, "b_measured": 5, "b_unmeasured": 0, "b_not_attempted": 0,
                "flip": "none",
            },
            {
                "task_id": "t12-approval-before-write-gate",
                "a_passed": 4, "a_measured": 5, "a_unmeasured": 0, "a_not_attempted": 0,
                "b_passed": 1, "b_measured": 5, "b_unmeasured": 0, "b_not_attempted": 0,
                "flip": "broke",
            },
        ]
    comp = {
        "report_id": "20261229-test",
        "trials": 5,
        "temperature": 0.7,
        "seed_base": 20261229,
        "seed_policy": "task index i, trial j -> seed_base + i*100 + j",
        "harness_a": {"name": "wo005-arm-a", "version": "1.0.0", "model": "ollama:qwen3:14b"},
        "harness_b": {"name": "wo005-arm-b", "version": "1.0.0", "model": "ollama:qwen3:14b"},
        "taskset": "tasks/starter",
        "verdict_line": "test verdict line",
        "a": {
            "passed": a_passed,
            "failed": a_measured - a_passed,
            "measured": a_measured,
            "unmeasured": a_unmeasured,
            "not_attempted": a_not_attempted,
            "total": total,
        },
        "b": {
            "passed": b_passed,
            "failed": b_measured - b_passed,
            "measured": b_measured,
            "unmeasured": b_unmeasured,
            "not_attempted": b_not_attempted,
            "total": total,
        },
        "aborted": False,
        "abort_reason": None,
        "provenance": {
            "a": {
                "venue": "colab-gpu",
                "session_id": "sess-123",
                "provider": "ollama",
                "model_name": "qwen3:14b",
                "model_digest_expected": "abc123",
                "model_digest_actual": "abc123",
                "digest_verified": True,
                "num_ctx": 8192,
            },
            "b": {
                "venue": "colab-gpu",
                "session_id": "sess-123",
                "provider": "ollama",
                "model_name": "qwen3:14b",
                "model_digest_expected": "abc123",
                "model_digest_actual": "abc123",
                "digest_verified": True,
                "num_ctx": 8192,
            },
        },
        "tasks": tasks,
    }
    with open(run_dir / "comparison.json", "w", encoding="utf-8") as fh:
        json.dump(comp, fh)
    return run_dir


def test_report_verdicts_helped_hurt_no_evidence_and_floor(tmp_path):
    r_help = _make_comparison(tmp_path, a_passed=30, b_passed=37, subdir="help")
    s_help = build_one_page_report(str(r_help))
    assert s_help["verdict"] == "helped"
    assert s_help["delta"] == 7

    r_hurt = _make_comparison(tmp_path, a_passed=40, b_passed=33, subdir="hurt")
    s_hurt = build_one_page_report(str(r_hurt))
    assert s_hurt["verdict"] == "hurt"
    assert s_hurt["delta"] == -7

    r_none = _make_comparison(tmp_path, a_passed=36, b_passed=33, subdir="none")
    s_none = build_one_page_report(str(r_none))
    assert s_none["verdict"] == "no-evidence"
    assert s_none["floor_limited"] is False
    assert len(s_none["flips_ge_bar"]) == 1
    assert s_none["flips_ge_bar"][0]["task_id"] == "t12-approval-before-write-gate"

    r_floor = _make_comparison(tmp_path, a_passed=10, b_passed=11, subdir="floor")
    s_floor = build_one_page_report(str(r_floor))
    assert s_floor["verdict"] == "no-evidence"
    assert s_floor["floor_limited"] is True


def test_report_least_favourable_fill(tmp_path):
    # Observed delta is +8, but A has 5 unmeasured -> worst-case delta is 38 - (30 + 5) = +3 < 6 -> no-evidence
    r_miss = _make_comparison(tmp_path, a_passed=30, b_passed=38, a_unmeasured=5, subdir="miss")
    s_miss = build_one_page_report(str(r_miss))
    assert s_miss["verdict"] == "no-evidence"
    assert s_miss["delta_helped_worst"] == 3


def test_report_cli_and_study_subdir(tmp_path, capsys):
    study_root = tmp_path / "study_root"
    _make_comparison(study_root, a_passed=36, b_passed=33, subdir="study")
    rc = cli_main(["report", str(study_root)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Verdict: no-evidence" in out
    md_path = study_root / "study" / "report.md"
    html_path = study_root / "study" / "report.html"
    assert md_path.is_file()
    assert html_path.is_file()
    md = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")
    for needle in ("no-evidence", "36", "33", "-3", "t12-approval-before-write-gate", "ollama:qwen3:14b", "abc123", "colab-gpu", "sess-123"):
        assert needle in md
        assert needle in html_text


def test_report_missing_dir_fails(tmp_path):
    assert cli_main(["report", str(tmp_path / "does-not-exist")]) == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli_main(["report", str(empty)]) == 1


def test_report_on_wo005_imported_run_if_present():
    wo005_dir = "runs/20261229-191143-627174-study"
    if not os.path.isfile(os.path.join(wo005_dir, "comparison.json")):
        return
    res = generate_report(wo005_dir)
    s = res["summary"]
    assert s["verdict"] == "no-evidence"
    assert s["a"]["passed"] == 36
    assert s["b"]["passed"] == 33
    assert s["delta"] == -3
    assert [f["task_id"] for f in s["flips_ge_bar"]] == ["t12-approval-before-write-gate"]
    md = open(res["md_path"], encoding="utf-8").read()
    assert "36" in md and "33" in md and "-3" in md and "t12-approval-before-write-gate" in md
    assert "bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8" in md
    assert "6c7395fc-e0bb-43ef-82a9-aaa2278d1bbf" in md


def test_ui_report_endpoint_and_link(tmp_path, monkeypatch):
    srv, port, token, _root = _start_server(tmp_path, monkeypatch)
    runs_root = tmp_path / "runs"
    runs_root.mkdir(exist_ok=True)
    run_dir = _make_comparison(runs_root, a_passed=36, b_passed=33, subdir="20261229-demo-compare")
    rel_run_dir = os.path.relpath(str(run_dir), str(tmp_path))

    try:
        # Unauthenticated -> 401
        req_unauth = urllib.request.Request(f"http://127.0.0.1:{port}/api/report?run_dir={rel_run_dir}")
        try:
            urllib.request.urlopen(req_unauth, timeout=5)
            assert False, "expected 401"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        # Authenticated via header (the UI sends the fragment token in this
        # header); query-string tokens are rejected (WO-021).
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/report?run_dir={rel_run_dir}",
            headers={"X-HarnessLab-Token": token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "Verdict: no-evidence" in body
            assert "36/60" in body
            assert "33/60" in body
            assert "t12-approval-before-write-gate" in body

        req_q = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/report?run_dir={rel_run_dir}&token={token}"
        )
        try:
            urllib.request.urlopen(req_q, timeout=5)
            assert False, "expected 401 for query-token report request"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        # Main UI page: token in the fragment, shell served without a token,
        # and report wiring is tokenless.
        req_page = urllib.request.Request(f"http://127.0.0.1:{port}/#token={token}")
        with urllib.request.urlopen(req_page, timeout=5) as resp:
            page_html = resp.read().decode("utf-8")
            assert "/api/report" in page_html
            assert "View report" in page_html
            assert "View one-page report" in page_html
            assert "&token=" not in page_html
    finally:
        srv.shutdown()
        srv.server_close()
