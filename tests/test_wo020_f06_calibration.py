"""WO-020 F06: weighted calibration bar_rate units/clamp and by-construction note.

The weighted delta is a per-task weighted rate in [-1, 1]; the bar is an
aggregate count over paired opportunities, so bar / total_opportunities is its
rate equivalent. When bar exceeds the opportunities the rate is clamped to 1.0
and the result records that a 0 weighted FPR is by construction.
"""

import json
import os

from harnesslab.calibrate import calibrate_from_runs


def _write_compare(tmp_path, num_tasks, trials, discordant=0):
    run = tmp_path / "run"
    run.mkdir()
    tasks = []
    pair_idx = 0
    a_total = b_total = 0
    for i in range(num_tasks):
        a_trials, b_trials = [], []
        a_p = b_p = 0
        for j in range(trials):
            if pair_idx < discordant:
                a_ok = pair_idx % 2 == 0
                b_ok = not a_ok
            else:
                a_ok = j % 2 == 0
                b_ok = a_ok
            pair_idx += 1
            a_p += int(a_ok)
            b_p += int(b_ok)
            a_trials.append({"verdict": "PASS" if a_ok else "FAIL"})
            b_trials.append({"verdict": "PASS" if b_ok else "FAIL"})
        a_total += a_p
        b_total += b_p
        tasks.append({"task_id": f"t{i+1:02d}", "a_trials": a_trials, "b_trials": b_trials})
    comp = {
        "report_id": os.path.basename(run),
        "trials": trials,
        "seed_base": 1,
        "harness_a": {"name": "a", "version": "1", "model": "scripted:m"},
        "harness_b": {"name": "b", "version": "1", "model": "scripted:m"},
        "taskset": "tasks",
        "a": {"passed": a_total, "measured": num_tasks * trials, "unmeasured": 0},
        "b": {"passed": b_total, "measured": num_tasks * trials, "unmeasured": 0},
        "tasks": tasks,
    }
    with open(os.path.join(run, "comparison.json"), "w") as fh:
        json.dump(comp, fh)
    return str(run)


def test_bar_rate_clamped_and_noted_when_bar_exceeds_opportunities(tmp_path):
    # 2 tasks x 2 trials = 4 paired opportunities, but bar=6: the aggregate bar
    # is unreachable, so the rate must be clamped and the 0 FPR explained.
    run = _write_compare(tmp_path, num_tasks=2, trials=2, discordant=0)
    cal = calibrate_from_runs([run], bar=6, flip_bar=3, iterations=200, seed=1,
                             out_dir=str(tmp_path / "cal"))
    w = cal["weighted"]
    assert w["bar_rate_raw"] == 1.5
    assert w["bar_rate"] == 1.0
    assert w["bar_rate_clamped"] is True
    assert w["note"] and "by construction" in w["note"]
    assert w["false_positive_rate"] == 0.0
    assert "by construction" in cal["verdict_line"]


def test_bar_rate_in_range_for_valid_bar(tmp_path):
    run = _write_compare(tmp_path, num_tasks=12, trials=5, discordant=24)
    cal = calibrate_from_runs([run], bar=6, flip_bar=3, iterations=200, seed=1,
                             out_dir=str(tmp_path / "cal2"))
    w = cal["weighted"]
    assert w["bar_rate_raw"] == 0.1
    assert w["bar_rate"] == 0.1
    assert w["bar_rate_clamped"] is False
    assert w["note"] is None
    assert 0.0 <= w["false_positive_rate"] <= 1.0
