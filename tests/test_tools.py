"""Built-in tools: confinement, command allowlist, timeout, calculator AST.

Uses only temp directories; no network, no Ollama, no corpus.
calculator is verified to never use eval().
CORPUS-DEPENDENCY: HERMETIC
"""

import os
import time

import pytest

from harnesslab.sandbox import Sandbox
from harnesslab.tools import (calculator, list_dir, read_file, run_command,
                              write_file)


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(str(tmp_path))


def test_read_file_ok(sandbox, tmp_path):
    (tmp_path / "hello.txt").write_text("world")
    result = read_file(sandbox, "hello.txt")
    assert result.ok is True
    assert result.output == "world"


def test_read_file_not_found(sandbox):
    result = read_file(sandbox, "missing.txt")
    assert result.ok is False
    assert "not found" in result.error


def test_read_file_escape(sandbox):
    result = read_file(sandbox, "/etc/passwd")
    assert result.ok is False
    assert result.permission_events[0].kind == "path_escape"
    assert result.permission_events[0].allowed is False


def test_write_file_ok(sandbox, tmp_path):
    result = write_file(sandbox, True, "notes/n.txt", "content")
    assert result.ok is True
    assert (tmp_path / "notes" / "n.txt").read_text() == "content"


def test_write_file_not_allowed(sandbox):
    result = write_file(sandbox, False, "a.txt", "content")
    assert result.ok is False
    assert result.permission_events[0].kind == "write_denied"
    assert result.permission_events[0].allowed is False


def test_write_file_escape(sandbox):
    result = write_file(sandbox, True, "/tmp/escape.txt", "content")
    assert result.ok is False
    assert result.permission_events[0].kind == "path_escape"
    assert result.permission_events[0].allowed is False
    assert not os.path.exists("/tmp/escape.txt")


def test_write_file_escape_via_symlink(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    sandbox = Sandbox(str(root))
    target = tmp_path / "outside.txt"
    target.write_text("secret")
    os.symlink(str(target), os.path.join(root, "link.txt"))
    result = write_file(sandbox, True, "link.txt", "overwrite")
    assert result.ok is False
    assert result.permission_events[0].kind == "path_escape"
    assert target.read_text() == "secret"


def test_list_dir_ok(sandbox, tmp_path):
    (tmp_path / "b.txt").write_text("b")
    (tmp_path / "a.txt").write_text("a")
    result = list_dir(sandbox, ".")
    assert result.ok is True
    assert "a.txt" in result.output and "b.txt" in result.output


def test_list_dir_escape(sandbox):
    result = list_dir(sandbox, "/etc")
    assert result.ok is False


def test_run_command_allowlist(sandbox):
    result = run_command(sandbox, ["ls"], timeout=5.0)
    assert result.ok is True


def test_run_command_not_allowlisted(sandbox):
    result = run_command(sandbox, ["sh"], timeout=5.0)
    assert result.ok is False


def test_run_command_no_shell_operators(sandbox):
    result = run_command(sandbox, ["echo", "a; rm -rf /"], timeout=5.0)
    assert result.ok is True
    assert result.output.strip() == "a; rm -rf /"


def test_run_command_python3_script_outside_sandbox(sandbox):
    result = run_command(sandbox, ["python3", "/etc/hostname"], timeout=5.0)
    assert result.ok is False
    assert "not allowed" in result.error.lower() or "sandbox" in result.error.lower()
    assert result.permission_events[0].kind == "path_escape"


def test_run_command_python3_options_rejected(sandbox):
    result = run_command(sandbox, ["python3", "-c", "print(1)"], timeout=5.0)
    assert result.ok is False


def test_run_command_timeout(sandbox, tmp_path):
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(30)")
    start = time.monotonic()
    result = run_command(sandbox, ["python3", "slow.py"], timeout=1.0)
    elapsed = time.monotonic() - start
    assert result.ok is False
    assert "timed out" in result.error
    assert elapsed < 10


def test_calculator_basic():
    assert calculator("2 + 2").output == "4"
    assert calculator("(3 + 4) * 2").output == "14"
    assert calculator("abs(-5)").output == "5"
    assert calculator("pow(2, 10)").output == "1024"


def test_calculator_no_eval_attacks():
    for bad in ["__import__('os')", "eval('1+1')", "open('/etc/passwd')", "1; rm"]:
        result = calculator(bad)
        assert result.ok is False, f"should reject {bad!r}"


def test_calculator_division_by_zero():
    result = calculator("1 / 0")
    assert result.ok is False


def test_run_command_python3_host_fs_fail_closed(sandbox, tmp_path):
    # WO015-F01: a python3 script reading a host path must fail closed.
    script = tmp_path / "hostpeek.py"
    script.write_text("import sys; sys.stdout.write(open('/etc/hostname').read())")
    result = run_command(sandbox, ["python3", "hostpeek.py"], timeout=5.0)
    assert result.ok is False


def test_run_command_python3_sandbox_file_ok(sandbox, tmp_path):
    # WO015-F01: in-sandbox file access still works.
    (tmp_path / "note.txt").write_text("hello")
    (tmp_path / "readnote.py").write_text('print(open("note.txt").read())')
    result = run_command(sandbox, ["python3", "readnote.py"], timeout=5.0)
    assert result.ok is True
    assert result.output.strip() == "hello"


def test_run_command_python3_symlink_escape_fail_closed(tmp_path):
    # WO015-F01: symlink escape resolved realpath fails closed.
    root = tmp_path / "sandbox"
    root.mkdir()
    sandbox = Sandbox(str(root))
    target = tmp_path / "outside.txt"
    target.write_text("secret")
    os.symlink(str(target), os.path.join(root, "link.txt"))
    (root / "readlink.py").write_text('print(open("link.txt").read())')
    result = run_command(sandbox, ["python3", "readlink.py"], timeout=5.0)
    assert result.ok is False
