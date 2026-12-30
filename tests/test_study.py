import hashlib
import http.server
import json
import os
import socket
import threading
import zipfile
from types import SimpleNamespace

import pytest

from harnesslab.cli import main as cli_main
from harnesslab.config import ValidationError, parse_harness
from harnesslab.providers import OllamaProvider
from harnesslab.study import (
    ArtifactVerificationError,
    ProbeGateError,
    StudyError,
    VenuePreflightError,
    check_venue_preflight,
    run_study,
    verify_study_artifacts,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_fake_ollama(digest: str = "sha256:deadbeef1234", *, fail_chat: bool = False):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/api/version":
                body = json.dumps({"version": "0.6.0-fake"}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/tags":
                body = json.dumps({
                    "models": [{"name": "qwen3:14b", "digest": digest}]
                }).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if fail_chat:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"fake error")
                return
            if self.path == "/api/chat":
                body = json.dumps({
                    "message": {"role": "assistant", "content": json.dumps({"type": "final", "answer": "ok"})}
                }).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def _make_ollama_configs(tmp_path, expected_digest=None):
    base = {
        "version": "1.0.0",
        "model": {
            "provider": "ollama",
            "model_id": "qwen3:14b",
            "expected_digest": expected_digest,
            "num_ctx": 8192,
            "timeout": 10,
        },
        "tools_allowed": ["read_file"],
        "permissions": {"sandbox_only": True, "allow_write": True, "allow_network": False, "approval_before_write": True},
        "budgets": {"max_steps": 3, "max_seconds": 30},
        "sensors": [],
    }
    a = {**base, "name": "arm-a", "instructions": "bare"}
    b = {**base, "name": "arm-b", "instructions": "guarded"}
    pa = tmp_path / "arm-a.json"
    pb = tmp_path / "arm-b.json"
    pa.write_text(json.dumps(a), encoding="utf-8")
    pb.write_text(json.dumps(b), encoding="utf-8")
    return str(pa), str(pb)


def _make_fake_taskset(tmp_path):
    tdir = tmp_path / "tasks"
    tdir.mkdir()
    t1 = {
        "id": "t01-file-read-answer",
        "prompt": "Reply ok",
        "setup_files": {},
        "checks": [{"type": "output_contains", "text": "ok"}],
        "script": [{"type": "final", "answer": "ok"}],
        "required_tools": [],
        "write_approvals": [],
    }
    t2 = {
        "id": "t02-second",
        "prompt": "Reply ok",
        "setup_files": {},
        "checks": [{"type": "output_contains", "text": "ok"}],
        "script": [{"type": "final", "answer": "ok"}],
        "required_tools": [],
        "write_approvals": [],
    }
    (tdir / "t01-file-read-answer.json").write_text(json.dumps(t1), encoding="utf-8")
    (tdir / "t02-second.json").write_text(json.dumps(t2), encoding="utf-8")
    return str(tdir)


def _fake_exec(tmp_path, name: str) -> str:
    p = tmp_path / name
    p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    p.chmod(0o755)
    return str(p)


def test_schema_validation_names_allowed_keys_and_example():
    with pytest.raises(ValidationError) as exc_info:
        parse_harness({
            "name": "x",
            "version": "1.0.0",
            "model": {"provider": "scripted", "model_id": "s", "bogus": 1},
            "instructions": "hi",
        })
    msg = str(exc_info.value)
    assert "allowed keys:" in msg
    assert "example:" in msg


def test_venue_preflight_gpu_missing_fails_named(tmp_path):
    pa, pb = _make_ollama_configs(tmp_path)
    from harnesslab.config import load_harness
    ha, hb = load_harness(pa), load_harness(pb)
    with pytest.raises(VenuePreflightError, match="GPUPreflightError"):
        check_venue_preflight(ha, hb, which_fn=lambda _: None)


def test_venue_preflight_ollama_missing_includes_zstd_hint(tmp_path):
    pa, pb = _make_ollama_configs(tmp_path)
    from harnesslab.config import load_harness
    ha, hb = load_harness(pa), load_harness(pb)
    fake_smi = _fake_exec(tmp_path, "nvidia-smi")

    def which(cmd):
        return fake_smi if cmd == "nvidia-smi" else None

    with pytest.raises(VenuePreflightError) as exc_info:
        check_venue_preflight(
            ha, hb,
            which_fn=which,
            cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
        )
    msg = str(exc_info.value)
    assert "OllamaBinaryError" in msg
    assert "zstd" in msg


def test_venue_preflight_dead_endpoint_fails_named_with_zstd_hint(tmp_path):
    pa, pb = _make_ollama_configs(tmp_path)
    from harnesslab.config import load_harness
    ha, hb = load_harness(pa), load_harness(pb)
    fake_smi = _fake_exec(tmp_path, "nvidia-smi")
    fake_ollama = _fake_exec(tmp_path, "ollama")
    dead_host = f"http://127.0.0.1:{_free_port()}"

    def which(cmd):
        return {"nvidia-smi": fake_smi, "ollama": fake_ollama}.get(cmd)

    with pytest.raises(VenuePreflightError) as exc_info:
        check_venue_preflight(
            ha, hb,
            which_fn=which,
            cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
            provider_factory=lambda mid, **kw: OllamaProvider(mid, host=dead_host, **kw),
        )
    msg = str(exc_info.value)
    assert "OllamaServeError" in msg
    assert "zstd" in msg


def test_study_scripted_end_to_end_and_budget_and_artifacts(tmp_path, capsys):
    out_dir = str(tmp_path / "study-out")
    rc = cli_main([
        "study",
        "examples/bare.json",
        "examples/guarded.json",
        "tasks/starter",
        "--trials", "1",
        "--output-dir", out_dir,
    ])
    assert rc == 0
    captured = capsys.readouterr().out
    assert "budget projection:" in captured
    assert "12 tasks x 1 trials x 2 arms = 24 study trials" in captured

    assert os.path.isfile(os.path.join(out_dir, "probe", "probe.marker"))
    report_path = os.path.join(out_dir, "study_report.json")
    zip_path = os.path.join(out_dir, "study-artifacts.zip")
    sha_path = os.path.join(out_dir, "study-artifacts.zip.sha256")
    verified = verify_study_artifacts(zip_path, sha_path, report_path)
    assert verified["file_count"] > 0

    report = json.loads(open(report_path, encoding="utf-8").read())
    assert report["probe"]["gate_passed"] is True
    assert report["study"]["a"]["passed"] == 12
    assert report["study"]["b"]["passed"] == 12


def test_study_fake_ollama_all_gates_and_digest_amendment(tmp_path, monkeypatch):
    srv = _start_fake_ollama(digest="sha256:cafe12345678")
    try:
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        monkeypatch.setenv("OLLAMA_HOST", host)
        pa, pb = _make_ollama_configs(tmp_path, expected_digest=None)
        tdir = _make_fake_taskset(tmp_path)
        fake_smi = _fake_exec(tmp_path, "nvidia-smi")
        fake_ollama = _fake_exec(tmp_path, "ollama")
        out_dir = str(tmp_path / "ollama-study")

        study_root = run_study(
            pa, pb, tdir,
            trials=1, timeout=5.0, num_ctx=8192, venue="colab-fake", output_dir=out_dir,
            which_fn=lambda c: {"nvidia-smi": fake_smi, "ollama": fake_ollama}.get(c),
            cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
        )
        report = json.loads(open(os.path.join(study_root, "study_report.json"), encoding="utf-8").read())
        assert report["digest_gate"]["amended"] is True
        assert report["digest_gate"]["expected_digest_after"]["a"] == "sha256:cafe12345678"
        amended_a = json.loads(open(os.path.join(study_root, "amended-configs", "arm-a.json"), encoding="utf-8").read())
        assert amended_a["model"]["expected_digest"] == "sha256:cafe12345678"
        assert report["probe"]["gate_passed"] is True
        assert report["study"]["a"]["measured"] == 2
        assert report["study"]["b"]["measured"] == 2
    finally:
        srv.shutdown()


def test_study_amend_default_leaves_original_untouched(tmp_path, monkeypatch):
    # WO015-F02: amended configs go to study_root/amended-configs by default;
    # the caller's original config is left untouched.
    srv = _start_fake_ollama(digest="sha256:cafe12345678")
    try:
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        monkeypatch.setenv("OLLAMA_HOST", host)
        pa, pb = _make_ollama_configs(tmp_path, expected_digest=None)
        tdir = _make_fake_taskset(tmp_path)
        fake_smi = _fake_exec(tmp_path, "nvidia-smi")
        fake_ollama = _fake_exec(tmp_path, "ollama")
        out_dir = str(tmp_path / "ollama-study-default")
        study_root = run_study(
            pa, pb, tdir,
            trials=1, timeout=5.0, num_ctx=8192, venue="colab-fake", output_dir=out_dir,
            which_fn=lambda c: {"nvidia-smi": fake_smi, "ollama": fake_ollama}.get(c),
            cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
        )
        # original config still has no expected_digest (not overwritten)
        assert json.loads(open(pa, encoding="utf-8").read())["model"]["expected_digest"] is None
        # amended copy written with the recorded digest
        amended_a = json.loads(open(os.path.join(study_root, "amended-configs", "arm-a.json"), encoding="utf-8").read())
        assert amended_a["model"]["expected_digest"] == "sha256:cafe12345678"
    finally:
        srv.shutdown()


def test_study_amend_in_place_backs_up_and_overwrites(tmp_path, monkeypatch):
    # WO015-F02: --amend-in-place overwrites the original only after backing it up.
    srv = _start_fake_ollama(digest="sha256:cafe12345678")
    try:
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        monkeypatch.setenv("OLLAMA_HOST", host)
        pa, pb = _make_ollama_configs(tmp_path, expected_digest=None)
        tdir = _make_fake_taskset(tmp_path)
        fake_smi = _fake_exec(tmp_path, "nvidia-smi")
        fake_ollama = _fake_exec(tmp_path, "ollama")
        out_dir = str(tmp_path / "ollama-study-inplace")
        study_root = run_study(
            pa, pb, tdir,
            trials=1, timeout=5.0, num_ctx=8192, venue="colab-fake", output_dir=out_dir,
            which_fn=lambda c: {"nvidia-smi": fake_smi, "ollama": fake_ollama}.get(c),
            cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
            amend_in_place=True,
        )
        # original config overwritten with the recorded digest
        assert json.loads(open(pa, encoding="utf-8").read())["model"]["expected_digest"] == "sha256:cafe12345678"
        # backup of the original was kept
        assert os.path.isfile(os.path.join(study_root, "amended-configs", "arm-a.source.bak"))
    finally:
        srv.shutdown()


def test_study_probe_gate_aborts_when_probe_unmeasured(tmp_path, monkeypatch):
    srv = _start_fake_ollama(fail_chat=True)
    try:
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        monkeypatch.setenv("OLLAMA_HOST", host)
        pa, pb = _make_ollama_configs(tmp_path, expected_digest=None)
        tdir = _make_fake_taskset(tmp_path)
        fake_smi = _fake_exec(tmp_path, "nvidia-smi")
        fake_ollama = _fake_exec(tmp_path, "ollama")
        out_dir = str(tmp_path / "probe-fail")

        with pytest.raises(ProbeGateError, match="ProbeGateError"):
            run_study(
                pa, pb, tdir,
                trials=1, timeout=5.0, output_dir=out_dir,
                which_fn=lambda c: {"nvidia-smi": fake_smi, "ollama": fake_ollama}.get(c),
                cmd_runner=lambda *a, **kw: SimpleNamespace(returncode=0, stdout="Tesla T4, 15360 MiB\n", stderr=""),
            )
        assert not os.path.exists(os.path.join(out_dir, "study"))
    finally:
        srv.shutdown()


def test_fail_loud_missing_zip_hash_and_empty_inputs(tmp_path):
    empty_dir = tmp_path / "empty_tasks"
    empty_dir.mkdir()
    with pytest.raises(StudyError, match="empty"):
        run_study("examples/bare.json", "examples/guarded.json", str(empty_dir))

    empty_cfg = tmp_path / "empty.json"
    empty_cfg.write_text("", encoding="utf-8")
    with pytest.raises(ValidationError, match="empty"):
        run_study(str(empty_cfg), "examples/guarded.json", "tasks/starter")

    rep = tmp_path / "study_report.json"
    rep.write_text('{"ok": true}', encoding="utf-8")
    z = tmp_path / "study-artifacts.zip"
    s = tmp_path / "study-artifacts.zip.sha256"
    with pytest.raises(ArtifactVerificationError, match="missing or empty study artifact zip"):
        verify_study_artifacts(str(z), str(s), str(rep))

    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.txt", "hello")
    with pytest.raises(ArtifactVerificationError, match="missing or empty study SHA-256"):
        verify_study_artifacts(str(z), str(s), str(rep))

    s.write_text("0" * 64 + "  study-artifacts.zip\n", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="SHA-256 mismatch"):
        verify_study_artifacts(str(z), str(s), str(rep))

    real_hash = hashlib.sha256(z.read_bytes()).hexdigest()
    s.write_text(f"{real_hash}  study-artifacts.zip\n", encoding="utf-8")
    assert verify_study_artifacts(str(z), str(s), str(rep))["zip_sha256"] == real_hash
