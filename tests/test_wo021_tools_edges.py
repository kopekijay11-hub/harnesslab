"""WO-021: tools edge branches (calculator errors, bwrap runner OSError/timeout,
LD_LIBRARY_PATH binding, file-tool refusals, python3 validation). Hermetic.
"""

import os
import subprocess

import pytest

import harnesslab.tools as tools_mod
from harnesslab.sandbox import Sandbox
from harnesslab.tools import calculator, list_dir, read_file, run_command, write_file


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(str(tmp_path))


def test_calculator_errors_and_functions(sandbox):
    ok = calculator("abs(-2) + max(1, 3) * 2")
    assert ok.ok and ok.output == "8"
    assert calculator("1/0").ok is False and "calculation error" in calculator("1/0").error
    assert calculator("__import__('os')").ok is False
    assert "unsupported function call" in calculator("__import__('os')").error
    assert calculator("f(1)").ok is False and "unsupported function call" in calculator("f(1)").error
    assert calculator("abs(x=-1)").ok is False
    assert "keyword arguments not supported" in calculator("abs(x=-1)").error
    assert calculator("'text'").ok is False and "unsupported constant" in calculator("'text'").error
    assert calculator("1 if True else 2").ok is False
    assert "unsupported expression" in calculator("1 if True else 2").error
    assert calculator("(").ok is False and "invalid expression" in calculator("(").error


def test_run_confined_oserror_and_output_mapping(sandbox, monkeypatch):
    def ok_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="out", stderr="err")
    monkeypatch.setattr(tools_mod.subprocess, "run", ok_run)
    result = run_command(sandbox, ["echo", "hi"], timeout=5.0)
    assert result.ok and result.output == "out\nerr" and result.sandbox == "bwrap"

    def fail_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 3, stdout="partial", stderr="bad")
    monkeypatch.setattr(tools_mod.subprocess, "run", fail_run)
    result = run_command(sandbox, ["echo", "hi"], timeout=5.0)
    assert result.ok is False and result.output == "partial\nbad"
    assert result.error == "exit code 3" and result.sandbox == "bwrap"

    def oserror(cmd, **kwargs):
        raise OSError("bwrap exploded")
    monkeypatch.setattr(tools_mod.subprocess, "run", oserror)
    result = run_command(sandbox, ["echo", "hi"], timeout=5.0)
    assert result.ok is False and "bwrap exploded" in result.error
    assert result.sandbox == "bwrap"

    class Timeout(subprocess.TimeoutExpired):
        def __init__(self):
            super().__init__("cmd", 1)
            self.stdout = "partial"
            self.stderr = ""
    monkeypatch.setattr(tools_mod.subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(Timeout()))
    result = run_command(sandbox, ["echo", "hi"], timeout=0.1)
    assert result.ok is False and result.output == "partial"
    assert "timed out" in result.error and result.sandbox == "bwrap"


def test_binary_lib_path_and_binds(tmp_path):
    assert tools_mod._binary_lib_path("/usr/bin/python3") is None
    root = tmp_path / "opt" / "tool"
    (root / "bin").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "lib64").mkdir()
    exe = root / "bin" / "tool"
    exe.write_text("#!/bin/sh\n")
    assert tools_mod._binary_lib_path(str(exe)) == f"{root}/lib:{root}/lib64"
    # A binary with no lib dirs uses its bin dir only for the bind.
    bare = tmp_path / "opt" / "bare" / "bin" / "tool"
    bare.parent.mkdir(parents=True)
    bare.write_text("#!/bin/sh\n")
    specs = tools_mod._bwrap_bind_specs(str(bare))
    assert os.path.realpath(tmp_path / "opt" / "bare" / "bin") in {os.path.realpath(s) for s, _ in specs}


def test_file_tool_refusals(sandbox, tmp_path):
    (tmp_path / "ok.txt").write_text("ok")
    assert read_file(sandbox, "ok.txt").ok
    assert read_file(sandbox, "missing.txt").ok is False and "not found" in read_file(sandbox, "missing.txt").error
    assert read_file(sandbox, "/etc/passwd").ok is False
    assert read_file(sandbox, "../escape.txt").ok is False
    assert list_dir(sandbox, "/etc").ok is False
    assert list_dir(sandbox, "missing").ok is False
    assert write_file(sandbox, False, "x.txt", "x").ok is False
    assert "write not permitted" in write_file(sandbox, False, "x.txt", "x").error.lower()
    assert write_file(sandbox, True, "x.txt", "x").ok
    assert write_file(sandbox, True, "../escape.txt", "x").ok is False
    assert write_file(sandbox, True, "/etc/passwd", "x").ok is False


def test_run_command_python3_validation_and_non_python_absolute_arg(sandbox):
    assert run_command(sandbox, ["python3"], timeout=5).ok is False
    assert "requires a script" in run_command(sandbox, ["python3"], timeout=5).error
    assert run_command(sandbox, ["python3", "-c", "print(1)"], timeout=5).ok is False
    assert "options not allowed" in run_command(sandbox, ["python3", "-c", "print(1)"], timeout=5).error
    assert run_command(sandbox, ["python3", "/etc/hostname"], timeout=5).ok is False
    assert "absolute path argument not allowed" in run_command(
        sandbox, ["python3", "/etc/hostname"], timeout=5).error
    assert run_command(sandbox, ["ls", "/tmp"], timeout=5).ok is False
    assert "absolute path argument not allowed" in run_command(
        sandbox, ["ls", "/tmp"], timeout=5).error
    assert run_command(sandbox, ["echo", ".."], timeout=5).ok is False
    assert "path escape argument not allowed" in run_command(
        sandbox, ["echo", ".."], timeout=5).error
