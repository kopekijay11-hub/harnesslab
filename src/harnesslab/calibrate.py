"""A/A calibration and permutation/resampling analysis for HarnessLab (WO-013).

Supports:
1. Resampling / paired permutation calibration on existing WO-004/005 (or any)
   compare/study trace directories to estimate empirical false-positive rates
   for aggregate bars and per-task flip bars under the A/A null.
2. Live A/A mode: running the exact same harness config on both arms (e.g.
   scripted/fake or real model when approved) and calibrating on the A/A run.
3. Updating report Limits sections with measured calibration metrics.
4. Generating a pre-registration template with next-study bars derived from
   measured calibration.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
from datetime import datetime, timezone
from typing import Any

from .compare import compare
from .config import load_harness
from .report import resolve_comparison_dir
from .runner import RESULTS_DIR, _now_stamp


class CalibrationError(Exception):
    """Raised when calibration inputs are missing or invalid."""


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_task_pairs(comp: dict[str, Any], source_label: str) -> list[dict[str, Any]]:
    tasks_raw = comp.get("tasks") or []
    if not tasks_raw:
        raise CalibrationError(f"no tasks found in comparison.json ({source_label})")

    extracted: list[dict[str, Any]] = []
    for t in tasks_raw:
        tid = str(t.get("task_id", ""))
        a_trials = t.get("a_trials")
        b_trials = t.get("b_trials")
        if isinstance(a_trials, list) and isinstance(b_trials, list) and a_trials and b_trials:
            n = min(len(a_trials), len(b_trials))
            pairs: list[tuple[bool, bool]] = []
            for j in range(n):
                av = a_trials[j].get("verdict")
                bv = b_trials[j].get("verdict")
                if av in ("PASS", "FAIL") and bv in ("PASS", "FAIL"):
                    pairs.append((av == "PASS", bv == "PASS"))
        else:
            ap = int(t.get("a_passed", 0))
            am = int(t.get("a_measured", 0))
            bp = int(t.get("b_passed", 0))
            bm = int(t.get("b_measured", 0))
            n = min(am, bm)
            pairs = [
                (j < ap, j < bp)
                for j in range(n)
            ]

        try:
            weight = float(t.get("consequence_weight", 1.0))
        except (TypeError, ValueError):
            weight = 1.0
        if weight <= 0:
            weight = 1.0

        extracted.append({
            "source": source_label,
            "task_id": tid,
            "weight": weight,
            "pairs": pairs,
        })
    return extracted


def _quantile(sorted_vals: list[int | float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = q * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = idx - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _recommend_threshold(abs_values: list[int], alpha: float, max_possible: int) -> int:
    n = len(abs_values)
    if n == 0:
        return 1
    limit = max(1, max_possible)
    for cand in range(1, limit + 2):
        fpr = sum(1 for v in abs_values if v >= cand) / n
        if fpr <= alpha:
            return cand
    return limit + 1


def calibrate_from_runs(
    run_dirs: list[str],
    *,
    bar: int = 6,
    flip_bar: int = 3,
    iterations: int = 2000,
    seed: int = 20261229,
    method: str = "permutation",
    aa_mode: bool = False,
    out_dir: str | None = None,
) -> dict[str, Any]:
    """Run permutation or bootstrap A/A calibration on one or more compare/study runs."""
    if not run_dirs:
        raise CalibrationError("at least one run directory is required")
    if bar < 1:
        raise CalibrationError(f"bar must be >= 1, got {bar}")
    if flip_bar < 1:
        raise CalibrationError(f"flip_bar must be >= 1, got {flip_bar}")
    if iterations < 10:
        raise CalibrationError(f"iterations must be >= 10, got {iterations}")
    if method not in ("permutation", "bootstrap"):
        raise CalibrationError(f"unsupported calibration method {method!r}; expected 'permutation' or 'bootstrap'")

    all_tasks: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []

    for rdir in run_dirs:
        comp_dir = resolve_comparison_dir(rdir)
        comp_path = os.path.join(comp_dir, "comparison.json")
        try:
            with open(comp_path, "r", encoding="utf-8") as fh:
                comp = json.load(fh)
        except (OSError, ValueError) as exc:
            raise CalibrationError(f"failed to read {comp_path}: {exc}") from exc

        label = comp.get("report_id") or os.path.basename(os.path.abspath(comp_dir))
        task_entries = _extract_task_pairs(comp, label)
        all_tasks.extend(task_entries)
        a_stats = comp.get("a") or {}
        b_stats = comp.get("b") or {}
        sources.append({
            "run_dir": comp_dir,
            "report_id": label,
            "harness_a": (comp.get("harness_a") or {}).get("name"),
            "harness_b": (comp.get("harness_b") or {}).get("name"),
            "model": (comp.get("harness_a") or {}).get("model"),
            "trials": int(comp.get("trials") or 1),
            "a_passed": int(a_stats.get("passed", 0)),
            "b_passed": int(b_stats.get("passed", 0)),
            "a_measured": int(a_stats.get("measured", 0)),
            "b_measured": int(b_stats.get("measured", 0)),
        })

    total_pairs = sum(len(t["pairs"]) for t in all_tasks)
    if total_pairs == 0:
        raise CalibrationError("no measured paired trials found in the provided run(s)")

    obs_a = sum(1 for t in all_tasks for a, _ in t["pairs"] if a)
    obs_b = sum(1 for t in all_tasks for _, b in t["pairs"] if b)
    obs_delta = obs_b - obs_a
    obs_task_deltas = [
        sum(1 for _, b in t["pairs"] if b) - sum(1 for a, _ in t["pairs"] if a)
        for t in all_tasks
    ]
    obs_max_task_delta = max((abs(d) for d in obs_task_deltas), default=0)
    obs_flips_ge_bar = sum(1 for d in obs_task_deltas if abs(d) >= flip_bar)

    # Consequence-weighted aggregate: weighted average of per-task deltas in
    # rate units (pass-rate difference), beside the unweighted count delta.
    task_weights = [t["weight"] for t in all_tasks]
    weight_total = sum(task_weights)
    obs_task_delta_rates = []
    for t in all_tasks:
        pairs = t["pairs"]
        n = len(pairs)
        if n == 0:
            obs_task_delta_rates.append(0.0)
            continue
        a_ok = sum(1 for a, _ in pairs if a)
        b_ok = sum(1 for _, b in pairs if b)
        obs_task_delta_rates.append((b_ok - a_ok) / n)
    obs_weighted_delta_rate = (
        sum(w * d for w, d in zip(task_weights, obs_task_delta_rates)) / weight_total
    ) if weight_total > 0 else 0.0

    rng = random.Random(seed)
    null_deltas: list[int] = []
    null_abs_deltas: list[int] = []
    null_max_task_deltas: list[int] = []
    null_weighted_deltas: list[float] = []

    for _ in range(iterations):
        iter_delta = 0
        iter_max_task = 0
        iter_weighted = 0.0
        for t in all_tasks:
            pairs = t["pairs"]
            w = t["weight"]
            n = len(pairs)
            if not pairs:
                continue
            task_delta = 0
            if method == "permutation":
                for a_ok, b_ok in pairs:
                    if a_ok == b_ok:
                        continue
                    diff = (1 if b_ok else 0) - (1 if a_ok else 0)
                    if rng.random() < 0.5:
                        diff = -diff
                    task_delta += diff
            else:
                # Bootstrap within-task pooled outcomes into two pseudo-arms
                pool = [val for pair in pairs for val in pair]
                k = len(pairs)
                pseudo_a = sum(1 for val in rng.choices(pool, k=k) if val)
                pseudo_b = sum(1 for val in rng.choices(pool, k=k) if val)
                task_delta = pseudo_b - pseudo_a

            task_delta_rate = task_delta / n
            iter_delta += task_delta
            iter_weighted += w * task_delta_rate
            if abs(task_delta) > iter_max_task:
                iter_max_task = abs(task_delta)

        null_deltas.append(iter_delta)
        null_abs_deltas.append(abs(iter_delta))
        null_max_task_deltas.append(iter_max_task)
        null_weighted_deltas.append(iter_weighted / weight_total if weight_total > 0 else 0.0)

    sorted_abs = sorted(null_abs_deltas)
    sorted_max_task = sorted(null_max_task_deltas)
    mean_delta = sum(null_deltas) / iterations
    var_delta = sum((d - mean_delta) ** 2 for d in null_deltas) / iterations
    std_delta = math.sqrt(var_delta)

    agg_fp = sum(1 for d in null_abs_deltas if d >= bar)
    agg_pos_fp = sum(1 for d in null_deltas if d >= bar)
    agg_neg_fp = sum(1 for d in null_deltas if d <= -bar)
    flip_fp = sum(1 for m in null_max_task_deltas if m >= flip_bar)

    # Consequence-weighted aggregate FPR: weighted average per-task delta rate
    # (a rate in [-1, 1]) vs the bar expressed as a rate. The bar is an aggregate
    # count over total paired opportunities, so bar / total_opportunities is its
    # rate equivalent. When bar exceeds the number of opportunities the aggregate
    # bar is unreachable and the rate would exceed 1; clamp it to 1.0 and record
    # that the resulting weighted FPR of 0 is by construction, not evidence
    # (WO-020-F06).
    bar_rate_raw = bar / total_pairs if total_pairs > 0 else 0.0
    bar_rate_clamped = bar_rate_raw > 1.0
    bar_rate = min(1.0, bar_rate_raw)
    weighted_note = None
    if bar_rate_clamped:
        weighted_note = (
            f"bar={bar} exceeds total paired opportunities={total_pairs}; the aggregate "
            "bar is unreachable, so bar_rate is clamped to 1.0 and a weighted FPR of 0 "
            "is by construction, not evidence")
    weighted_fp = sum(1 for d in null_weighted_deltas if abs(d) >= bar_rate)
    weighted_fpr = weighted_fp / iterations

    max_task_len = max((len(t["pairs"]) for t in all_tasks), default=1)
    rec_bar_5 = _recommend_threshold(null_abs_deltas, 0.05, total_pairs)
    rec_bar_1 = _recommend_threshold(null_abs_deltas, 0.01, total_pairs)
    rec_flip_5 = _recommend_threshold(null_max_task_deltas, 0.05, max_task_len)
    rec_flip_1 = _recommend_threshold(null_max_task_deltas, 0.01, max_task_len)

    rec_bar_5_fpr = sum(1 for d in null_abs_deltas if d >= rec_bar_5) / iterations
    rec_flip_5_fpr = sum(1 for m in null_max_task_deltas if m >= rec_flip_5) / iterations

    result: dict[str, Any] = {
        "schema_version": "wo013-calibration-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "aa_mode": aa_mode,
        "method": method,
        "iterations": iterations,
        "seed": seed,
        "bar": bar,
        "flip_bar": flip_bar,
        "num_tasks": len(all_tasks),
        "trials_per_task": max_task_len,
        "total_opportunities": total_pairs,
        "sources": sources,
        "observed": {
            "a_passed": obs_a,
            "b_passed": obs_b,
            "delta": obs_delta,
            "abs_delta": abs(obs_delta),
            "max_abs_task_delta": obs_max_task_delta,
            "flips_ge_bar": obs_flips_ge_bar,
        },
        "aggregate": {
            "false_positives": agg_fp,
            "false_positive_rate": round(agg_fp / iterations, 6),
            "one_sided_positive_fpr": round(agg_pos_fp / iterations, 6),
            "one_sided_negative_fpr": round(agg_neg_fp / iterations, 6),
            "mean_delta": round(mean_delta, 4),
            "std_delta": round(std_delta, 4),
            "median_abs_delta": _quantile(sorted_abs, 0.50),
            "p95_abs_delta": _quantile(sorted_abs, 0.95),
            "p99_abs_delta": _quantile(sorted_abs, 0.99),
            "max_abs_delta": sorted_abs[-1] if sorted_abs else 0,
            "recommended_bar_5pct": rec_bar_5,
            "recommended_bar_5pct_fpr": round(rec_bar_5_fpr, 6),
            "recommended_bar_1pct": rec_bar_1,
        },
        "per_task_flip": {
            "family_wise_false_positives": flip_fp,
            "family_wise_fpr": round(flip_fp / iterations, 6),
            "p95_max_abs_task_delta": _quantile(sorted_max_task, 0.95),
            "max_abs_task_delta_null": sorted_max_task[-1] if sorted_max_task else 0,
            "recommended_flip_bar_5pct": rec_flip_5,
            "recommended_flip_bar_5pct_fpr": round(rec_flip_5_fpr, 6),
            "recommended_flip_bar_1pct": rec_flip_1,
        },
        "weighted": {
            "bar": bar,
            "bar_rate": round(bar_rate, 6),
            "bar_rate_raw": round(bar_rate_raw, 6),
            "bar_rate_clamped": bar_rate_clamped,
            "bar_rate_units": ("bar / total_opportunities clamped to [0, 1]; the weighted "
                              "delta is a per-task weighted rate in [-1, 1]"),
            "note": weighted_note,
            "observed_weighted_delta_rate": round(obs_weighted_delta_rate, 6),
            "false_positives": weighted_fp,
            "false_positive_rate": round(weighted_fpr, 6),
            "task_weights": {t["task_id"]: t["weight"] for t in all_tasks},
        },
    }

    if out_dir is None:
        os.makedirs(RESULTS_DIR, exist_ok=True)
        out_dir = os.path.join(RESULTS_DIR, f"{_now_stamp()}-calibration")
    os.makedirs(out_dir, exist_ok=True)

    cal_json = os.path.join(out_dir, "calibration.json")
    with open(cal_json, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")

    cal_md = os.path.join(out_dir, "calibration.md")
    with open(cal_md, "w", encoding="utf-8") as fh:
        fh.write(render_calibration_markdown(result))

    result["out_dir"] = out_dir
    result["calibration_json"] = cal_json
    result["calibration_md"] = cal_md
    result["verdict_line"] = format_calibration_summary(result)
    return result


def run_aa_calibration(
    harness_path: str,
    taskset_dir: str,
    *,
    trials: int = 5,
    temperature: float | None = 0.7,
    seed_base: int = 20261229,
    bar: int = 6,
    flip_bar: int = 3,
    iterations: int = 2000,
    cal_seed: int = 20261229,
    method: str = "permutation",
    timeout: float | None = None,
    num_ctx: int | None = 8192,
    venue: str = "local",
    session_id: str | None = None,
    out_dir: str | None = None,
) -> dict[str, Any]:
    """Run an A/A comparison (same harness config on both arms) and calibrate on it."""
    load_harness(harness_path)
    harness_sha = _sha256_file(harness_path)

    aa_compare_dir = compare(
        harness_path,
        harness_path,
        taskset_dir,
        trials=trials,
        temperature=temperature,
        seed_base=seed_base,
        timeout=timeout,
        venue=venue,
        session_id=session_id,
        num_ctx=num_ctx,
        run_label="aa-calibration",
    )

    comp_path = os.path.join(aa_compare_dir, "comparison.json")
    with open(comp_path, "r", encoding="utf-8") as fh:
        comp = json.load(fh)
    comp["aa_mode"] = True
    comp["aa_harness_sha256"] = harness_sha
    with open(comp_path, "w", encoding="utf-8") as fh:
        json.dump(comp, fh, indent=2)
        fh.write("\n")

    cal_out = out_dir or aa_compare_dir
    result = calibrate_from_runs(
        [aa_compare_dir],
        bar=bar,
        flip_bar=flip_bar,
        iterations=iterations,
        seed=cal_seed,
        method=method,
        aa_mode=True,
        out_dir=cal_out,
    )
    result["aa_compare_dir"] = aa_compare_dir
    result["aa_harness_sha256"] = harness_sha
    with open(result["calibration_json"], "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    return result


def format_calibration_summary(cal: dict[str, Any]) -> str:
    """Return a concise one-line plain-English calibration summary."""
    agg = cal["aggregate"]
    flip = cal["per_task_flip"]
    wtd = cal.get("weighted", {})
    mode_tag = "A/A" if cal.get("aa_mode") else cal.get("method", "permutation")
    summary = (
        f"Calibration ({mode_tag}, {cal['iterations']} resamples, {cal['total_opportunities']} opps/arm): "
        f"bar +/-{cal['bar']} FPR={agg['false_positive_rate']:.1%} "
        f"({agg['false_positives']}/{cal['iterations']}); "
        f"flip >={cal['flip_bar']} FWER={flip['family_wise_fpr']:.1%}; "
        f"weighted bar rate {wtd.get('bar_rate', 0):.4f} FPR={wtd.get('false_positive_rate', 0):.1%}; "
        f"recommended <=5% FPR bars: +/-{agg['recommended_bar_5pct']} agg, "
        f">={flip['recommended_flip_bar_5pct']} flip."
    )
    if wtd.get("bar_rate_clamped"):
        summary += f" NOTE: {wtd.get('note')}."
    return summary


def format_calibration_limit_line(cal: dict[str, Any]) -> str:
    """Format the measured calibration bullet for a report's Limits section."""
    agg = cal["aggregate"]
    flip = cal["per_task_flip"]
    mode_label = "A/A same-config" if cal.get("aa_mode") else cal.get("method", "permutation")
    return (
        f"Measured calibration ({mode_label}, {cal['iterations']} resamples, seed={cal['seed']}): "
        f"aggregate bar |B - A| >= {cal['bar']} has false-positive rate "
        f"{agg['false_positive_rate']:.1%} ({agg['false_positives']}/{cal['iterations']}); "
        f"per-task flip bar >= {cal['flip_bar']} has family-wise false-positive rate "
        f"{flip['family_wise_fpr']:.1%} ({flip['family_wise_false_positives']}/{cal['iterations']}); "
        f"<= 5% FPR requires aggregate >= {agg['recommended_bar_5pct']} and "
        f"per-task flip >= {flip['recommended_flip_bar_5pct']}."
    )


def render_calibration_markdown(cal: dict[str, Any]) -> str:
    """Render a Markdown summary of A/A calibration results."""
    agg = cal["aggregate"]
    flip = cal["per_task_flip"]
    obs = cal["observed"]
    lines = [
        "# HarnessLab A/A Calibration Report",
        "",
        f"- **Mode:** `{'aa-same-config' if cal.get('aa_mode') else cal['method']}`",
        f"- **Iterations:** `{cal['iterations']}` (seed `{cal['seed']}`)",
        f"- **Scope:** `{cal['num_tasks']}` tasks, up to `{cal['trials_per_task']}` trials/task, `{cal['total_opportunities']}` paired opportunities/arm",
        f"- **Observed:** A={obs['a_passed']}, B={obs['b_passed']}, delta=`{obs['delta']:+d}`, max |task delta|=`{obs['max_abs_task_delta']}`",
        "",
        "## False-Positive Rates (FPR)",
        "",
        "| Check | Threshold | False positives | Empirical FPR | <=5% FPR bar | <=1% FPR bar |",
        "|---|---:|---:|---:|---:|---:|",
        (
            f"| Aggregate `|B - A|` | `>= {cal['bar']}` | "
            f"{agg['false_positives']}/{cal['iterations']} | "
            f"**{agg['false_positive_rate']:.2%}** | "
            f"`>= {agg['recommended_bar_5pct']}` ({agg['recommended_bar_5pct_fpr']:.2%}) | "
            f"`>= {agg['recommended_bar_1pct']}` |"
        ),
        (
            f"| Per-task flip (FWER) | `>= {cal['flip_bar']}` | "
            f"{flip['family_wise_false_positives']}/{cal['iterations']} | "
            f"**{flip['family_wise_fpr']:.2%}** | "
            f"`>= {flip['recommended_flip_bar_5pct']}` ({flip['recommended_flip_bar_5pct_fpr']:.2%}) | "
            f"`>= {flip['recommended_flip_bar_1pct']}` |"
        ),
        "",
        "## Null Distribution Summary",
        "",
        f"- Aggregate `delta` mean={agg['mean_delta']}, std={agg['std_delta']}, "
        f"p95(|delta|)={agg['p95_abs_delta']}, p99(|delta|)={agg['p99_abs_delta']}, max(|delta|)={agg['max_abs_delta']}.",
        f"- Per-task max |delta| p95={flip['p95_max_abs_task_delta']}, max={flip['max_abs_task_delta_null']}.",
        "",
        "## Sources",
        "",
        "| Report ID | Harness A | Harness B | Model | A pass | B pass |",
        "|---|---|---|---|---:|---:|",
    ]
    for src in cal.get("sources", []):
        lines.append(
            f"| `{src['report_id']}` | `{src['harness_a']}` | `{src['harness_b']}` | "
            f"`{src['model']}` | {src['a_passed']}/{src['a_measured']} | {src['b_passed']}/{src['b_measured']} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_preregistration_template(
    cal: dict[str, Any],
    *,
    study_id: str = "WO-NEXT",
    title: str = "Calibrated Harness A/B Study",
    model_name: str | None = None,
    taskset_path: str = "tasks/starter/",
) -> str:
    """Generate a next-study preregistration template with bars derived from calibration."""
    agg = cal["aggregate"]
    flip = cal["per_task_flip"]
    total = cal["total_opportunities"]
    trials = cal["trials_per_task"]
    num_tasks = cal["num_tasks"]
    rec_bar = agg["recommended_bar_5pct"]
    rec_flip = flip["recommended_flip_bar_5pct"]
    floor_limit = round(0.20 * total) if total > 0 else 0
    inferred_model = model_name or (cal["sources"][0]["model"] if cal.get("sources") else "ollama:<model>")
    source_ids = ", ".join(f"`{s['report_id']}`" for s in cal.get("sources", []))

    return f"""# {study_id} pre-registration — {title}

**Status:** Pre-registered template (derived from A/A calibration). No model run performed. Operator GO required before any probe/study trial.

**Calibration basis:** {source_ids or "A/A calibration"} (`{cal['method']}`, {cal['iterations']} resamples, seed `{cal['seed']}`).

## Research question

Does the Arm B harness configuration change measured pass rate vs Arm A (baseline) on `{taskset_path}` (`{num_tasks}` tasks x `{trials}` trials = `{total}` opportunities/arm) for `{inferred_model}`, under calibrated decision bars?

## Subject / arms (freeze before study)

- Subject model: `{inferred_model}` (`num_ctx=8192` explicit in both configs and CLI).
- Arm A: `<examples/arm-a.json>` — baseline instructions/config.
- Arm B: `<examples/arm-b.json>` — candidate instructions/config.
- Budgets/permissions/tools: identical across arms unless the treatment explicitly tests a budget/permission change.

## Task set (freeze before study)

- `{taskset_path}` (`{num_tasks}` tasks).

## Design (fixed before data)

- Trials: `K = {trials}` per task per arm (`{total}` measured opportunities per arm max).
- Temperature: `0.7`.
- Seed base: `20261229`. Paired seed policy identical across arms: `seed = seed_base + i*100 + j`.
- Interleaved paired execution: for each `(task i, trial j)` run Arm A then Arm B before advancing.
- Fail-fast: `3` consecutive provider-failure UNMEASURED trials => abort; mark remaining `NOT_ATTEMPTED`.
- Deterministic checks only; no LLM judge.

## Calibrated bars / decision rules (derived from A/A calibration)

- **guide-helps:** Arm B passes exceed Arm A by `>= {rec_bar}` of `{total}` measured (calibrated two-sided FPR `<= 5%`: `{agg['recommended_bar_5pct_fpr']:.2%}` at `+/-{rec_bar}`; stricter `<= 1%` bar is `>= {agg['recommended_bar_1pct']}`).
- **guide-hurts:** Arm A passes exceed Arm B by `>= {rec_bar}` of `{total}` measured.
- **no-evidence / inconclusive:** neither bar fires (`|B - A| < {rec_bar}`).
- **Task flip:** per-task delta `>= {rec_flip}` of `{trials}` trials (calibrated family-wise FPR `<= 5%` across `{num_tasks}` tasks: `{flip['recommended_flip_bar_5pct_fpr']:.2%}`; stricter `<= 1%` flip bar is `>= {flip['recommended_flip_bar_1pct']}`).
- **Prior uncalibrated bar reference:** at `+/-{cal['bar']}` aggregate, measured FPR was `{agg['false_positive_rate']:.2%}`; at `>={cal['flip_bar']}` per-task flip, measured family-wise FPR was `{flip['family_wise_fpr']:.2%}`.
- **Floor-limited rule:** if neither bar fires and BOTH arms pass `<= {floor_limit}/{total}` (`<= 20%`), report "floor-limited" (not "no-effect").
- **Missing-data / abort rule (least-favourable-fill):** `UNMEASURED`/`NOT_ATTEMPTED` trials are filled least-favourably to the claim being tested; report both observed and filled counts.
- **Probe exclusion:** probe results never counted in study aggregate.

## Execution constraints

- No model run without operator GO.
- Digest gate: commit full `expected_digest` in both arm configs before study trials.
- Final report must include calibrated FPR limits in the `## Limits` section.
"""
