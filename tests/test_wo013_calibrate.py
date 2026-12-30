"""Hermetic tests for WO-013 A/A calibration, FPR estimation, report limits, and prereg template."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from harnesslab.calibrate import (
    CalibrationError,
    calibrate_from_runs,
    render_preregistration_template,
    run_aa_calibration,
)
from harnesslab.cli import main as cli_main
from harnesslab.report import generate_report


def _write_fake_compare_dir(
    run_dir: str,
    *,
    num_tasks: int = 12,
    trials: int = 5,
    discordant_pairs: int = 0,
) -> None:
    """Create a hermetic comparison.json with paired trial outcomes."""
    os.makedirs(run_dir, exist_ok=True)
    tasks = []
    a_passed_total = 0
    b_passed_total = 0
    pair_idx = 0

    for i in range(num_tasks):
        a_trials = []
        b_trials = []
        a_p = 0
        b_p = 0
        for j in range(trials):
            if pair_idx < discordant_pairs:
                # Alternate A-only and B-only passes so observed delta stays near 0 while variance is nonzero
                a_ok = (pair_idx % 2 == 0)
                b_ok = not a_ok
            else:
                a_ok = (j % 2 == 0)
                b_ok = a_ok
            pair_idx += 1
            a_p += int(a_ok)
            b_p += int(b_ok)
            a_trials.append({"verdict": "PASS" if a_ok else "FAIL", "steps": 1, "seconds": 1.0, "tool_calls": 1, "seed": 100 + j})
            b_trials.append({"verdict": "PASS" if b_ok else "FAIL", "steps": 1, "seconds": 1.0, "tool_calls": 1, "seed": 100 + j})
        a_passed_total += a_p
        b_passed_total += b_p
        tasks.append({
            "task_id": f"t{i+1:02d}-sample",
            "a_passed": a_p,
            "b_passed": b_p,
            "a_measured": trials,
            "b_measured": trials,
            "a_unmeasured": 0,
            "b_unmeasured": 0,
            "a_not_attempted": 0,
            "b_not_attempted": 0,
            "flip": "none" if a_p == b_p else ("fixed" if b_p > a_p else "broke"),
            "a_trials": a_trials,
            "b_trials": b_trials,
        })

    total = num_tasks * trials
    comp = {
        "report_id": os.path.basename(run_dir),
        "trials": trials,
        "temperature": 0.7,
        "seed_base": 20261229,
        "seed_policy": "paired",
        "harness_a": {"name": "arm-a", "version": "1.0.0", "model": "scripted:test"},
        "harness_b": {"name": "arm-b", "version": "1.0.0", "model": "scripted:test"},
        "taskset": "tasks/starter",
        "verdict_line": "test",
        "a": {"passed": a_passed_total, "failed": total - a_passed_total, "measured": total, "unmeasured": 0, "not_attempted": 0, "total": total},
        "b": {"passed": b_passed_total, "failed": total - b_passed_total, "measured": total, "unmeasured": 0, "not_attempted": 0, "total": total},
        "tasks": tasks,
    }
    with open(os.path.join(run_dir, "comparison.json"), "w", encoding="utf-8") as fh:
        json.dump(comp, fh, indent=2)


def test_permutation_calibration_computes_fpr_and_recommendations(tmp_path):
    run_dir = str(tmp_path / "run-1")
    _write_fake_compare_dir(run_dir, num_tasks=12, trials=5, discordant_pairs=24)

    cal = calibrate_from_runs(
        [run_dir],
        bar=4,
        flip_bar=2,
        iterations=500,
        seed=42,
        method="permutation",
        out_dir=str(tmp_path / "cal-out"),
    )

    assert cal["method"] == "permutation"
    assert cal["iterations"] == 500
    assert cal["total_opportunities"] == 60
    assert 0.0 <= cal["aggregate"]["false_positive_rate"] <= 1.0
    assert cal["aggregate"]["false_positives"] > 0  # 24 discordant pairs produce |delta| >= 4 frequently
    assert cal["aggregate"]["recommended_bar_5pct"] >= 1
    assert cal["per_task_flip"]["recommended_flip_bar_5pct"] >= 1
    assert os.path.isfile(cal["calibration_json"])
    assert os.path.isfile(cal["calibration_md"])


def test_bootstrap_calibration_method(tmp_path):
    run_dir = str(tmp_path / "run-boot")
    _write_fake_compare_dir(run_dir, num_tasks=6, trials=5, discordant_pairs=12)

    cal = calibrate_from_runs(
        [run_dir],
        bar=6,
        flip_bar=3,
        iterations=200,
        seed=7,
        method="bootstrap",
        out_dir=str(tmp_path / "cal-boot"),
    )
    assert cal["method"] == "bootstrap"
    assert cal["total_opportunities"] == 30
    assert 0.0 <= cal["per_task_flip"]["family_wise_fpr"] <= 1.0


def test_aa_mode_same_config_both_arms_scripted(tmp_path):
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bare_cfg = os.path.join(repo_root, "examples", "bare.json")
    starter_dir = os.path.join(repo_root, "tasks", "starter")
    # Use a small 2-task subset in tmp_path for speed
    mini_tasks = tmp_path / "mini_tasks"
    mini_tasks.mkdir()
    for name in ("t01-file-read-answer.json", "t07-calculator-use.json"):
        shutil.copy2(os.path.join(starter_dir, name), mini_tasks / name)

    cal = run_aa_calibration(
        bare_cfg,
        str(mini_tasks),
        trials=2,
        temperature=0.0,
        seed_base=100,
        bar=2,
        flip_bar=1,
        iterations=100,
        cal_seed=100,
        out_dir=str(tmp_path / "aa-out"),
    )
    assert cal["aa_mode"] is True
    assert cal["observed"]["delta"] == 0
    assert cal["aggregate"]["false_positive_rate"] == 0.0
    assert os.path.isfile(os.path.join(cal["aa_compare_dir"], "comparison.json"))
    with open(os.path.join(cal["aa_compare_dir"], "comparison.json"), "r", encoding="utf-8") as fh:
        comp = json.load(fh)
    assert comp["aa_mode"] is True
    assert comp["harness_a"]["name"] == comp["harness_b"]["name"]


def test_report_limits_updated_with_measured_calibration(tmp_path):
    run_dir = str(tmp_path / "run-rep")
    _write_fake_compare_dir(run_dir, num_tasks=12, trials=5, discordant_pairs=18)
    cal = calibrate_from_runs(
        [run_dir],
        bar=6,
        flip_bar=3,
        iterations=300,
        seed=99,
        out_dir=run_dir,  # writes calibration.json inside comp_dir
    )

    rep = generate_report(run_dir, bar=6, flip_bar=3, calibration=cal)
    with open(rep["md_path"], "r", encoding="utf-8") as fh:
        md = fh.read()
    with open(rep["html_path"], "r", encoding="utf-8") as fh:
        html_text = fh.read()

    assert "Measured calibration" in md
    assert "false-positive rate" in md
    assert str(cal["aggregate"]["recommended_bar_5pct"]) in md
    assert "Measured calibration" in html_text
    assert rep["summary"]["calibration"] is not None


def test_report_no_silent_calibration_blend_without_flag(tmp_path):
    # WO015-F09: calibration.json sitting in the compare dir is NOT silently
    # blended; an explicit --calibration flag is required.
    run_dir = str(tmp_path / "run-nocal")
    _write_fake_compare_dir(run_dir, num_tasks=12, trials=5, discordant_pairs=18)
    with open(os.path.join(run_dir, "calibration.json"), "w", encoding="utf-8") as fh:
        json.dump({"aggregate": {"fpr": 1.0}}, fh)
    rep = generate_report(run_dir, bar=6, flip_bar=3)
    assert rep["summary"]["calibration"] is None
    md = open(rep["md_path"], encoding="utf-8").read()
    assert "false-positive rate" not in md
    # With an explicit flag (real calibration dict) it is blended.
    cal = calibrate_from_runs([run_dir], bar=6, flip_bar=3, iterations=300,
                              seed=99, out_dir=str(tmp_path / "cal-nocal"))
    rep2 = generate_report(run_dir, bar=6, flip_bar=3, calibration=cal)
    assert rep2["summary"]["calibration"] is not None
    assert "false-positive rate" in open(rep2["md_path"], encoding="utf-8").read()


def test_preregistration_template_includes_calibrated_bars(tmp_path):
    run_dir = str(tmp_path / "run-pre")
    _write_fake_compare_dir(run_dir, num_tasks=12, trials=5, discordant_pairs=20)
    cal = calibrate_from_runs([run_dir], bar=6, flip_bar=3, iterations=300, seed=11, out_dir=str(tmp_path / "cal"))

    text = render_preregistration_template(cal, study_id="WO-014", title="Next Study")
    assert "# WO-014 pre-registration — Next Study" in text
    assert f"`>= {cal['aggregate']['recommended_bar_5pct']}` of `60`" in text
    assert f"`>= {cal['per_task_flip']['recommended_flip_bar_5pct']}` of `5`" in text
    assert "Calibrated bars / decision rules" in text


def test_calibrate_cli_trace_and_aa_and_errors(tmp_path, capsys):
    run_dir = str(tmp_path / "run-cli")
    _write_fake_compare_dir(run_dir, num_tasks=4, trials=5, discordant_pairs=8)
    prereg_path = str(tmp_path / "prereg.md")

    rc = cli_main([
        "calibrate", run_dir,
        "--bar", "4", "--flip-bar", "2", "--iterations", "100",
        "--out", str(tmp_path / "cli-cal"),
        "--prereg-out", prereg_path,
        "--study-id", "WO-TEST",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Calibration (" in out
    assert os.path.isfile(prereg_path)

    # Error on missing run_dir
    rc_err = cli_main(["calibrate", str(tmp_path / "missing")])
    assert rc_err == 1
    with pytest.raises(CalibrationError):
        calibrate_from_runs([], iterations=100)
