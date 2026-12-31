"""WO-021: CLI edge branches (usage/arity, option parsing, engine errors, UI URL).

Hermetic: monkeypatched engine functions; no network/model/corpus.
"""

import json
import os

import pytest

import harnesslab.calibrate as calibrate_mod
import harnesslab.capture as capture_mod
import harnesslab.cli as cli_mod
import harnesslab.compare as compare_mod
import harnesslab.importer as importer_mod
import harnesslab.report as report_mod
import harnesslab.runner as runner_mod
import harnesslab.scorecard as scorecard_mod
import harnesslab.study as study_mod
import harnesslab.ui_server as ui_mod
from harnesslab.calibrate import CalibrationError
from harnesslab.capture import CaptureError
from harnesslab.config import ValidationError
from harnesslab.importer import TaskImportError
from harnesslab.report import ReportError
from harnesslab.study import StudyError


def _write_summary(run_dir, *, harness="H", version="1", model="m",
                  taskset="ts", passed=2, measured=3, unmeasured=1, failed=1):
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "harness": {"name": harness, "version": version, "model": model},
            "taskset": taskset, "passed": passed, "measured": measured,
            "unmeasured": unmeasured, "failed": failed,
        }, fh)
    return run_dir


def _write_report(report_dir, verdict_line="VERDICT: x"):
    os.makedirs(report_dir, exist_ok=True)
    with open(os.path.join(report_dir, "comparison.json"), "w", encoding="utf-8") as fh:
        json.dump({"verdict_line": verdict_line}, fh)
    return report_dir


def test_help_version_unknown_and_no_args(capsys):
    assert cli_mod.main(["--help"]) == 0
    assert "usage: harnesslab run" in capsys.readouterr().out
    assert cli_mod.main(["--version"]) == 0
    assert "harnesslab" in capsys.readouterr().out
    assert cli_mod.main([]) == 2
    assert "usage:" in capsys.readouterr().err
    assert cli_mod.main(["bogus"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_run_success_and_arity(monkeypatch, capsys, tmp_path):
    run_dir = _write_summary(tmp_path / "run")
    monkeypatch.setattr(cli_mod, "run", lambda a, b: run_dir)
    assert cli_mod.main(["run", "a.json", "tasks"]) == 0
    out = capsys.readouterr().out
    assert "passed 2/3 measured" in out and f"run complete: {run_dir}" in out
    assert cli_mod.main(["run", "a.json"]) == 2
    assert "usage: harnesslab run" in capsys.readouterr().err


def test_compare_options_and_errors(monkeypatch, capsys, tmp_path):
    report_dir = _write_report(tmp_path / "cmp")
    seen = {}

    def fake_compare(a, b, ts, **kwargs):
        seen.update(kwargs)
        return report_dir

    monkeypatch.setattr(cli_mod, "compare", fake_compare)
    argv = ["compare", "a.json", "b.json", "tasks", "--trials", "4",
            "--temperature", "0.5", "--seed-base", "7", "--timeout", "9.5",
            "--fail-fast", "2", "--resume", "old", "--venue", "cloud",
            "--session-id", "s1", "--num-ctx", "4096", "--run-label", "lab"]
    assert cli_mod.main(argv) == 0
    assert "VERDICT: x" in capsys.readouterr().out
    assert seen == {
        "trials": 4, "temperature": 0.5, "seed_base": 7, "timeout": 9.5,
        "fail_fast_consecutive_unmeasured": 2, "resume_dir": "old",
        "venue": "cloud", "session_id": "s1", "num_ctx": 4096,
        "run_label": "lab",
    }

    # Defaults and an unknown argument / invalid trials.
    seen.clear()
    assert cli_mod.main(["compare", "a", "b", "t"]) == 0
    assert seen["trials"] == 1 and seen["temperature"] is None
    assert cli_mod.main(["compare", "a", "b", "t", "--nope"]) == 2
    assert "unknown argument" in capsys.readouterr().err
    assert cli_mod.main(["compare", "a", "b", "t", "--trials", "0"]) == 2
    assert "--trials must be >= 1" in capsys.readouterr().err
    assert cli_mod.main(["compare", "a", "b", "t", "--trials", "999999"]) == 2
    assert "--trials must be <=" in capsys.readouterr().err
    assert cli_mod.main(["compare", "a", "b"]) == 2
    assert "usage: harnesslab compare" in capsys.readouterr().err


def test_scorecard_capture_capture_import_edges(monkeypatch, capsys, tmp_path):
    # scorecard success/error/usage
    monkeypatch.setattr(scorecard_mod, "scorecard",
                        lambda h, ts: {"plain_english": "plain", "report_dir": "reports/x"})
    assert cli_mod.main(["scorecard", "a.json"]) == 0
    assert "plain" in capsys.readouterr().out
    monkeypatch.setattr(scorecard_mod, "scorecard",
                        lambda h, ts: (_ for _ in ()).throw(ValidationError("bad scorecard")))
    assert cli_mod.main(["scorecard", "a.json"]) == 1
    assert "error: bad scorecard" in capsys.readouterr().err
    assert cli_mod.main(["scorecard"]) == 2
    assert "usage: harnesslab scorecard" in capsys.readouterr().err
    assert cli_mod.main(["scorecard", "a.json", "--taskset"]) == 2
    assert "usage: harnesslab scorecard" in capsys.readouterr().err

    # capture success/error/usage
    monkeypatch.setattr(capture_mod, "capture",
                        lambda run, task, out, cid: {"plain_english": "captured",
                                                    "task_path": "tasks/x/t.json"})
    assert cli_mod.main(["capture", "run", "t1", "--out", "tasks"]) == 0
    assert "captured" in capsys.readouterr().out
    monkeypatch.setattr(capture_mod, "capture",
                        lambda run, task, out, cid: (_ for _ in ()).throw(CaptureError("cap boom")))
    assert cli_mod.main(["capture", "run", "t1", "--out", "tasks"]) == 1
    assert "cap boom" in capsys.readouterr().err
    assert cli_mod.main(["capture", "run", "t1"]) == 2
    assert "usage: harnesslab capture" in capsys.readouterr().err
    assert cli_mod.main(["capture", "run", "t1", "--out"]) == 2

    # import-tasks / import-nemesis success/dry-run/error/usage
    monkeypatch.setattr(cli_mod, "import_tasks_file",
                        lambda path, out, fmt=None, dry_run=False:
                        {"preview": "Preview (1 task):", "count": 1,
                         "out_dir": out})
    assert cli_mod.main(["import-tasks", "f.csv", "--out", "tasks"]) == 0
    assert "imported 1 task(s)" in capsys.readouterr().out
    assert cli_mod.main(["import-tasks", "f.csv", "--out", "tasks", "--dry-run"]) == 0
    assert "dry-run: 1 task(s)" in capsys.readouterr().out
    monkeypatch.setattr(cli_mod, "import_tasks_file",
                        lambda *a, **k: (_ for _ in ()).throw(TaskImportError("import boom")))
    assert cli_mod.main(["import-tasks", "f.csv", "--out", "tasks"]) == 1
    assert "import boom" in capsys.readouterr().err

    monkeypatch.setattr(cli_mod, "import_nemesis_file",
                        lambda path, out, dry_run=False:
                        {"preview": "Nemesis preview", "count": 2, "out_dir": out})
    assert cli_mod.main(["import-nemesis", "b.json", "--out", "tasks"]) == 0
    assert "imported 2 Nemesis case(s)" in capsys.readouterr().out
    assert cli_mod.main(["import-nemesis", "b.json", "--out", "tasks", "--dry-run"]) == 0
    assert "dry-run: 2 Nemesis case(s)" in capsys.readouterr().out
    monkeypatch.setattr(cli_mod, "import_nemesis_file",
                        lambda *a, **k: (_ for _ in ()).throw(TaskImportError("nemesis boom")))
    assert cli_mod.main(["import-nemesis", "b.json", "--out", "tasks"]) == 1
    assert "nemesis boom" in capsys.readouterr().err


def test_calibrate_and_report_and_study_edges(monkeypatch, capsys, tmp_path):
    prereg = tmp_path / "prereg.md"
    monkeypatch.setattr(cli_mod, "render_preregistration_template",
                        lambda cal, **kwargs: "PREREG")
    monkeypatch.setattr(cli_mod, "calibrate_from_runs",
                        lambda targets, **kwargs: {
                            "verdict_line": "CAL VERDICT",
                            "calibration_json": "cal.json",
                            "calibration_md": "cal.md",
                        })
    assert cli_mod.main(["calibrate", "r1", "r2", "--prereg-out", str(prereg)]) == 0
    out = capsys.readouterr().out
    assert "CAL VERDICT" in out and "preregistration template" in out
    assert prereg.exists()
    assert cli_mod.main(["calibrate"]) == 2
    assert "usage: harnesslab calibrate" in capsys.readouterr().err
    assert cli_mod.main(["calibrate", "--aa", "only-one"]) == 2
    assert "usage: harnesslab calibrate --aa" in capsys.readouterr().err
    monkeypatch.setattr(cli_mod, "run_aa_calibration",
                        lambda a, b, **kwargs: {"verdict_line": "AA",
                                               "calibration_json": "c.json",
                                               "calibration_md": "c.md"})
    assert cli_mod.main(["calibrate", "--aa", "a.json", "tasks"]) == 0
    assert "AA" in capsys.readouterr().out
    monkeypatch.setattr(cli_mod, "calibrate_from_runs",
                        lambda *a, **k: (_ for _ in ()).throw(CalibrationError("cal boom")))
    assert cli_mod.main(["calibrate", "r1"]) == 1
    assert "cal boom" in capsys.readouterr().err

    monkeypatch.setattr(cli_mod, "generate_report",
                        lambda run, **kwargs: {"verdict_line": "R",
                                              "md_path": "r.md", "html_path": "r.html"})
    assert cli_mod.main(["report", "run"]) == 0
    assert "R" in capsys.readouterr().out
    monkeypatch.setattr(cli_mod, "generate_report",
                        lambda run, **kwargs: (_ for _ in ()).throw(ReportError("rep boom")))
    assert cli_mod.main(["report", "run"]) == 1
    assert "rep boom" in capsys.readouterr().err

    study_dir = tmp_path / "study"
    (study_dir / "study").mkdir(parents=True)
    (study_dir / "study" / "comparison.json").write_text(
        json.dumps({"verdict_line": "STUDY"}), encoding="utf-8")
    monkeypatch.setattr(cli_mod, "run_study",
                        lambda *a, **k: str(study_dir))
    assert cli_mod.main(["study", "a.json", "b.json", "tasks"]) == 0
    out = capsys.readouterr().out
    assert "STUDY" in out and "study complete" in out
    monkeypatch.setattr(cli_mod, "run_study",
                        lambda *a, **k: (_ for _ in ()).throw(StudyError("study boom")))
    assert cli_mod.main(["study", "a.json", "b.json", "tasks"]) == 1
    assert "study boom" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        cli_mod.main(["study"])
    assert exc.value.code == 2


def test_ui_url_fragment_and_remote_gate(monkeypatch, capsys, tmp_path):
    class FakeServer:
        def __init__(self):
            self.url = None
        def serve_forever(self):
            raise KeyboardInterrupt
        def server_close(self):
            pass

    captured = {}

    def fake_make_server(host, port, token, allow_ollama):
        captured.update(host=host, port=port, token=token,
                        allow_ollama=allow_ollama)
        return FakeServer()

    monkeypatch.setattr(cli_mod, "make_server", fake_make_server)
    assert cli_mod.main(["ui", "--port", "0"]) == 0
    out = capsys.readouterr().out
    assert captured["host"] == "127.0.0.1"
    assert captured["allow_ollama"] is False
    assert f"/#token={captured['token']}" in out
    assert "fragment" in out and "X-HarnessLab-Token" in out

    # Non-localhost is refused without --allow-remote, warns with it.
    assert cli_mod.main(["ui", "--host", "0.0.0.0"]) == 2
    assert "refusing to bind" in capsys.readouterr().err
    assert cli_mod.main(["ui", "--host", "0.0.0.0", "--allow-remote", "--port", "0"]) == 0
    out = capsys.readouterr().out
    assert "warning: binding to non-localhost host" in out
