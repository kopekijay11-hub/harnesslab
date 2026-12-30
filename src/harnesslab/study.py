"""One-command study runner for HarnessLab (`harnesslab study`).

Orchestrates venue preflight, config validation, budget projection,
probe gating, digest amendment gating, interleaved paired study execution,
and verified artifact bundling (zip + SHA-256 + JSON report).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any, Callable

from .compare import compare
from .config import HarnessConfig, Task, ValidationError, load_harness, load_task
from .providers import OllamaProvider, PreflightError
from .runner import RESULTS_DIR, _now_stamp


class StudyError(Exception):
    """Raised when study orchestration or artifact verification fails."""


class VenuePreflightError(PreflightError):
    """Raised when venue preflight (GPU, Ollama binary, or serve health) fails."""


class DigestGateError(PreflightError):
    """Raised when model digest recording, amendment, or verification fails."""


class ProbeGateError(PreflightError):
    """Raised when the probe gate fails to produce measured verdicts on both arms."""


class ArtifactVerificationError(StudyError):
    """Raised when study artifacts (zip, SHA-256, or JSON report) fail verification."""


ZSTD_INSTALL_HINT = (
    "On Linux/Colab, install zstd before Ollama: "
    "apt-get update && apt-get install -y zstd && "
    "curl -fsSL https://ollama.com/install.sh | sh"
)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_taskset_checked(taskset_dir: str) -> list[tuple[str, Task]]:
    if not taskset_dir or not os.path.isdir(taskset_dir):
        raise StudyError(f"taskset directory does not exist: {taskset_dir!r}")
    names = sorted(n for n in os.listdir(taskset_dir) if n.endswith(".json"))
    if not names:
        raise StudyError(f"taskset directory is empty (no .json task files): {taskset_dir!r}")
    loaded: list[tuple[str, Task]] = []
    for name in names:
        path = os.path.join(taskset_dir, name)
        if os.path.getsize(path) == 0:
            raise ValidationError(f"task file is empty: {path!r}")
        loaded.append((path, load_task(path)))
    return loaded


def _validate_nonempty_config(path: str, label: str) -> HarnessConfig:
    if not path or not os.path.isfile(path):
        raise StudyError(f"{label} config file does not exist: {path!r}")
    if os.path.getsize(path) == 0:
        raise ValidationError(f"{label} config file is empty: {path!r}")
    return load_harness(path)


def check_venue_preflight(
    harness_a: HarnessConfig,
    harness_b: HarnessConfig,
    *,
    venue: str = "local",
    timeout: float | None = None,
    num_ctx: int | None = None,
    allow_no_gpu: bool = False,
    which_fn: Callable[[str], str | None] = shutil.which,
    cmd_runner: Callable[..., Any] = subprocess.run,
    provider_factory: Callable[..., Any] = OllamaProvider,
) -> dict[str, Any]:
    """Run venue preflight checks: GPU, Ollama binary absolute path, serve health."""
    uses_ollama = any(h.model.provider == "ollama" for h in (harness_a, harness_b))
    if not uses_ollama:
        return {
            "mode": "scripted",
            "venue": venue,
            "gpu": {"status": "skipped-scripted"},
            "ollama_binary": {"status": "skipped-scripted", "path": None},
            "serve_health": {"status": "skipped-scripted"},
            "arm_provenance": {"a": None, "b": None},
        }

    # 1. GPU check
    gpu_info: dict[str, Any] = {"status": "unknown", "detail": None}
    nvidia_smi = which_fn("nvidia-smi")
    if not nvidia_smi:
        if not allow_no_gpu:
            raise VenuePreflightError(
                "GPUPreflightError: 'nvidia-smi' not found on PATH; GPU required for study "
                "(pass --allow-no-gpu to override on CPU-only hosts)."
            )
        gpu_info = {"status": "skipped-no-gpu-allowed", "detail": "nvidia-smi not found"}
    else:
        try:
            proc = cmd_runner(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode != 0 or not (proc.stdout or "").strip():
                if not allow_no_gpu:
                    raise VenuePreflightError(
                        f"GPUPreflightError: nvidia-smi failed (rc={proc.returncode}): "
                        f"{(proc.stderr or '').strip() or 'no GPU output'}."
                    )
                gpu_info = {"status": "skipped-no-gpu-allowed", "detail": (proc.stderr or "").strip()}
            else:
                gpu_info = {"status": "ok", "detail": proc.stdout.strip().splitlines()[0]}
        except VenuePreflightError:
            raise
        except Exception as exc:  # noqa: BLE001
            if not allow_no_gpu:
                raise VenuePreflightError(f"GPUPreflightError: failed running nvidia-smi ({exc}).") from exc
            gpu_info = {"status": "skipped-no-gpu-allowed", "detail": str(exc)}

    # 2. Ollama binary absolute path check
    ollama_bin = os.environ.get("OLLAMA_BIN") or which_fn("ollama")
    if not ollama_bin:
        raise VenuePreflightError(
            f"OllamaBinaryError: 'ollama' binary not found on PATH. {ZSTD_INSTALL_HINT}"
        )
    ollama_abs = os.path.abspath(ollama_bin)
    if not os.path.isabs(ollama_bin) and not os.path.exists(ollama_abs):
        raise VenuePreflightError(
            f"OllamaBinaryError: resolved ollama path is not a valid absolute executable: {ollama_bin!r}. "
            f"{ZSTD_INSTALL_HINT}"
        )
    if not os.path.isfile(ollama_abs) or not os.access(ollama_abs, os.X_OK):
        raise VenuePreflightError(
            f"OllamaBinaryError: ollama binary at {ollama_abs!r} is missing or not executable. "
            f"{ZSTD_INSTALL_HINT}"
        )

    # 3. Ollama serve health & model preflight
    arm_prov: dict[str, Any] = {}
    for arm_key, harness in (("a", harness_a), ("b", harness_b)):
        if harness.model.provider != "ollama":
            arm_prov[arm_key] = None
            continue
        prov = provider_factory(
            harness.model.model_id,
            expected_digest=harness.model.expected_digest,
            timeout=timeout if timeout is not None else (harness.model.timeout or 120.0),
            num_ctx=num_ctx if num_ctx is not None else harness.model.num_ctx,
        )
        try:
            arm_prov[arm_key] = prov.preflight()
        except PreflightError as exc:
            raise VenuePreflightError(
                f"OllamaServeError: arm {arm_key.upper()} preflight failed ({exc}). "
                f"Ensure 'ollama serve' is running and model {harness.model.model_id!r} is pulled. "
                f"{ZSTD_INSTALL_HINT}"
            ) from exc

    return {
        "mode": "ollama",
        "venue": venue,
        "gpu": gpu_info,
        "ollama_binary": {"status": "ok", "path": ollama_abs},
        "serve_health": {"status": "ok"},
        "arm_provenance": arm_prov,
    }


def project_budget(
    harness_a: HarnessConfig,
    harness_b: HarnessConfig,
    num_tasks: int,
    trials: int,
    *,
    timeout: float | None = None,
    num_ctx: int | None = None,
) -> dict[str, Any]:
    """Compute a conservative budget projection before running trials."""
    study_trials = 2 * num_tasks * trials
    probe_trials = 2
    total_trials = study_trials + probe_trials
    max_steps = max(harness_a.budgets.max_steps, harness_b.budgets.max_steps)
    max_seconds = max(harness_a.budgets.max_seconds, harness_b.budgets.max_seconds)
    resolved_timeout = timeout if timeout is not None else (harness_a.model.timeout or harness_b.model.timeout or 120.0)
    resolved_ctx = num_ctx if num_ctx is not None else (harness_a.model.num_ctx or harness_b.model.num_ctx or 8192)
    worst_case_seconds = total_trials * max_seconds
    return {
        "tasks": num_tasks,
        "trials_per_task": trials,
        "arms": 2,
        "probe_trials": probe_trials,
        "study_trials": study_trials,
        "total_trials": total_trials,
        "max_steps_per_trial": max_steps,
        "max_seconds_per_trial": max_seconds,
        "timeout_per_call": resolved_timeout,
        "num_ctx": resolved_ctx,
        "worst_case_wall_seconds": worst_case_seconds,
        "worst_case_wall_minutes": round(worst_case_seconds / 60.0, 2),
    }


def _select_probe_task(tasks: list[tuple[str, Task]], probe_task_id: str | None) -> tuple[str, Task]:
    target = probe_task_id or "t01-file-read-answer"
    for path, task in tasks:
        if task.id == target:
            return path, task
    if probe_task_id is None:
        return tasks[0]
    available = [t.id for _, t in tasks]
    raise StudyError(f"probe task {probe_task_id!r} not found in taskset; available: {available}")


def _write_amended_config(src_path: str, dst_path: str, digest: str) -> None:
    with open(src_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data.get("model"), dict):
        raise DigestGateError(f"cannot amend digest in {src_path!r}: missing 'model' object")
    data["model"]["expected_digest"] = digest
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    with open(dst_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def _apply_digest_gate(
    harness_a_path: str,
    harness_b_path: str,
    harness_a: HarnessConfig,
    harness_b: HarnessConfig,
    venue_info: dict[str, Any],
    study_root: str,
    *,
    amend_in_place: bool = False,
) -> tuple[str, str, dict[str, Any]]:
    """Enforce digest record/amendment gate before study trials."""
    if venue_info.get("mode") != "ollama":
        return harness_a_path, harness_b_path, {
            "status": "skipped-scripted",
            "amended": False,
            "expected_digest_before": {"a": harness_a.model.expected_digest, "b": harness_b.model.expected_digest},
            "actual_digest": {"a": None, "b": None},
            "expected_digest_after": {"a": harness_a.model.expected_digest, "b": harness_b.model.expected_digest},
        }

    prov_a = (venue_info.get("arm_provenance") or {}).get("a") or {}
    prov_b = (venue_info.get("arm_provenance") or {}).get("b") or {}
    actual_a = prov_a.get("model_digest_actual")
    actual_b = prov_b.get("model_digest_actual")

    out_a = harness_a_path
    out_b = harness_b_path
    amended = False
    amended_dir = os.path.join(study_root, "amended-configs")
    os.makedirs(amended_dir, exist_ok=True)

    for arm_key, harness, src_path, actual in (
        ("a", harness_a, harness_a_path, actual_a),
        ("b", harness_b, harness_b_path, actual_b),
    ):
        if harness.model.provider != "ollama":
            continue
        if not actual or not str(actual).strip():
            raise DigestGateError(
                f"DigestGateError: arm {arm_key.upper()} did not report model_digest_actual; "
                f"cannot proceed without a recorded digest."
            )
        if harness.model.expected_digest is None:
            dst_path = os.path.join(amended_dir, f"arm-{arm_key}.json")
            _write_amended_config(src_path, dst_path, str(actual))
            # WO015-F02: amended configs are written to study_root/amended-configs
            # by default; the caller's original config is left untouched.
            out_path = dst_path
            if amend_in_place:
                # Non-destructive by default: back up the original before any
                # in-place overwrite, confirmed only by the explicit flag.
                backup_path = os.path.join(amended_dir, f"arm-{arm_key}.source.bak")
                if not os.path.exists(backup_path):
                    shutil.copy2(src_path, backup_path)
                _write_amended_config(src_path, src_path, str(actual))
                out_path = src_path
            if arm_key == "a":
                out_a = out_path
            else:
                out_b = out_path
            amended = True
        else:
            # WO015-F03: exact digest equality, not a prefix match.
            if str(actual) != str(harness.model.expected_digest):
                raise DigestGateError(
                    f"DigestGateError: arm {arm_key.upper()} digest mismatch: "
                    f"expected {harness.model.expected_digest!r}, actual {actual!r}."
                )

    return out_a, out_b, {
        "status": "amended" if amended else "verified",
        "amended": amended,
        "amended_in_place": amend_in_place,
        "expected_digest_before": {"a": harness_a.model.expected_digest, "b": harness_b.model.expected_digest},
        "actual_digest": {"a": actual_a, "b": actual_b},
        "expected_digest_after": {
            "a": actual_a if harness_a.model.expected_digest is None else harness_a.model.expected_digest,
            "b": actual_b if harness_b.model.expected_digest is None else harness_b.model.expected_digest,
        },
        "study_config_paths": {"a": out_a, "b": out_b},
    }


def verify_study_artifacts(zip_path: str, sha256_path: str, report_path: str) -> dict[str, Any]:
    """Fail-loud verification of study zip, SHA-256 file, and JSON report."""
    if not report_path or not os.path.isfile(report_path) or os.path.getsize(report_path) == 0:
        raise ArtifactVerificationError(f"missing or empty study report JSON: {report_path!r}")
    with open(report_path, "r", encoding="utf-8") as fh:
        report_data = json.load(fh)
    if not isinstance(report_data, dict) or not report_data:
        raise ArtifactVerificationError(f"study report JSON is empty or invalid: {report_path!r}")

    if not zip_path or not os.path.isfile(zip_path) or os.path.getsize(zip_path) == 0:
        raise ArtifactVerificationError(f"missing or empty study artifact zip: {zip_path!r}")

    if not sha256_path or not os.path.isfile(sha256_path) or os.path.getsize(sha256_path) == 0:
        raise ArtifactVerificationError(f"missing or empty study SHA-256 file: {sha256_path!r}")

    with open(sha256_path, "r", encoding="utf-8") as fh:
        hash_line = fh.read().strip()
    if not hash_line:
        raise ArtifactVerificationError(f"SHA-256 file has no content: {sha256_path!r}")
    recorded_hash = hash_line.split()[0].lower()
    actual_hash = _sha256_file(zip_path).lower()
    if recorded_hash != actual_hash:
        raise ArtifactVerificationError(
            f"SHA-256 mismatch for {zip_path!r}: recorded={recorded_hash}, actual={actual_hash}"
        )

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        if not names:
            raise ArtifactVerificationError(f"study artifact zip contains 0 files: {zip_path!r}")
        bad = zf.testzip()
        if bad is not None:
            raise ArtifactVerificationError(f"corrupt entry in study artifact zip: {bad!r}")

    return {"zip_sha256": actual_hash, "file_count": len(names)}


def _bundle_artifacts(study_root: str, report_path: str) -> tuple[str, str, int]:
    zip_path = os.path.join(study_root, "study-artifacts.zip")
    sha_path = os.path.join(study_root, "study-artifacts.zip.sha256")
    file_count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _dirnames, filenames in os.walk(study_root):
            for fname in sorted(filenames):
                full = os.path.join(dirpath, fname)
                if full in (zip_path, sha_path):
                    continue
                rel = os.path.relpath(full, study_root)
                zf.write(full, rel)
                file_count += 1
    if file_count == 0:
        raise ArtifactVerificationError(f"no files found to bundle in {study_root!r}")
    digest = _sha256_file(zip_path)
    with open(sha_path, "w", encoding="utf-8") as fh:
        fh.write(f"{digest}  study-artifacts.zip\n")
    verified = verify_study_artifacts(zip_path, sha_path, report_path)
    return zip_path, sha_path, verified["file_count"]


def run_study(
    harness_a_path: str,
    harness_b_path: str,
    taskset_dir: str,
    *,
    trials: int = 5,
    temperature: float | None = 0.7,
    seed_base: int = 20261229,
    fail_fast_consecutive_unmeasured: int = 3,
    timeout: float | None = None,
    num_ctx: int | None = 8192,
    venue: str = "local",
    session_id: str | None = None,
    output_dir: str | None = None,
    probe_task_id: str | None = None,
    allow_no_gpu: bool = False,
    amend_in_place: bool = False,
    which_fn: Callable[[str], str | None] = shutil.which,
    cmd_runner: Callable[..., Any] = subprocess.run,
    provider_factory: Callable[..., Any] = OllamaProvider,
) -> str:
    """Execute the full gated study in a single invocation and return study_root."""
    if trials < 1:
        raise ValidationError(f"trials must be >= 1, got {trials}")
    if num_ctx is not None and num_ctx < 1:
        raise ValidationError(f"num_ctx must be >= 1, got {num_ctx}")
    if timeout is not None and timeout <= 0:
        raise ValidationError(f"timeout must be > 0, got {timeout}")
    if fail_fast_consecutive_unmeasured < 1:
        raise ValidationError(f"fail_fast must be >= 1, got {fail_fast_consecutive_unmeasured}")

    harness_a = _validate_nonempty_config(harness_a_path, "harness A")
    harness_b = _validate_nonempty_config(harness_b_path, "harness B")
    tasks = _load_taskset_checked(taskset_dir)
    probe_task_path, probe_task = _select_probe_task(tasks, probe_task_id)

    budget = project_budget(
        harness_a, harness_b, len(tasks), trials,
        timeout=timeout, num_ctx=num_ctx,
    )
    print(
        f"budget projection: {budget['tasks']} tasks x {budget['trials_per_task']} trials x 2 arms "
        f"= {budget['study_trials']} study trials (+{budget['probe_trials']} probe = {budget['total_trials']} total), "
        f"max_steps={budget['max_steps_per_trial']}, timeout={budget['timeout_per_call']}s, "
        f"num_ctx={budget['num_ctx']}, worst-case wall={budget['worst_case_wall_minutes']} min"
    )

    venue_info = check_venue_preflight(
        harness_a, harness_b,
        venue=venue, timeout=timeout, num_ctx=num_ctx, allow_no_gpu=allow_no_gpu,
        which_fn=which_fn, cmd_runner=cmd_runner, provider_factory=provider_factory,
    )

    study_id = f"{_now_stamp()}-study"
    session_id = session_id or str(uuid.uuid4())
    study_root = output_dir if output_dir else os.path.join(RESULTS_DIR, study_id)
    os.makedirs(study_root, exist_ok=True)

    # Probe gate (separate label, excluded from study aggregate)
    probe_taskset_dir = os.path.join(study_root, "probe-taskset")
    os.makedirs(probe_taskset_dir, exist_ok=True)
    shutil.copy2(probe_task_path, os.path.join(probe_taskset_dir, os.path.basename(probe_task_path)))
    probe_dir = compare(
        harness_a_path, harness_b_path, probe_taskset_dir,
        trials=1, temperature=temperature, seed_base=seed_base,
        fail_fast_consecutive_unmeasured=fail_fast_consecutive_unmeasured,
        timeout=timeout, venue=venue, session_id=session_id,
        num_ctx=num_ctx, run_label="probe",
        output_dir=os.path.join(study_root, "probe"),
    )
    with open(os.path.join(probe_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        probe_cmp = json.load(fh)
    a_measured = probe_cmp.get("a", {}).get("measured", 0)
    b_measured = probe_cmp.get("b", {}).get("measured", 0)
    if probe_cmp.get("aborted") or a_measured < 1 or b_measured < 1:
        raise ProbeGateError(
            f"ProbeGateError: probe task {probe_task.id!r} failed gate "
            f"(aborted={probe_cmp.get('aborted')}, a_measured={a_measured}, b_measured={b_measured}). "
            f"Study aborted before any study trials."
        )

    # Digest record/amendment gate before study trials
    study_a_path, study_b_path, digest_gate = _apply_digest_gate(
        harness_a_path, harness_b_path, harness_a, harness_b, venue_info, study_root,
        amend_in_place=amend_in_place,
    )

    # Interleaved study
    study_dir = compare(
        study_a_path, study_b_path, taskset_dir,
        trials=trials, temperature=temperature, seed_base=seed_base,
        fail_fast_consecutive_unmeasured=fail_fast_consecutive_unmeasured,
        timeout=timeout, venue=venue, session_id=session_id,
        num_ctx=num_ctx, run_label="study",
        output_dir=os.path.join(study_root, "study"),
    )
    with open(os.path.join(study_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        study_cmp = json.load(fh)

    report_path = os.path.join(study_root, "study_report.json")
    report = {
        "study_id": os.path.basename(study_root),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "venue": venue,
        "session_id": session_id,
        "venue_preflight": venue_info,
        "budget_projection": budget,
        "probe": {
            "task_id": probe_task.id,
            "probe_dir": probe_dir,
            "a_measured": a_measured,
            "b_measured": b_measured,
            "gate_passed": True,
        },
        "digest_gate": digest_gate,
        "study": {
            "study_dir": study_dir,
            "aborted": study_cmp.get("aborted", False),
            "verdict_line": study_cmp.get("verdict_line"),
            "a": study_cmp.get("a"),
            "b": study_cmp.get("b"),
        },
        "artifacts": {},
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
        fh.write("\n")

    zip_path, sha_path, file_count = _bundle_artifacts(study_root, report_path)
    zip_sha = _sha256_file(zip_path)
    report["artifacts"] = {
        "zip_path": zip_path,
        "sha256_path": sha_path,
        "zip_sha256": zip_sha,
        "file_count": file_count,
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
        fh.write("\n")

    # Re-bundle and verify so zip includes final study_report.json with artifact metadata
    zip_path, sha_path, file_count = _bundle_artifacts(study_root, report_path)
    return study_root
