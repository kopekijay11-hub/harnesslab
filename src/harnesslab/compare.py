"""Compare engine: runs harness A vs harness B on the same task set and
writes a JSON + Markdown comparison report. No statistical claims beyond
counts; no target pass count; the actual verdict is reported whatever it is.
"""

from __future__ import annotations

import math

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import ValidationError, load_harness, load_task_set
from .providers import OllamaProvider, OpenAICompatibleProvider, PreflightError
from .runner import RESULTS_DIR, _now_stamp, run_task


def _now_stamp_compare() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def _sha256_path(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _taskset_hash(taskset_dir: str) -> str:
    h = hashlib.sha256()
    for name in sorted(os.listdir(taskset_dir)):
        if not name.endswith(".json"):
            continue
        p = os.path.join(taskset_dir, name)
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update(_sha256_path(p).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _atomic_write_json(path: str, data: Any) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def _classify_flip(a_verdict: str, b_verdict: str) -> str:
    if a_verdict == b_verdict:
        return "none"
    if b_verdict == "PASS":
        return "fixed"
    if a_verdict == "PASS":
        return "broke"
    return "changed"


class _NotAttempted:
    verdict = "NOT_ATTEMPTED"
    reason = "not attempted: compare aborted after fail-fast threshold"
    stop_reason = None
    steps = 0
    seconds = 0.0
    final_answer = ""
    context_summary = ""
    tool_calls: list = []
    permission_events: list = []
    approval_events: list = []
    checks: list = []
    def __init__(self, task_id: str):
        self.task_id = task_id


def _stats(results):
    passed = sum(1 for r in results if getattr(r, "verdict", None) == "PASS")
    failed = sum(1 for r in results if getattr(r, "verdict", None) == "FAIL")
    unmeasured = sum(1 for r in results if getattr(r, "verdict", None) == "UNMEASURED")
    not_attempted = sum(1 for r in results if getattr(r, "verdict", None) == "NOT_ATTEMPTED")
    measured = passed + failed
    return {
        "passed": passed,
        "failed": failed,
        "unmeasured": unmeasured,
        "not_attempted": not_attempted,
        "measured": measured,
        "total": len(results),
        "pass_rate": f"{passed}/{measured}" if measured else "0/0",
        "steps": sum(getattr(r, "steps", 0) for r in results),
        "seconds": round(sum(getattr(r, "seconds", 0.0) for r in results), 6),
        "tool_calls": sum(len(getattr(r, "tool_calls", [])) for r in results),
        "permission_events": sum(len(getattr(r, "permission_events", [])) for r in results),
        "approval_events": sum(len(getattr(r, "approval_events", [])) for r in results),
    }


def _aggregate_verdict(passed: int, measured: int) -> str:
    if measured == 0:
        return "UNMEASURED"
    if passed == measured:
        return "PASS"
    if passed == 0:
        return "FAIL"
    return "MIXED"


def _task_stats(results) -> dict:
    return _stats(results)


def _make_provider(harness, temperature: float | None, timeout: float | None = None,
                    num_ctx: int | None = None):
    if harness.model.provider == "ollama":
        return OllamaProvider(harness.model.model_id, temperature=temperature,
                              expected_digest=getattr(harness.model, "expected_digest", None),
                              timeout=timeout if timeout is not None else (harness.model.timeout or 120.0),
                              num_ctx=num_ctx if num_ctx is not None else getattr(harness.model, "num_ctx", None))
    if harness.model.provider == "openai_compatible":
        return OpenAICompatibleProvider(harness.model.model_id,
                                        base_url=getattr(harness.model, "base_url", None),
                                        api_key_env=getattr(harness.model, "api_key_env", None),
                                        temperature=temperature,
                                        timeout=timeout if timeout is not None else (harness.model.timeout or 120.0),
                                        num_ctx=num_ctx if num_ctx is not None else getattr(harness.model, "num_ctx", None))
    return None


def _provenance_for(harness, provider, venue: str, session_id: str) -> dict[str, Any]:
    prov: dict[str, Any] = {
        "venue": venue,
        "session_id": session_id,
        "provider": harness.model.provider,
        "model_name": harness.model.model_id,
        "endpoint_host": None,
        "ollama_version": None,
        "model_digest_expected": getattr(harness.model, "expected_digest", None),
        "model_digest_actual": None,
        "digest_verified": "not-declared",
        "num_ctx": getattr(harness.model, "num_ctx", None),
    }
    if provider is not None and hasattr(provider, "host"):
        prov["endpoint_host"] = provider.host
    if provider is not None and hasattr(provider, "base_url"):
        prov["endpoint_host"] = provider.base_url
    if provider is not None and hasattr(provider, "api_key_env"):
        prov["api_key_env"] = provider.api_key_env  # env NAME only, never the value
    # default digest_verified logic
    if prov["model_digest_expected"] is None:
        prov["digest_verified"] = "not-declared"
    else:
        prov["digest_verified"] = False
    return prov


def _preflight_provider(harness, provider, provenance: dict[str, Any]) -> dict[str, Any]:
    if provider is None or not hasattr(provider, "preflight"):
        # scripted/no preflight: record explicit nulls with reason
        provenance = dict(provenance)
        if harness.model.provider == "scripted":
            provenance["digest_verified"] = "not-declared"
            provenance["model_digest_actual"] = None
            provenance["ollama_version"] = None
            provenance["endpoint_host"] = None
        return provenance
    info = provider.preflight()  # may raise PreflightError
    provenance = dict(provenance)
    provenance.update({k: info.get(k, provenance.get(k)) for k in [
        "endpoint_host", "ollama_version", "model_digest_actual", "model_digest_expected", "digest_verified", "model_name"
    ]})
    return provenance


def _is_provider_failure(r) -> bool:
    return (getattr(r, "verdict", None) == "UNMEASURED"
            and isinstance(getattr(r, "reason", ""), str)
            and r.reason.startswith("provider failed before checks exercised:"))


def _load_existing_trace(traces_dir: str, task_id: str, trial_index: int):
    # find trace file for task+trial
    if not os.path.isdir(traces_dir):
        return None
    for name in sorted(os.listdir(traces_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(traces_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                tr = json.load(fh)
        except Exception:
            continue
        if tr.get("task_id") == task_id and int(tr.get("trial", 0)) == int(trial_index):
            return tr
    return None


class _ResultFromTrace:
    def __init__(self, tr: dict[str, Any]):
        self.task_id = tr.get("task_id")
        self.verdict = tr.get("verdict")
        self.reason = tr.get("reason")
        self.stop_reason = tr.get("stop_reason")
        self.steps = tr.get("steps", 0)
        self.seconds = tr.get("seconds", 0.0)
        self.final_answer = tr.get("final_answer", "")
        self.context_summary = tr.get("context_summary", "")
        self.tool_calls = tr.get("tool_calls", [])
        self.permission_events = tr.get("permission_events", [])
        self.approval_events = tr.get("approval_events", [])
        self.checks = tr.get("checks", [])


def _run_unit(harness, task, run_dir: str, task_index: int, trial_index: int,
              seed, temperature, provider, provenance, key: str, completed: set,
              existing_trace) -> Any:
    """Run one (task, trial, arm) unit, using a cached trace when available.
    For ollama providers, a health check runs before the trial; an unhealthy
    provider yields a provider-failure UNMEASURED result without invoking the
    model, counted through the existing fail-fast accounting."""
    if key in completed:
        if existing_trace is not None:
            return _ResultFromTrace(existing_trace)
        # Completed-but-no-trace means the unit was recorded as NOT_ATTEMPTED
        # (abort placeholder). Resume must not re-roll measured/unmeasured trials;
        # only NOT_ATTEMPTED units are rerun, and they produce a real trace.
        return _NotAttempted(task.id)
    if provider is not None and hasattr(provider, "health_check") and not provider.health_check():
        from .loop import LoopResult
        result = LoopResult(
            task_id=task.id, verdict="UNMEASURED",
            reason="provider failed before checks exercised: provider unhealthy",
            stop_reason=None, steps=0, seconds=0.0,
            final_answer="", context_summary="",
            tool_calls=[], permission_events=[], approval_events=[], checks=[],
        )
        # Persist trace so aggregate/resume sees a real executed unit (not NOT_ATTEMPTED).
        trace_dir = os.path.join(run_dir, "traces")
        os.makedirs(trace_dir, exist_ok=True)
        trace = {
            "task_id": result.task_id,
            "verdict": result.verdict,
            "reason": result.reason,
            "stop_reason": result.stop_reason,
            "steps": result.steps,
            "seconds": round(result.seconds, 6),
            "provider_retries": getattr(provider, "_last_retries", 0),
            "final_answer": result.final_answer,
            "context_summary": result.context_summary,
            "tool_calls": result.tool_calls,
            "permission_events": result.permission_events,
            "approval_events": result.approval_events,
            "checks": result.checks,
            "temperature": temperature,
            "seed": seed,
            "trial": trial_index,
            "num_ctx": getattr(provider, "num_ctx", getattr(harness.model, "num_ctx", None)),
            "prompt": task.prompt,
            "setup_files": task.setup_files,
            "checks_declared": task.checks,
            "script": task.script,
            "required_tools": task.required_tools,
            "write_approvals": task.write_approvals,
            "harness": {"name": harness.name, "version": harness.version,
                        "model": f"{harness.model.provider}:{harness.model.model_id}"},
        }
        if provenance is not None:
            trace["provenance"] = provenance
        safe_name = "".join(c if c.isalnum() or c in "-._" else "_" for c in task.id)
        suffix = f"-trial{trial_index}" if trial_index else ""
        trace_path = os.path.join(trace_dir, f"{task_index:02d}-{safe_name}{suffix}.json")
        with open(trace_path, "w", encoding="utf-8") as fh:
            json.dump(trace, fh, indent=2)
        return result
    return run_task(harness, task, run_dir, task_index, trial_index=trial_index,
                    provider=provider, temperature=temperature, seed=seed,
                    provenance=provenance)


def _save_interleaved_checkpoint(state: dict, completed_a: set, completed_b: set,
                                 checkpoint_path: str) -> None:
    # Only real executed units (measured/unmeasured) are "completed". NOT_ATTEMPTED
    # units are intentionally absent so resume reruns them.
    state.setdefault("arms", {}).setdefault("a", {})["completed"] = sorted(completed_a)
    state.setdefault("arms", {}).setdefault("b", {})["completed"] = sorted(completed_b)
    _atomic_write_json(checkpoint_path, state)


def _run_interleaved(harness_a, harness_b, taskset_dir: str, dir_a: str, dir_b: str,
                     *, task_trials: dict[str, int], temperature, seed_base,
                     provider_a, provider_b, provenance_a: dict, provenance_b: dict,
                     fail_fast: int, checkpoint_path: str, state: dict) -> tuple[list, list, str | None]:
    """Run paired units in deterministic order: for each task index i, trial index j,
    run arm A then arm B before advancing. Each task gets task_trials[task.id] trials
    (proportional to consequence weight; preregistered and recorded in the report).
    Fail-fast counts consecutive provider failures across the interleaved stream.
    Checkpoint is saved after every unit."""
    tasks = load_task_set(taskset_dir)
    results_a: list = []
    results_b: list = []
    consecutive = 0
    aborted_reason: str | None = None
    completed_a = set(state.get("arms", {}).get("a", {}).get("completed", []))
    completed_b = set(state.get("arms", {}).get("b", {}).get("completed", []))
    for i, task in enumerate(tasks):
        n_trials = int(task_trials.get(task.id, 1))
        for j in range(n_trials):
            if aborted_reason is not None:
                # Not attempted: do NOT mark completed so a resume can run them.
                results_a.append(_NotAttempted(task.id))
                results_b.append(_NotAttempted(task.id))
                continue
            seed = seed_base + i * 100 + j if seed_base is not None else None
            key_a = f"{task.id}::{j}::a"
            key_b = f"{task.id}::{j}::b"
            tr_a = _load_existing_trace(os.path.join(dir_a, "traces"), task.id, j)
            tr_b = _load_existing_trace(os.path.join(dir_b, "traces"), task.id, j)
            # --- Arm A unit ---
            was_cached_a = key_a in completed_a and tr_a is not None
            r_a = _run_unit(harness_a, task, dir_a, i, j, seed, temperature,
                            provider_a, provenance_a, key_a, completed_a, tr_a)
            results_a.append(r_a)
            # Mark completed only when a real trace/result exists (measured or unmeasured).
            # NOT_ATTEMPTED is never marked completed.
            if getattr(r_a, "verdict", None) != "NOT_ATTEMPTED":
                completed_a.add(key_a)
            _save_interleaved_checkpoint(state, completed_a, completed_b, checkpoint_path)
            if not was_cached_a:
                if _is_provider_failure(r_a):
                    consecutive += 1
                else:
                    consecutive = 0
                if fail_fast and consecutive >= fail_fast:
                    aborted_reason = (
                        f"aborted after {consecutive} consecutive provider-failure UNMEASURED trials "
                        f"(fail_fast={fail_fast}); remaining trials marked NOT_ATTEMPTED")
                    # B for this pair was not attempted; do not mark completed.
                    results_b.append(_NotAttempted(task.id))
                    _save_interleaved_checkpoint(state, completed_a, completed_b, checkpoint_path)
                    continue
            # --- Arm B unit ---
            was_cached_b = key_b in completed_b and tr_b is not None
            r_b = _run_unit(harness_b, task, dir_b, i, j, seed, temperature,
                            provider_b, provenance_b, key_b, completed_b, tr_b)
            results_b.append(r_b)
            if getattr(r_b, "verdict", None) != "NOT_ATTEMPTED":
                completed_b.add(key_b)
            _save_interleaved_checkpoint(state, completed_a, completed_b, checkpoint_path)
            if not was_cached_b:
                if _is_provider_failure(r_b):
                    consecutive += 1
                else:
                    consecutive = 0
                if fail_fast and consecutive >= fail_fast:
                    aborted_reason = (
                        f"aborted after {consecutive} consecutive provider-failure UNMEASURED trials "
                        f"(fail_fast={fail_fast}); remaining trials marked NOT_ATTEMPTED")
    state.setdefault("arms", {}).setdefault("a", {})["completed"] = sorted(completed_a)
    state.setdefault("arms", {}).setdefault("b", {})["completed"] = sorted(completed_b)
    state.setdefault("arms", {}).setdefault("a", {})["aborted_reason"] = aborted_reason
    state.setdefault("arms", {}).setdefault("b", {})["aborted_reason"] = aborted_reason
    _atomic_write_json(checkpoint_path, state)
    return results_a, results_b, aborted_reason

MAX_ALLOCATED_TRIALS = 100000
MAX_TRIALS = 100000


def _round_half_up(value: float) -> int:
    """Round a non-negative value half-up (2.5 -> 3, not Python's banker's 2).

    The allocation rule is preregistered and must be deterministic and
    explicit; WO-019-F07 flagged the ambiguity of Python's round().
    """
    return int(math.floor(value + 0.5))


def _allocate_trials(base_trials: int, task_weights: dict[str, float]) -> tuple[dict[str, int], str]:
    """Preregistered proportional trial allocation: each task gets
    max(1, half-up(base_trials * consequence_weight)) trials. Uniform when all
    weights are 1.0 (backward compatible). Deterministic from base trials +
    weights, recorded in the report so the allocation is auditable. The result
    is capped at MAX_ALLOCATED_TRIALS so a large weight cannot request an
    unbounded number of trials (WO-020-F02).
    """
    if all(w == 1.0 for w in task_weights.values()):
        return {tid: base_trials for tid in task_weights}, (
            f"uniform {base_trials} trials/task (all consequence weights == 1.0)")
    allocation: dict[str, int] = {}
    capped: list[str] = []
    for tid, w in task_weights.items():
        n = max(1, _round_half_up(base_trials * w))
        if n > MAX_ALLOCATED_TRIALS:
            n = MAX_ALLOCATED_TRIALS
            capped.append(tid)
        allocation[tid] = n
    if capped:
        rule = (f"proportional capped at {MAX_ALLOCATED_TRIALS} trials/task for: "
                + ", ".join(capped))
    else:
        rule = (f"proportional: max(1, half-up({base_trials} * consequence_weight)) "
                "trials/task")
    return allocation, rule


def _weighted_pass_rate(results: list, task_weights: dict[str, float],
                        by_id: dict[str, list]) -> dict[str, Any]:
    """Weighted pass rate = sum(weight_i * pass_rate_i) / sum(weight_i) over
    measured tasks, reported beside the unweighted rate."""
    weight_total = 0.0
    passed_weighted = 0.0
    measured_weighted_tasks = 0
    for tid, weight in task_weights.items():
        rlist = by_id.get(tid, [])
        passed = sum(1 for r in rlist if r.verdict == "PASS")
        measured = sum(1 for r in rlist if r.verdict in ("PASS", "FAIL"))
        if measured == 0:
            continue
        rate = passed / measured
        weight_total += weight
        passed_weighted += weight * rate
        measured_weighted_tasks += 1
    rate = (passed_weighted / weight_total) if weight_total > 0 else 0.0
    return {
        "pass_rate": round(rate, 6),
        "passed_weighted": round(passed_weighted, 6),
        "weight_total": round(weight_total, 6),
        "measured_tasks": measured_weighted_tasks,
    }


DEFAULT_SEED_BASE = 20261227
# Sentinel so "not provided" can be distinguished from an explicit None/0.
UNSET = object()


def _resolve_seed_base(seed_base, scripted_only: bool):
    if seed_base is UNSET:
        # WO-020-F03: do not append the scripted per-trial suffix by default.
        # Explicit knobs (temperature/seed-base) still apply; real providers keep
        # the historical default seed base for reproducibility.
        return None if scripted_only else DEFAULT_SEED_BASE
    return seed_base


def compare(harness_a_path: str, harness_b_path: str, taskset_dir: str,
            trials: int = 1, temperature: float | None = None,
            seed_base: int | None | object = UNSET, *,
            fail_fast_consecutive_unmeasured: int = 3,
            timeout: float | None = None,
            resume_dir: str | None = None, venue: str = "local",
            session_id: str | None = None, num_ctx: int | None = None,
            run_label: str | None = None,
            output_dir: str | None = None,
            calibration: dict[str, Any] | None = None) -> str:
    if trials < 1:
        raise ValidationError("trials must be >= 1")
    if trials > MAX_TRIALS:
        raise ValidationError(f"trials must be <= {MAX_TRIALS}")
    harness_a = load_harness(harness_a_path)
    harness_b = load_harness(harness_b_path)
    seed_base = _resolve_seed_base(
        seed_base,
        harness_a.model.provider == "scripted" and harness_b.model.provider == "scripted",
    )

    provider_a = _make_provider(harness_a, temperature, timeout=timeout, num_ctx=num_ctx)
    provider_b = _make_provider(harness_b, temperature, timeout=timeout, num_ctx=num_ctx)
    session_id = session_id or str(uuid.uuid4())
    prov_a = _provenance_for(harness_a, provider_a, venue, session_id)
    prov_b = _provenance_for(harness_b, provider_b, venue, session_id)
    if num_ctx is not None:
        prov_a["num_ctx"] = num_ctx
        prov_b["num_ctx"] = num_ctx
    elif provider_a is not None and getattr(provider_a, "num_ctx", None) is not None:
        prov_a["num_ctx"] = provider_a.num_ctx
        prov_b["num_ctx"] = getattr(provider_b, "num_ctx", prov_a["num_ctx"])

    # Consequence weights + preregistered proportional trial allocation.
    tasks = load_task_set(taskset_dir)
    task_weights = {t.id: t.consequence_weight for t in tasks}
    task_trials, allocation_rule = _allocate_trials(trials, task_weights)

    # Preflight before any trial/output dir side effects beyond reading config.
    if provider_a is not None and hasattr(provider_a, "preflight"):
        prov_a = _preflight_provider(harness_a, provider_a, prov_a)
    if provider_b is not None and hasattr(provider_b, "preflight"):
        prov_b = _preflight_provider(harness_b, provider_b, prov_b)

    resume_identity = None
    if resume_dir:
        report_dir = resume_dir
        checkpoint_path = os.path.join(report_dir, "checkpoint.json")
        if not os.path.isfile(checkpoint_path):
            raise PreflightError(f"cannot resume: checkpoint.json not found in {resume_dir}")
        probe_marker = os.path.join(report_dir, "probe.marker")
        if os.path.exists(probe_marker):
            raise PreflightError(
                f"cannot resume: {resume_dir} is a probe run (probe.marker present); "
                f"probe results are excluded from study aggregate. Use a study run dir.")
        with open(checkpoint_path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
        # validate identity
        expected = state.get("identity", {})
        actual = {
            "harness_a_sha256": _sha256_path(harness_a_path),
            "harness_b_sha256": _sha256_path(harness_b_path),
            "taskset_hash": _taskset_hash(taskset_dir),
            "trials": trials,
            "temperature": temperature,
            "seed_base": seed_base,
        }
        for k, v in actual.items():
            if expected.get(k) != v:
                raise PreflightError(
                    f"cannot resume: checkpoint identity mismatch for {k} "
                    f"(checkpoint={expected.get(k)!r}, requested={v!r}); no trials attempted")
        resume_identity = expected
        # preserve original provenance/session
        prov_a = state.get("provenance", {}).get("a", prov_a)
        prov_b = state.get("provenance", {}).get("b", prov_b)
        session_id = prov_a.get("session_id", session_id)
    else:
        stamp = _now_stamp_compare()
        label = (run_label or "").strip().lower()
        suffix = f"-{label}" if label else "-compare"
        report_dir = output_dir if output_dir else os.path.join(RESULTS_DIR, f"{stamp}{suffix}")
        os.makedirs(report_dir, exist_ok=True)
        checkpoint_path = os.path.join(report_dir, "checkpoint.json")
        if label == "probe":
            with open(os.path.join(report_dir, "probe.marker"), "w", encoding="utf-8") as fh:
                fh.write("probe run: excluded from study aggregate\n")
        identity = {
            "harness_a_path": harness_a_path,
            "harness_b_path": harness_b_path,
            "harness_a_sha256": _sha256_path(harness_a_path),
            "harness_b_sha256": _sha256_path(harness_b_path),
            "taskset_dir": taskset_dir,
            "taskset_hash": _taskset_hash(taskset_dir),
            "trials": trials,
            "temperature": temperature,
            "seed_base": seed_base,
        }
        state = {
            "version": 1,
            "identity": identity,
            "provenance": {"a": prov_a, "b": prov_b},
            "arms": {"a": {"completed": []}, "b": {"completed": []}},
            "run_label": (run_label or "compare"),
        }
        _atomic_write_json(checkpoint_path, state)

    dir_a = os.path.join(report_dir, "a")
    dir_b = os.path.join(report_dir, "b")
    os.makedirs(dir_a, exist_ok=True)
    os.makedirs(dir_b, exist_ok=True)

    results_a, results_b, abort_reason = _run_interleaved(harness_a, harness_b, taskset_dir, dir_a, dir_b,
                                                          task_trials=task_trials, temperature=temperature,
                                                          seed_base=seed_base,
                                                          provider_a=provider_a, provider_b=provider_b,
                                                          provenance_a=prov_a, provenance_b=prov_b,
                                                          fail_fast=fail_fast_consecutive_unmeasured,
                                                          checkpoint_path=checkpoint_path, state=state)
    abort_a = abort_reason
    abort_b = None if not abort_reason else f"not attempted because compare aborted: {abort_reason}"

    report = _build_report(harness_a, harness_b, harness_a_path, harness_b_path,
                           taskset_dir, results_a, results_b, trials, temperature, seed_base,
                           prov_a, prov_b, abort_a, abort_b, report_dir=report_dir,
                           calibration=calibration,
                           task_weights=task_weights, task_trials=task_trials,
                           allocation_rule=allocation_rule)
    report["report_dir"] = report_dir
    _atomic_write_json(os.path.join(report_dir, "comparison.json"), report)
    _write_compare_md(report_dir, report, harness_a, harness_b, taskset_dir, trials, temperature, seed_base)
    state["completed"] = True
    state["aborted_a"] = abort_a
    state["aborted_b"] = abort_b
    _atomic_write_json(checkpoint_path, state)
    return report_dir


def _collect_results_from_traces(run_dir: str, tasks: list, task_trials: dict[str, int]) -> list:
    """Authoritative result list: one entry per (task, trial) in deterministic order.
    Uses trace file if present; otherwise NOT_ATTEMPTED. Each task contributes
    task_trials[task.id] trials (proportional to consequence weight)."""
    traces_dir = os.path.join(run_dir, "traces")
    out = []
    for task in tasks:
        n_trials = int(task_trials.get(task.id, 1))
        for j in range(n_trials):
            tr = _load_existing_trace(traces_dir, task.id, j)
            if tr is not None:
                out.append(_ResultFromTrace(tr))
            else:
                out.append(_NotAttempted(task.id))
    return out


def _build_report(harness_a, harness_b, harness_a_path, harness_b_path, taskset_dir,
                  results_a, results_b, trials, temperature, seed_base, prov_a, prov_b,
                  abort_a, abort_b, *, report_dir: str | None = None,
                  calibration: dict[str, Any] | None = None,
                  task_weights: dict[str, float] | None = None,
                  task_trials: dict[str, int] | None = None,
                  allocation_rule: str | None = None) -> dict[str, Any]:
    # Authoritative source: traces on disk when available (reconciles partial/abort runs).
    tasks = load_task_set(taskset_dir)
    if report_dir is not None:
        results_a = _collect_results_from_traces(os.path.join(report_dir, "a"), tasks, task_trials or {t.id: trials for t in tasks})
        results_b = _collect_results_from_traces(os.path.join(report_dir, "b"), tasks, task_trials or {t.id: trials for t in tasks})
    by_id_a: dict[str, list] = {}
    for r in results_a:
        by_id_a.setdefault(r.task_id, []).append(r)
    by_id_b: dict[str, list] = {}
    for r in results_b:
        by_id_b.setdefault(r.task_id, []).append(r)
    task_ids = [t.id for t in tasks]
    task_index = {tid: i for i, tid in enumerate(task_ids)}
    stats_a = _task_stats(results_a)
    stats_b = _task_stats(results_b)
    fixed = broke = 0
    task_rows = []
    for tid in task_ids:
        ra_list = by_id_a.get(tid, [])
        rb_list = by_id_b.get(tid, [])
        a_passed = sum(1 for r in ra_list if r.verdict == "PASS")
        b_passed = sum(1 for r in rb_list if r.verdict == "PASS")
        a_measured = sum(1 for r in ra_list if r.verdict in ("PASS", "FAIL"))
        b_measured = sum(1 for r in rb_list if r.verdict in ("PASS", "FAIL"))
        a_unmeasured = sum(1 for r in ra_list if r.verdict == "UNMEASURED")
        b_unmeasured = sum(1 for r in rb_list if r.verdict == "UNMEASURED")
        a_not_attempted = sum(1 for r in ra_list if r.verdict == "NOT_ATTEMPTED")
        b_not_attempted = sum(1 for r in rb_list if r.verdict == "NOT_ATTEMPTED")
        if b_passed > a_passed:
            flip = "fixed"; fixed += 1
        elif a_passed > b_passed:
            flip = "broke"; broke += 1
        else:
            flip = "none"
        task_rows.append({
            "task_id": tid,
            "consequence_weight": task_weights.get(tid, 1.0) if task_weights else 1.0,
            "allocated_trials": task_trials.get(tid, trials) if task_trials else trials,
            "a_verdict": _aggregate_verdict(a_passed, a_measured),
            "b_verdict": _aggregate_verdict(b_passed, b_measured),
            "a_passed": a_passed, "b_passed": b_passed,
            "a_measured": a_measured, "b_measured": b_measured,
            "a_unmeasured": a_unmeasured, "b_unmeasured": b_unmeasured,
            "a_not_attempted": a_not_attempted, "b_not_attempted": b_not_attempted,
            "flip": flip,
            "a_steps": sum(r.steps for r in ra_list),
            "b_steps": sum(r.steps for r in rb_list),
            "a_seconds": round(sum(r.seconds for r in ra_list), 6),
            "b_seconds": round(sum(r.seconds for r in rb_list), 6),
            "a_tool_calls": sum(len(r.tool_calls) for r in ra_list),
            "b_tool_calls": sum(len(r.tool_calls) for r in rb_list),
            "a_trials": [{"verdict": r.verdict, "steps": r.steps, "seconds": round(r.seconds, 6),
                          "tool_calls": len(getattr(r,'tool_calls',[])),
                          "seed": seed_base + task_index[tid] * 100 + j if seed_base is not None else None}
                         for j, r in enumerate(ra_list)],
            "b_trials": [{"verdict": r.verdict, "steps": r.steps, "seconds": round(r.seconds, 6),
                          "tool_calls": len(getattr(r,'tool_calls',[])),
                          "seed": seed_base + task_index[tid] * 100 + j if seed_base is not None else None}
                         for j, r in enumerate(rb_list)],
            "a_reason": ra_list[-1].reason if ra_list else None,
            "b_reason": rb_list[-1].reason if rb_list else None,
            "a_stop_reason": ra_list[-1].stop_reason if ra_list else None,
            "b_stop_reason": rb_list[-1].stop_reason if rb_list else None,
        })
    name_a = f"{harness_a.name} v{harness_a.version}"
    name_b = f"{harness_b.name} v{harness_b.version}"
    abort_reason = abort_a or abort_b
    # WO015-F07: fixed/broke are pass-count deltas across trials, not a
    # statistical significance or equivalence claim. Surface an explicit note
    # (and the A/A calibration FPR when calibration data is provided).
    fpr = None
    if isinstance(calibration, dict):
        agg = calibration.get("aggregate")
        if isinstance(agg, dict) and "fpr" in agg:
            fpr = agg["fpr"]
    stat_parts = ["fixed/broke are pass-count deltas across trials; "
                  "no statistical significance or equivalence claim."]
    if fpr is not None:
        stat_parts.insert(0, f"A/A calibration false-positive rate: {fpr}%.")
    statistical_note = " ".join(stat_parts)

    # Consequence-weighted verdict (beside unweighted).
    task_weights = task_weights or {t.id: 1.0 for t in tasks}
    weighted_a = _weighted_pass_rate(results_a, task_weights, by_id_a)
    weighted_b = _weighted_pass_rate(results_b, task_weights, by_id_b)
    w_delta = round(weighted_b["pass_rate"] - weighted_a["pass_rate"], 6)
    delta = stats_b["passed"] - stats_a["passed"]
    verdict_line = (
        f"{name_b} passed {stats_b['passed']}/{stats_b['measured']} measured "
        f"(weighted {weighted_b['pass_rate']}, unweighted {stats_b['passed']}/{stats_b['measured']}) "
        f"({stats_b['unmeasured']} unmeasured, {stats_b['not_attempted']} not attempted); "
        f"{name_a} passed {stats_a['passed']}/{stats_a['measured']} measured "
        f"(weighted {weighted_a['pass_rate']}, unweighted {stats_a['passed']}/{stats_a['measured']}) "
        f"({stats_a['unmeasured']} unmeasured, {stats_a['not_attempted']} not attempted). "
        f"{name_b} fixed {fixed} task(s), broke {broke} task(s). "
        f"{statistical_note}"
    )
    if abort_reason:
        verdict_line = f"ABORTED: {abort_reason} " + verdict_line

    consequence = {
        "allocation_rule": allocation_rule or f"uniform {trials} trials/task",
        "task_weights": {tid: task_weights.get(tid, 1.0) for tid in task_ids},
        "task_trials": {tid: (task_trials.get(tid, trials) if task_trials else trials) for tid in task_ids},
        "weighted": {
            "a": weighted_a,
            "b": weighted_b,
            "delta": w_delta,
        },
        "unweighted": {
            "a": {"pass_rate": (stats_a["passed"] / stats_a["measured"]) if stats_a["measured"] else 0.0,
                  "passed": stats_a["passed"], "measured": stats_a["measured"]},
            "b": {"pass_rate": (stats_b["passed"] / stats_b["measured"]) if stats_b["measured"] else 0.0,
                  "passed": stats_b["passed"], "measured": stats_b["measured"]},
            "delta": delta,
        },
    }

    return {
        "report_id": _now_stamp_compare(),
        "trials": trials,
        "temperature": temperature,
        "seed_base": seed_base,
        "seed_policy": "task index i, trial j -> seed_base + i*100 + j, identical in both arms",
        "harness_a": {"name": harness_a.name, "version": harness_a.version,
                      "model": f"{harness_a.model.provider}:{harness_a.model.model_id}",
                      "path": harness_a_path},
        "harness_b": {"name": harness_b.name, "version": harness_b.version,
                      "model": f"{harness_b.model.provider}:{harness_b.model.model_id}",
                      "path": harness_b_path},
        "taskset": taskset_dir,
        "verdict_line": verdict_line,
        "statistical_note": statistical_note,
        "a": stats_a,
        "b": stats_b,
        "fixed": fixed,
        "broke": broke,
        "aborted": bool(abort_reason),
        "abort_reason": abort_reason,
        "provenance": {"a": prov_a, "b": prov_b},
        "tasks": task_rows,
        "consequence": consequence,
    }


def _write_compare_md(report_dir: str, report: dict, harness_a, harness_b, taskset_dir, trials, temperature, seed_base) -> None:
    stats_a = report["a"]; stats_b = report["b"]
    name_a = f"{harness_a.name} v{harness_a.version}"
    name_b = f"{harness_b.name} v{harness_b.version}"
    lines = [
        f"# Comparison report: {report['report_id']}",
        "", report["verdict_line"], "",
        f"Harness A: {name_a} ({harness_a.model.provider}:{harness_a.model.model_id})",
        f"Harness B: {name_b} ({harness_b.model.provider}:{harness_b.model.model_id})",
        f"Task set: {taskset_dir}",
        f"Trials per task per arm: {trials}",
        f"Temperature: {temperature}",
        f"Seed base: {seed_base}",
        f"Aborted: {report.get('aborted')}",
        f"Abort reason: {report.get('abort_reason')}",
        "",
        "## Provenance",
        f"- A: {json.dumps(report.get('provenance',{}).get('a',{}))}",
        f"- B: {json.dumps(report.get('provenance',{}).get('b',{}))}",
        "",
        "| Measure | A | B |",
        "|---|---:|---:|",
        f"| Passed (measured) | {stats_a['passed']}/{stats_a['measured']} | {stats_b['passed']}/{stats_b['measured']} |",
        f"| Unmeasured (beside rate) | {stats_a['unmeasured']} | {stats_b['unmeasured']} |",
        f"| Not attempted (beside rate) | {stats_a['not_attempted']} | {stats_b['not_attempted']} |",
        f"| Failed (measured) | {stats_a['failed']}/{stats_a['measured']} | {stats_b['failed']}/{stats_b['measured']} |",
        f"| Fixed (B better) | - | {report['fixed']} |",
        f"| Broke (B worse) | - | {report['broke']} |",
        f"| Steps | {stats_a['steps']} | {stats_b['steps']} |",
        f"| Seconds | {stats_a['seconds']} | {stats_b['seconds']} |",
        f"| Tool calls | {stats_a['tool_calls']} | {stats_b['tool_calls']} |",
        "",
        "| Task | Weight | A trials | B trials | A passed/measured | B passed/measured | Flip | A unmeas | B unmeas | A not-att | B not-att |",
        "|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|",
    ]
    for row in report["tasks"]:
        lines.append(
            f"| {row['task_id']} | {row.get('consequence_weight', 1.0)} | {row.get('allocated_trials', trials)} | {row.get('allocated_trials', trials)} | "
            f"{row['a_passed']}/{row['a_measured']} | {row['b_passed']}/{row['b_measured']} | {row['flip']} | "
            f"{row.get('a_unmeasured',0)} | {row.get('b_unmeasured',0)} | {row.get('a_not_attempted',0)} | {row.get('b_not_attempted',0)} |"
        )
    lines.append("")
    cons = report.get("consequence") or {}
    w = cons.get("weighted", {})
    delta = stats_b["passed"] - stats_a["passed"]
    lines.extend([
        "## Consequence (weighted verdict beside unweighted)",
        f"- Allocation rule: {cons.get('allocation_rule', '')}",
        f"- Arm A weighted pass rate: {w.get('a',{}).get('pass_rate')} (weight_total {w.get('a',{}).get('weight_total')}); "
        f"unweighted {stats_a['passed']}/{stats_a['measured']}",
        f"- Arm B weighted pass rate: {w.get('b',{}).get('pass_rate')} (weight_total {w.get('b',{}).get('weight_total')}); "
        f"unweighted {stats_b['passed']}/{stats_b['measured']}",
        f"- Weighted delta (B - A): {w.get('delta')}; unweighted delta: {delta}",
        "",
    ])
    with open(os.path.join(report_dir, "comparison.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
