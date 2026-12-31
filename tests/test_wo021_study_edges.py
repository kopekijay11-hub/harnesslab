"""WO-021: study helper edge branches (taskset/config validation, probe selection,
digest gate, artifact verification, allow-no-gpu preflight). Hermetic.
"""

import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

import harnesslab.study as study_mod
from harnesslab.config import load_harness, parse_harness
from harnesslab.study import (
    ArtifactVerificationError,
    DigestGateError,
    ProbeGateError,
    StudyError,
    ValidationError,
    _apply_digest_gate,
    _load_taskset_checked,
    _select_probe_task,
    _validate_nonempty_config,
    check_venue_preflight,
    verify_study_artifacts,
)


def _task_json(task_id="t1"):
    return {
        "id": task_id, "prompt": "p", "setup_files": {},
        "checks": [{"type": "output_contains", "text": "done"}],
        "script": [{"type": "final", "answer": "done"}],
        "required_tools": [], "write_approvals": [],
    }


def _harness_json(name="h", provider="scripted", expected_digest=None, model_id="m"):
    h = {
        "name": name, "version": "1",
        "model": {"provider": provider, "model_id": model_id},
        "instructions": "i", "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": False,
                        "allow_network": False, "approval_before_write": False},
        "budgets": {"max_steps": 10, "max_seconds": 60}, "sensors": [],
    }
    if expected_digest is not None:
        h["model"]["expected_digest"] = expected_digest
    return h


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")
    return str(path)


def test_load_taskset_checked_edges(tmp_path):
    good = tmp_path / "tasks"
    good.mkdir()
    (good / "t1.json").write_text(json.dumps(_task_json()), encoding="utf-8")
    loaded = _load_taskset_checked(str(good))
    assert [task.id for _, task in loaded] == ["t1"]

    with pytest.raises(StudyError, match="does not exist"):
        _load_taskset_checked(str(tmp_path / "missing"))
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(StudyError, match="is empty"):
        _load_taskset_checked(str(empty))
    blank = tmp_path / "blank"
    blank.mkdir()
    (blank / "t1.json").write_text("", encoding="utf-8")
    with pytest.raises(ValidationError, match="task file is empty"):
        _load_taskset_checked(str(blank))


def test_validate_nonempty_config_edges(tmp_path):
    good = _write(tmp_path / "h.json", _harness_json())
    assert _validate_nonempty_config(good, "harness A").name == "h"
    with pytest.raises(StudyError, match="does not exist"):
        _validate_nonempty_config(str(tmp_path / "missing.json"), "harness A")
    blank = tmp_path / "blank.json"
    blank.write_text("", encoding="utf-8")
    with pytest.raises(ValidationError, match="is empty"):
        _validate_nonempty_config(str(blank), "harness A")


def test_select_probe_task_edges(tmp_path):
    good = tmp_path / "tasks"
    good.mkdir()
    (good / "t1.json").write_text(json.dumps(_task_json("t1")), encoding="utf-8")
    (good / "t2.json").write_text(json.dumps(_task_json("t2")), encoding="utf-8")
    loaded = _load_taskset_checked(str(good))
    _path, task = _select_probe_task(loaded, None)
    assert task.id == "t1"
    _path, task = _select_probe_task(loaded, "t2")
    assert task.id == "t2"
    with pytest.raises(StudyError, match="probe task 'nope' not found"):
        _select_probe_task(loaded, "nope")


def _ollama_pair(tmp_path, expected_a=None, expected_b=None):
    a = _write(tmp_path / "a.json", _harness_json("A", "ollama", expected_a))
    b = _write(tmp_path / "b.json", _harness_json("B", "ollama", expected_b))
    return load_harness(a), load_harness(b), a, b


def _venue(prov_a=None, prov_b=None):
    return {"mode": "ollama", "arm_provenance": {"a": prov_a or {},
                                                 "b": prov_b or {}}}


def test_apply_digest_gate_edges(tmp_path):
    ha, hb, a_path, b_path = _ollama_pair(tmp_path)
    # Scripted mode skips the gate.
    out_a, out_b, info = _apply_digest_gate(a_path, b_path, ha, hb,
                                            {"mode": "scripted"}, str(tmp_path / "study"))
    assert (out_a, out_b) == (a_path, b_path)
    assert info["status"] == "skipped-scripted"

    # Missing actual digest is a hard gate failure.
    with pytest.raises(DigestGateError, match="did not report model_digest_actual"):
        _apply_digest_gate(a_path, b_path, ha, hb, _venue(), str(tmp_path / "study"))

    # Expected vs actual mismatch is a hard gate failure.
    ha2, hb2, _, _ = _ollama_pair(tmp_path / "mismatch", "expected-a", "expected-b")
    with pytest.raises(DigestGateError, match="digest mismatch"):
        _apply_digest_gate(a_path, b_path, ha2, hb2, _venue({"model_digest_actual": "actual-a"},
                                                           {"model_digest_actual": "actual-b"}),
                          str(tmp_path / "study"))

    # Missing expected digest is amended into the study root (non-destructive).
    ha3, hb3, a3, b3 = _ollama_pair(tmp_path / "none")
    out_a, out_b, info = _apply_digest_gate(a3, b3, ha3, hb3, _venue(
        {"model_digest_actual": "digest-a"}, {"model_digest_actual": "digest-b"}),
        str(tmp_path / "study"))
    assert info["status"] == "amended" and info["amended"] is True
    assert out_a != a3 and out_b != b3
    amended = json.load(open(out_a, encoding="utf-8"))
    assert amended["model"]["expected_digest"] == "digest-a"

    # amend_in_place backs up and overwrites the source.
    ha4, hb4, a4, b4 = _ollama_pair(tmp_path / "inplace")
    out_a, out_b, info = _apply_digest_gate(
        a4, b4, ha4, hb4, _venue({"model_digest_actual": "digest-a"},
                                {"model_digest_actual": "digest-b"}),
        str(tmp_path / "study-inplace"), amend_in_place=True)
    assert info["amended_in_place"] is True
    assert json.load(open(a4, encoding="utf-8"))["model"]["expected_digest"] == "digest-a"
    assert os.path.exists(os.path.join(tmp_path / "study-inplace", "amended-configs",
                                      "arm-a.source.bak"))


def _zip_with_sha(root, names=("a.txt",)):
    zip_path = root / "study-artifacts.zip"
    sha_path = root / "study-artifacts.zip.sha256"
    report_path = root / "report.json"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name in names:
            zf.writestr(name, "payload")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_path.write_text(f"{digest}  study-artifacts.zip\n", encoding="utf-8")
    report_path.write_text(json.dumps({"ok": True}), encoding="utf-8")
    return str(zip_path), str(sha_path), str(report_path)


def test_verify_study_artifacts_edges(tmp_path):
    zip_path, sha_path, report_path = (Path(p) for p in _zip_with_sha(tmp_path))
    verified = verify_study_artifacts(zip_path, sha_path, report_path)
    assert verified["file_count"] == 1
    assert verified["zip_sha256"] == hashlib.sha256(open(zip_path, "rb").read()).hexdigest()

    with pytest.raises(ArtifactVerificationError, match="missing or empty study report"):
        verify_study_artifacts(zip_path, sha_path, str(tmp_path / "missing.json"))
    (tmp_path / "empty-report.json").write_text("", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="missing or empty study report"):
        verify_study_artifacts(zip_path, sha_path, str(tmp_path / "empty-report.json"))
    (tmp_path / "empty-report.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="empty or invalid"):
        verify_study_artifacts(zip_path, sha_path, str(tmp_path / "empty-report.json"))

    with pytest.raises(ArtifactVerificationError, match="missing or empty study artifact zip"):
        verify_study_artifacts(str(tmp_path / "missing.zip"), sha_path, report_path)
    with pytest.raises(ArtifactVerificationError, match="missing or empty study SHA-256"):
        verify_study_artifacts(zip_path, str(tmp_path / "missing.sha256"), report_path)
    sha_path.write_text("0" * 64 + "  study-artifacts.zip\n", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="SHA-256 mismatch"):
        verify_study_artifacts(zip_path, sha_path, report_path)

    # Corrupt entry detected via testzip().
    sha_path.write_text(
        hashlib.sha256(open(zip_path, "rb").read()).hexdigest() + "  study-artifacts.zip\n",
        encoding="utf-8")
    import zipfile as _zipfile
    original_testzip = _zipfile.ZipFile.testzip
    try:
        _zipfile.ZipFile.testzip = lambda self: "bad.txt"
        with pytest.raises(ArtifactVerificationError, match="corrupt entry"):
            verify_study_artifacts(zip_path, sha_path, report_path)
    finally:
        _zipfile.ZipFile.testzip = original_testzip


def test_venue_preflight_allow_no_gpu(tmp_path):
    a, b = _harness_json("A", "ollama"), _harness_json("B", "ollama")
    from harnesslab.config import load_harness
    ha, hb = load_harness(_write(tmp_path / "a.json", a)), load_harness(_write(tmp_path / "b.json", b))
    fake_ollama = tmp_path / "ollama"
    fake_ollama.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_ollama.chmod(0o755)

    class FakeProv:
        def __init__(self, *args, **kwargs):
            pass
        def preflight(self):
            return {"model_digest_actual": "digest"}

    info = check_venue_preflight(
        ha, hb, which_fn=lambda cmd: None if cmd == "nvidia-smi" else str(fake_ollama),
        allow_no_gpu=True, provider_factory=lambda *args, **kwargs: FakeProv())
    assert info["mode"] == "ollama"
    assert info["gpu"]["status"] == "skipped-no-gpu-allowed"
    assert info["arm_provenance"]["a"]["model_digest_actual"] == "digest"
    assert info["arm_provenance"]["b"]["model_digest_actual"] == "digest"

    # Without the override the same missing GPU fails loudly.
    with pytest.raises(Exception, match="GPUPreflightError"):
        check_venue_preflight(
            ha, hb, which_fn=lambda cmd: None if cmd == "nvidia-smi" else str(fake_ollama),
            provider_factory=lambda *args, **kwargs: FakeProv())
