"""One-page Markdown + HTML report generator for HarnessLab compare/study runs."""

from __future__ import annotations

import html
import json
import os
from typing import Any


class ReportError(Exception):
    """Raised when a run directory cannot be turned into a report."""


def resolve_comparison_dir(run_dir: str) -> str:
    """Return the directory containing ``comparison.json`` for a compare or study run."""
    if not os.path.isdir(run_dir):
        raise ReportError(f"run directory does not exist: {run_dir}")
    if os.path.isfile(os.path.join(run_dir, "comparison.json")):
        return run_dir
    study_sub = os.path.join(run_dir, "study")
    if os.path.isfile(os.path.join(study_sub, "comparison.json")):
        return study_sub
    raise ReportError(f"no comparison.json found in {run_dir}")


def _arm_counts(stats: dict[str, Any]) -> dict[str, int]:
    passed = int(stats.get("passed", 0))
    failed = int(stats.get("failed", 0))
    unmeasured = int(stats.get("unmeasured", 0))
    not_attempted = int(stats.get("not_attempted", 0))
    measured = int(stats.get("measured", passed + failed))
    total = int(stats.get("total", measured + unmeasured + not_attempted))
    return {
        "passed": passed,
        "failed": failed,
        "measured": measured,
        "unmeasured": unmeasured,
        "not_attempted": not_attempted,
        "total": total,
    }


def _signed(n: int) -> str:
    return f"+{n}" if n > 0 else str(n)


def _extract_provenance(comp: dict[str, Any], comp_dir: str) -> dict[str, Any]:
    prov = comp.get("provenance") or {}
    pa = prov.get("a") or {}
    pb = prov.get("b") or {}
    ha = comp.get("harness_a") or {}
    hb = comp.get("harness_b") or {}

    ckpt_path = os.path.join(comp_dir, "checkpoint.json")
    ckpt: dict[str, Any] = {}
    if os.path.isfile(ckpt_path):
        try:
            with open(ckpt_path, "r", encoding="utf-8") as fh:
                ckpt = json.load(fh)
        except (OSError, ValueError):
            ckpt = {}

    model = pa.get("model_name") or pb.get("model_name") or ha.get("model") or hb.get("model") or "unknown"
    provider = pa.get("provider") or pb.get("provider") or "unknown"
    if provider != "unknown" and not str(model).startswith(f"{provider}:"):
        model_display = f"{provider}:{model}"
    else:
        model_display = str(model)

    return {
        "model": model_display,
        "model_digest_expected": pa.get("model_digest_expected") or pb.get("model_digest_expected"),
        "model_digest_actual": pa.get("model_digest_actual") or pb.get("model_digest_actual"),
        "digest_verified": pa.get("digest_verified") if "digest_verified" in pa else pb.get("digest_verified"),
        "venue": pa.get("venue") or pb.get("venue") or "unknown",
        "session_id": pa.get("session_id") or pb.get("session_id") or "unknown",
        "num_ctx": pa.get("num_ctx") or pb.get("num_ctx"),
        "ollama_version": pa.get("ollama_version") or pb.get("ollama_version"),
        "endpoint_host": pa.get("endpoint_host") or pb.get("endpoint_host"),
        "taskset": comp.get("taskset") or "unknown",
        "taskset_hash": ckpt.get("taskset_hash"),
        "harness_a_name": f"{ha.get('name', 'A')} v{ha.get('version', '?')}",
        "harness_b_name": f"{hb.get('name', 'B')} v{hb.get('version', '?')}",
        "harness_a_sha256": ckpt.get("harness_a_sha256"),
        "harness_b_sha256": ckpt.get("harness_b_sha256"),
        "report_id": comp.get("report_id") or os.path.basename(os.path.abspath(comp_dir)),
    }


def build_one_page_report(
    run_dir: str,
    *,
    bar: int = 6,
    flip_bar: int = 3,
    calibration: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    """Build structured one-page report data from ``comparison.json``."""
    comp_dir = resolve_comparison_dir(run_dir)
    comp_path = os.path.join(comp_dir, "comparison.json")
    try:
        with open(comp_path, "r", encoding="utf-8") as fh:
            comp = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ReportError(f"failed to read {comp_path}: {exc}") from exc

    a = _arm_counts(comp.get("a") or {})
    b = _arm_counts(comp.get("b") or {})
    delta = b["passed"] - a["passed"]

    # Least-favourable fill for missing/unmeasured trials
    a_missing = a["unmeasured"] + a["not_attempted"]
    b_missing = b["unmeasured"] + b["not_attempted"]
    delta_helped_worst = b["passed"] - (a["passed"] + a_missing)
    delta_hurt_worst = a["passed"] - (b["passed"] + b_missing)

    if delta_helped_worst >= bar:
        verdict = "helped"
    elif delta_hurt_worst >= bar:
        verdict = "hurt"
    else:
        verdict = "no-evidence"

    min_total = min(a["total"], b["total"])
    floor_limit = round(0.20 * min_total) if min_total > 0 else 0
    floor_limited = (
        verdict == "no-evidence"
        and min_total > 0
        and a["passed"] <= floor_limit
        and b["passed"] <= floor_limit
    )

    tasks_raw = comp.get("tasks") or []
    task_rows: list[dict[str, Any]] = []
    flips_ge_bar: list[dict[str, Any]] = []
    for t in tasks_raw:
        ap = int(t.get("a_passed", 0))
        bp = int(t.get("b_passed", 0))
        am = int(t.get("a_measured", 0))
        bm = int(t.get("b_measured", 0))
        au = int(t.get("a_unmeasured", 0))
        bu = int(t.get("b_unmeasured", 0))
        ana = int(t.get("a_not_attempted", 0))
        bna = int(t.get("b_not_attempted", 0))
        tdelta = bp - ap
        flip = str(t.get("flip") or ("fixed" if tdelta > 0 else ("broke" if tdelta < 0 else "none")))
        is_big_flip = abs(tdelta) >= flip_bar
        row = {
            "task_id": str(t.get("task_id", "")),
            "a_passed": ap,
            "a_measured": am,
            "b_passed": bp,
            "b_measured": bm,
            "delta": tdelta,
            "flip": flip,
            "flip_ge_bar": is_big_flip,
            "a_unmeasured": au,
            "b_unmeasured": bu,
            "a_not_attempted": ana,
            "b_not_attempted": bna,
        }
        task_rows.append(row)
        if is_big_flip:
            flips_ge_bar.append(row)

    trials = int(comp.get("trials", 1))
    temperature = comp.get("temperature")
    seed_base = comp.get("seed_base")
    seed_policy = comp.get("seed_policy") or "paired seeds across arms"
    prov = _extract_provenance(comp, comp_dir)

    # Consequence-weighted verdict beside unweighted.
    consequence = comp.get("consequence") or {}
    weighted = consequence.get("weighted") or {}
    unweighted = consequence.get("unweighted") or {}
    if not unweighted:
        unweighted = {"a": {"passed": 0, "measured": 0, "pass_rate": 0.0},
                      "b": {"passed": 0, "measured": 0, "pass_rate": 0.0},
                      "delta": 0.0}
    task_weights = consequence.get("task_weights") or {}
    task_trials = consequence.get("task_trials") or {}
    allocation_rule = consequence.get("allocation_rule") or f"uniform {trials} trials/task"
    w_delta = weighted.get("delta", 0.0)
    if w_delta is None:
        w_delta = 0.0
    w_a = weighted.get("a") or {}
    w_b = weighted.get("b") or {}
    if not w_a:
        w_a = {"pass_rate": 0.0, "passed_weighted": 0.0, "weight_total": 0.0, "measured_tasks": 0}
    if not w_b:
        w_b = {"pass_rate": 0.0, "passed_weighted": 0.0, "weight_total": 0.0, "measured_tasks": 0}
    consequence_verdict_line = (
        f"weighted: B {w_b.get('pass_rate')} vs A {w_a.get('pass_rate')} "
        f"(delta {_signed(w_delta)}); "
        f"unweighted: B {unweighted.get('b',{}).get('passed')}/{unweighted.get('b',{}).get('measured')} "
        f"vs A {unweighted.get('a',{}).get('passed')}/{unweighted.get('a',{}).get('measured')} "
        f"(delta {unweighted.get('delta')})"
    )

    method_line = (
        f"Paired interleaved A/B comparison: {len(task_rows)} tasks x {trials} trials/arm "
        f"({a['total']} opportunities/arm), temperature={temperature}, "
        f"seed_base={seed_base} ({seed_policy}); deterministic checks only (no LLM judge)."
    )

    aborted = bool(comp.get("aborted"))
    abort_reason = comp.get("abort_reason")
    limits: list[str] = [
        "Deterministic pass/fail checks only; no statistical significance test or equivalence claim.",
        f"Pre-registered bars: aggregate |B - A| >= {bar} of {a['total']} (helped/hurt); per-task flip >= {flip_bar} of {trials}.",
    ]
    if a_missing == 0 and b_missing == 0 and not aborted:
        limits.append(
            f"Complete measured run (0 unmeasured, 0 not attempted in both arms); observed and least-favourable-filled counts match."
        )
    else:
        limits.append(
            f"Missing data / abort present (A: {a['unmeasured']} unmeasured, {a['not_attempted']} not attempted; "
            f"B: {b['unmeasured']} unmeasured, {b['not_attempted']} not attempted"
            + (f"; aborted: {abort_reason}" if abort_reason else "")
            + f"). Least-favourable-filled worst-case deltas: helped={_signed(delta_helped_worst)}, hurt={_signed(delta_hurt_worst)}."
        )
    if verdict == "no-evidence":
        if floor_limited:
            limits.append(f"Floor-limited: both arms <= {floor_limit}/{min_total} (<= 20%); guide effect cannot be separated from floor.")
        else:
            limits.append(f"Not floor-limited: both arms above {floor_limit}/{min_total} floor threshold.")
    limits.append("Scope: results apply only to this model, arm configurations, and task set.")

    cal_data: dict[str, Any] | None = None
    if isinstance(calibration, str):
        try:
            with open(calibration, "r", encoding="utf-8") as fh:
                cal_data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ReportError(f"failed to read calibration file {calibration}: {exc}") from exc
    elif isinstance(calibration, dict):
        cal_data = calibration
    # WO015-F09: no silent auto-discovery of calibration.json; calibration is
    # blended only when an explicit --calibration flag (str path or dict) is
    # supplied.

    if cal_data and isinstance(cal_data.get("aggregate"), dict) and isinstance(cal_data.get("per_task_flip"), dict):
        from .calibrate import format_calibration_limit_line

        limits.append(format_calibration_limit_line(cal_data))

    verdict_headline = (
        f"Verdict: {verdict} (delta B-A = {_signed(delta)}, bar = +/-{bar}; "
        f"A {a['passed']}/{a['measured']} measured, B {b['passed']}/{b['measured']} measured)"
    )

    return {
        "comp_dir": comp_dir,
        "verdict": verdict,
        "verdict_headline": verdict_headline,
        "bar": bar,
        "flip_bar": flip_bar,
        "floor_limited": floor_limited,
        "floor_limit": floor_limit,
        "delta": delta,
        "delta_helped_worst": delta_helped_worst,
        "delta_hurt_worst": delta_hurt_worst,
        "a": a,
        "b": b,
        "tasks": task_rows,
        "flips_ge_bar": flips_ge_bar,
        "trials": trials,
        "aborted": aborted,
        "abort_reason": abort_reason,
        "method_line": method_line,
        "limits": limits,
        "provenance": prov,
        "calibration": cal_data,
        "consequence": {
            "allocation_rule": allocation_rule,
            "task_weights": {str(k): v for k, v in task_weights.items()},
            "task_trials": {str(k): v for k, v in task_trials.items()},
            "weighted": {
                "a": w_a,
                "b": w_b,
                "delta": w_delta,
            },
            "unweighted": unweighted,
            "verdict_line": consequence_verdict_line,
        },
    }


def render_report_markdown(summary: dict[str, Any]) -> str:
    """Render a concise one-page Markdown report."""
    a = summary["a"]
    b = summary["b"]
    prov = summary["provenance"]
    flips = summary["flips_ge_bar"]
    flip_bar = summary["flip_bar"]

    lines = [
        f"# HarnessLab One-Page Report ({prov['report_id']})",
        "",
        f"## Verdict: `{summary['verdict']}`",
        "",
        f"- **Bar check (`+/-{summary['bar']}`):** `{summary['verdict']}` (observed delta `B - A = {_signed(summary['delta'])}`; "
        + ("floor-limited" if summary["floor_limited"] else "not floor-limited") + ").",
        f"- **Arm A ({prov['harness_a_name']}):** {a['passed']}/{a['measured']} passed/measured "
        f"({a['unmeasured']} unmeasured, {a['not_attempted']} not attempted; total {a['total']}).",
        f"- **Arm B ({prov['harness_b_name']}):** {b['passed']}/{b['measured']} passed/measured "
        f"({b['unmeasured']} unmeasured, {b['not_attempted']} not attempted; total {b['total']}).",
        f"- **Task flips (`>= {flip_bar}` of {summary['trials']}):** "
        + (
            ", ".join(f"`{f['task_id']}` (A {f['a_passed']}/{f['a_measured']}, B {f['b_passed']}/{f['b_measured']}, delta {_signed(f['delta'])}, {f['flip']})" for f in flips)
            if flips else "none"
        ) + ".",
        "",
        "## Method",
        "",
        summary["method_line"],
        "",
        "## A/B Summary",
        "",
        "| Arm | Passed | Measured | Unmeasured | Not attempted | Total |",
        "|---|---:|---:|---:|---:|---:|",
        f"| A (`{prov['harness_a_name']}`) | {a['passed']} | {a['measured']} | {a['unmeasured']} | {a['not_attempted']} | {a['total']} |",
        f"| B (`{prov['harness_b_name']}`) | {b['passed']} | {b['measured']} | {b['unmeasured']} | {b['not_attempted']} | {b['total']} |",
        "",
        f"## Per-Task Results (flips >= {flip_bar} marked)",
        "",
        "| Task | A (pass/meas) | B (pass/meas) | Delta (B-A) | Flip | Flip >= 3? | A unmeas/NA | B unmeas/NA |",
        "|---|---:|---:|---:|---|---|---:|---:|",
    ]
    for row in summary["tasks"]:
        mark = f"**YES ({row['flip']})**" if row["flip_ge_bar"] else "no"
        lines.append(
            f"| `{row['task_id']}` | {row['a_passed']}/{row['a_measured']} | "
            f"{row['b_passed']}/{row['b_measured']} | {_signed(row['delta'])} | "
            f"{row['flip']} | {mark} | {row['a_unmeasured']}/{row['a_not_attempted']} | "
            f"{row['b_unmeasured']}/{row['b_not_attempted']} |"
        )

    lines.extend(["", "## Consequence (weighted verdict beside unweighted)", ""])
    cons = summary["consequence"]
    lines.append(f"- Allocation rule: {cons['allocation_rule']}")
    lines.append(
        f"- Arm A weighted pass rate: {cons['weighted']['a']['pass_rate']} "
        f"(weight_total {cons['weighted']['a']['weight_total']}); "
        f"unweighted {cons['unweighted']['a']['passed']}/{cons['unweighted']['a']['measured']}"
    )
    lines.append(
        f"- Arm B weighted pass rate: {cons['weighted']['b']['pass_rate']} "
        f"(weight_total {cons['weighted']['b']['weight_total']}); "
        f"unweighted {cons['unweighted']['b']['passed']}/{cons['unweighted']['b']['measured']}"
    )
    lines.append(
        f"- Weighted delta (B - A): {_signed(cons['weighted']['delta'])}; "
        f"unweighted delta: {_signed(cons['unweighted']['delta'])}"
    )
    lines.append(f"- Weighted verdict: {cons['verdict_line']}")
    lines.append("")

    lines.extend(["", "## Limits", ""])
    for lim in summary["limits"]:
        lines.append(f"- {lim}")

    lines.extend([
        "",
        "## Provenance",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Model | `{prov['model']}` |",
        f"| Digest (expected / actual / verified) | `{prov['model_digest_expected']}` / `{prov['model_digest_actual']}` / `{prov['digest_verified']}` |",
        f"| Venue | `{prov['venue']}` |",
        f"| Session ID | `{prov['session_id']}` |",
        f"| Taskset | `{prov['taskset']}` |",
    ])
    if prov.get("num_ctx") is not None:
        lines.append(f"| Context (`num_ctx`) | `{prov['num_ctx']}` |")
    if prov.get("ollama_version"):
        lines.append(f"| Ollama version | `{prov['ollama_version']}` |")
    lines.append("")
    return "\n".join(lines)


def render_report_html(summary: dict[str, Any]) -> str:
    """Render a self-contained, print-friendly one-page HTML report."""
    a = summary["a"]
    b = summary["b"]
    prov = summary["provenance"]
    verdict = summary["verdict"]
    flip_bar = summary["flip_bar"]
    flips = summary["flips_ge_bar"]

    badge_colors = {
        "helped": ("#166534", "#dcfce7", "#86efac"),
        "hurt": ("#991b1b", "#fee2e2", "#fca5a5"),
        "no-evidence": ("#92400e", "#fef3c7", "#fcd34d"),
    }
    fg, bg, bd = badge_colors.get(verdict, ("#334155", "#f1f5f9", "#cbd5e1"))

    flip_text = (
        ", ".join(
            f"{html.escape(f['task_id'])} (A {f['a_passed']}/{f['a_measured']}, "
            f"B {f['b_passed']}/{f['b_measured']}, delta {_signed(f['delta'])}, {html.escape(f['flip'])})"
            for f in flips
        )
        if flips else "none"
    )

    task_rows_html = []
    for row in summary["tasks"]:
        cls = ' class="flip-row"' if row["flip_ge_bar"] else ""
        mark = f'<span class="flip-badge">YES ({html.escape(row["flip"])})</span>' if row["flip_ge_bar"] else "no"
        task_rows_html.append(
            f"<tr{cls}>"
            f"<td><code>{html.escape(row['task_id'])}</code></td>"
            f"<td class=\"num\">{row['a_passed']}/{row['a_measured']}</td>"
            f"<td class=\"num\">{row['b_passed']}/{row['b_measured']}</td>"
            f"<td class=\"num\">{_signed(row['delta'])}</td>"
            f"<td>{html.escape(row['flip'])}</td>"
            f"<td>{mark}</td>"
            f"<td class=\"num\">{row['a_unmeasured']}/{row['a_not_attempted']}</td>"
            f"<td class=\"num\">{row['b_unmeasured']}/{row['b_not_attempted']}</td>"
            f"</tr>"
        )

    limits_html = "\n".join(f"<li>{html.escape(lim)}</li>" for lim in summary["limits"])

    prov_rows = [
        ("Model", str(prov["model"])),
        ("Digest (expected)", str(prov["model_digest_expected"])),
        ("Digest (actual)", str(prov["model_digest_actual"])),
        ("Digest verified", str(prov["digest_verified"])),
        ("Venue", str(prov["venue"])),
        ("Session ID", str(prov["session_id"])),
        ("Taskset", str(prov["taskset"])),
    ]
    if prov.get("num_ctx") is not None:
        prov_rows.append(("num_ctx", str(prov["num_ctx"])))
    if prov.get("ollama_version"):
        prov_rows.append(("Ollama version", str(prov["ollama_version"])))

    prov_html = "\n".join(
        f"<tr><th>{html.escape(k)}</th><td><code>{html.escape(v)}</code></td></tr>"
        for k, v in prov_rows
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>HarnessLab Report — {html.escape(str(prov['report_id']))}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; color: #0f172a; background: #fff; margin: 24px auto; max-width: 960px; padding: 0 16px; line-height: 1.45; }}
  h1 {{ font-size: 1.35rem; margin: 0 0 12px; }}
  h2 {{ font-size: 1.05rem; margin: 18px 0 8px; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }}
  .verdict-box {{ border: 2px solid {bd}; background: {bg}; color: {fg}; border-radius: 8px; padding: 12px 16px; margin-bottom: 14px; }}
  .verdict-title {{ font-size: 1.15rem; font-weight: 700; margin-bottom: 4px; }}
  .cards {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 10px 0 14px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px 12px; background: #f8fafc; }}
  .card-label {{ font-size: 0.8rem; color: #475569; }}
  .card-val {{ font-size: 1.05rem; font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; margin-bottom: 12px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 8px; text-align: left; }}
  th {{ background: #f1f5f9; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr.flip-row {{ background: #fef9c3; }}
  .flip-badge {{ font-weight: 700; color: #991b1b; }}
  .method {{ font-size: 0.9rem; color: #334155; background: #f8fafc; border-left: 3px solid #64748b; padding: 8px 12px; margin: 10px 0; }}
  ul {{ margin: 6px 0; padding-left: 20px; font-size: 0.9rem; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.84em; word-break: break-all; }}
  @media print {{ body {{ margin: 8px; }} }}
</style>
</head>
<body>
  <h1>HarnessLab One-Page Report &middot; <code>{html.escape(str(prov['report_id']))}</code></h1>
  <div class="verdict-box">
    <div class="verdict-title">Verdict: {html.escape(verdict)}</div>
    <div>Observed delta (B &minus; A): <b>{_signed(summary['delta'])}</b> vs pre-registered bar &plusmn;{summary['bar']} &middot; {"floor-limited" if summary["floor_limited"] else "not floor-limited"}</div>
    <div>Flips &ge; {flip_bar}: {flip_text}</div>
  </div>

  <div class="cards">
    <div class="card">
      <div class="card-label">Arm A ({html.escape(prov['harness_a_name'])})</div>
      <div class="card-val">{a['passed']}/{a['measured']} passed/measured</div>
      <div class="card-label">{a['unmeasured']} unmeasured &middot; {a['not_attempted']} not attempted &middot; {a['total']} total</div>
    </div>
    <div class="card">
      <div class="card-label">Arm B ({html.escape(prov['harness_b_name'])})</div>
      <div class="card-val">{b['passed']}/{b['measured']} passed/measured</div>
      <div class="card-label">{b['unmeasured']} unmeasured &middot; {b['not_attempted']} not attempted &middot; {b['total']} total</div>
    </div>
    <div class="card">
      <div class="card-label">Delta (B &minus; A)</div>
      <div class="card-val">{_signed(summary['delta'])}</div>
      <div class="card-label">Bar: &plusmn;{summary['bar']} &middot; Flip bar: &ge; {flip_bar}</div>
    </div>
  </div>

  <div class="method"><b>Method:</b> {html.escape(summary['method_line'])}</div>

  <h2>Per-Task Results</h2>
  <table>
    <thead>
      <tr>
        <th>Task</th><th>A (pass/meas)</th><th>B (pass/meas)</th>
        <th>Delta (B&minus;A)</th><th>Flip</th><th>Flip &ge; {flip_bar}?</th>
        <th>A unmeas/NA</th><th>B unmeas/NA</th>
      </tr>
    </thead>
    <tbody>
      {"".join(task_rows_html)}
    </tbody>
  </table>

  <h2>Consequence (weighted verdict beside unweighted)</h2>
  <ul>
    <li><b>Allocation rule:</b> {html.escape(str(summary['consequence']['allocation_rule']))}</li>
    <li><b>Arm A:</b> weighted pass rate {html.escape(str(summary['consequence']['weighted']['a']['pass_rate']))}
      (weight total {html.escape(str(summary['consequence']['weighted']['a']['weight_total']))});
      unweighted {html.escape(str(summary['consequence']['unweighted']['a']['passed']))}/{html.escape(str(summary['consequence']['unweighted']['a']['measured']))}</li>
    <li><b>Arm B:</b> weighted pass rate {html.escape(str(summary['consequence']['weighted']['b']['pass_rate']))}
      (weight total {html.escape(str(summary['consequence']['weighted']['b']['weight_total']))});
      unweighted {html.escape(str(summary['consequence']['unweighted']['b']['passed']))}/{html.escape(str(summary['consequence']['unweighted']['b']['measured']))}</li>
    <li><b>Weighted delta (B - A):</b> {_signed(summary['consequence']['weighted']['delta'])}; 
      <b>unweighted delta:</b> {_signed(summary['consequence']['unweighted']['delta'])}</li>
    <li><b>Weighted verdict:</b> {html.escape(str(summary['consequence']['verdict_line']))}</li>
  </ul>

  <h2>Limits</h2>
  <ul>{limits_html}</ul>

  <h2>Provenance</h2>
  <table>
    <tbody>{prov_html}</tbody>
  </table>
</body>
</html>
"""


def generate_report(
    run_dir: str,
    *,
    bar: int = 6,
    flip_bar: int = 3,
    calibration: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    """Generate ``report.md`` and ``report.html`` inside the resolved comparison directory."""
    summary = build_one_page_report(run_dir, bar=bar, flip_bar=flip_bar, calibration=calibration)
    comp_dir = summary["comp_dir"]
    md_path = os.path.join(comp_dir, "report.md")
    html_path = os.path.join(comp_dir, "report.html")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_report_markdown(summary))
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(render_report_html(summary))
    return {
        "comp_dir": comp_dir,
        "md_path": md_path,
        "html_path": html_path,
        "verdict": summary["verdict"],
        "verdict_line": summary["verdict_headline"],
        "summary": summary,
    }
