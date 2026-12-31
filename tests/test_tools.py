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


def test_run_command_python3_subprocess_os_system_ctypes_escape_blocked(sandbox, tmp_path):
    # WO020-F01: the python3 OS sandbox must confine the whole process tree,
    # not just builtins.open/os.open. subprocess/os.system/ctypes must not be
    # able to read /etc/hostname or exfiltrate it into the sandbox.
    escape = tmp_path / "escape.py"
    escape.write_text(
        "import subprocess, os, ctypes, sys\n"
        "leaks = []\n"
        "try:\n"
        "    v = subprocess.run(['cat','/etc/hostname'], capture_output=True, text=True).stdout\n"
        "    if v: leaks.append(('subprocess', v))\n"
        "except Exception: pass\n"
        "try:\n"
        "    v = os.popen('cat /etc/hostname').read()\n"
        "    if v: leaks.append(('os.system', v))\n"
        "except Exception: pass\n"
        "libc = ctypes.CDLL(None)\n"
        "libc.open.restype = ctypes.c_int\n"
        "fd = libc.open(b'/etc/hostname', 0)\n"
        "if fd >= 0:\n"
        "    try: leaks.append(('ctypes', os.read(fd, 4096).decode(errors='replace')))\n"
        "    finally: os.close(fd)\n"
        "if leaks:\n"
        "    open('leaked.txt','w').write('\\n'.join(leaks))\n"
        "    sys.exit(3)\n"
        "print('CLEAN')\n"
    )
    result = run_command(sandbox, ["python3", "escape.py"], timeout=10.0)
    assert result.ok is True, result.output
    assert not (tmp_path / "leaked.txt").exists(), "host file leaked through python3 children"
    assert "CLEAN" in result.output


def test_run_command_python3_write_inside_sandbox_ok(sandbox, tmp_path):
    (tmp_path / "write.py").write_text('open("out.txt","w").write("written")')
    result = run_command(sandbox, ["python3", "write.py"], timeout=10.0)
    assert result.ok is True
    assert (tmp_path / "out.txt").read_text() == "written"


def test_run_command_python3_without_bwrap_fails_closed(monkeypatch, sandbox, tmp_path):
    # Fail closed when the real OS confinement layer is unavailable; never run
    # python3 unconfined.
    import shutil
    import harnesslab.tools as tools_mod

    (tmp_path / "x.py").write_text("print('should not run')")
    real_which = shutil.which
    monkeypatch.setattr(
        tools_mod.shutil, "which",
        lambda name: None if name == "bwrap" else real_which(name),
    )
    result = run_command(sandbox, ["python3", "x.py"], timeout=5.0)
    assert result.ok is False
    assert "bubblewrap" in result.error.lower()


def test_bwrap_bind_specs_includes_standalone_interpreter_prefix(tmp_path):
    # A standalone/toolchain python outside /usr (e.g. GitHub toolcache) needs
    # its prefix (bin+lib) bound or the interpreter fails to load libpython.
    import harnesslab.tools as tools_mod

    root = tmp_path / "opt" / "python"
    (root / "bin").mkdir(parents=True)
    (root / "lib").mkdir()
    py = root / "bin" / "python3"
    py.write_text("#!/usr/bin/env python3")
    specs = tools_mod._bwrap_bind_specs(str(py))
    bound = {os.path.realpath(src) for src, _ in specs}
    assert os.path.realpath(root) in bound


def test_bwrap_bind_specs_includes_venv_root(tmp_path):
    import harnesslab.tools as tools_mod

    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    py = venv / "bin" / "python3"
    py.write_text("#!/usr/bin/env python3")
    specs = tools_mod._bwrap_bind_specs(str(py))
    bound = {os.path.realpath(src) for src, _ in specs}
    assert os.path.realpath(venv) in bound


def test_bwrap_bind_specs_covers_system_python():
    import shutil
    import harnesslab.tools as tools_mod

    if not os.path.exists("/usr/bin/python3"):
        import pytest
        pytest.skip("/usr/bin/python3 not available")
    specs = tools_mod._bwrap_bind_specs("/usr/bin/python3")
    bound = {os.path.realpath(src) for src, _ in specs}
    assert os.path.realpath("/usr") in bound


def test_run_command_non_python_under_bwrap(sandbox, tmp_path):
    # WO-021: every allowlisted command, not just python3, is bwrap-confined.
    (tmp_path / "hello.txt").write_text("hello from sandbox")
    result = run_command(sandbox, ["cat", "hello.txt"], timeout=5.0)
    assert result.ok is True
    assert result.output == "hello from sandbox"
    assert result.sandbox == "bwrap"
    assert any(e.kind == "sandbox_confined" and e.allowed for e in result.permission_events)


def test_run_command_non_python_sees_no_host_etc(sandbox, tmp_path):
    # Absolute "/" args are rejected by the argv guard, so probe the namespace
    # from an in-sandbox python3 script (also bwrap-confined).
    (tmp_path / "probe.py").write_text(
        "import os; print('\\n'.join(sorted(os.listdir('/'))))"
    )
    result = run_command(sandbox, ["python3", "probe.py"], timeout=5.0)
    assert result.ok is True, result.error
    entries = set(result.output.splitlines())
    assert "etc" not in entries
    assert "home" not in entries
    assert "root" not in entries
    assert "work" in entries


def test_run_command_non_python_symlink_escape_blocked(sandbox, tmp_path):
    # A symlink inside the sandbox pointing at a host path outside it must not
    # leak the target through a non-python command (WO-021).
    outside = tmp_path.parent / "w021-outside-secret.txt"
    outside.write_text("SECRET-OUTSIDE")
    try:
        os.symlink(str(outside), os.path.join(sandbox.root, "link.txt"))
        result = run_command(sandbox, ["cat", "link.txt"], timeout=5.0)
        assert result.ok is False
        assert "SECRET-OUTSIDE" not in result.output
    finally:
        outside.unlink(missing_ok=True)


def test_run_command_non_python_without_bwrap_fails_closed(monkeypatch, sandbox, tmp_path):
    # Fail closed for non-python commands too; never run unconfined.
    import shutil
    import harnesslab.tools as tools_mod

    real_which = shutil.which
    monkeypatch.setattr(
        tools_mod.shutil, "which",
        lambda name: None if name == "bwrap" else real_which(name),
    )
    result = run_command(sandbox, ["ls"], timeout=5.0)
    assert result.ok is False
    assert "bubblewrap" in result.error.lower()
    assert result.sandbox is None
    assert any(e.kind == "sandbox_unavailable" and not e.allowed
               for e in result.permission_events)


def test_run_command_echo_literal_no_shell(sandbox):
    result = run_command(sandbox, ["echo", "a; rm -rf /"], timeout=5.0)
    assert result.ok is True
    assert result.output.strip() == "a; rm -rf /"


def test_bwrap_bind_specs_binds_non_python_prefix(tmp_path):
    # A non-python toolchain binary outside /usr needs its prefix (bin+lib)
    # bound or it cannot load its shared libraries under bwrap.
    import harnesslab.tools as tools_mod

    root = tmp_path / "opt" / "tool"
    (root / "bin").mkdir(parents=True)
    (root / "lib").mkdir()
    exe = root / "bin" / "tool"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    specs = tools_mod._bwrap_bind_specs(str(exe))
    bound = {os.path.realpath(src) for src, _ in specs}
    assert os.path.realpath(root) in bound


def test_run_command_python3_sandbox_field_and_event(sandbox, tmp_path):
    (tmp_path / "ok.py").write_text("print('ok')")
    result = run_command(sandbox, ["python3", "ok.py"], timeout=5.0)
    assert result.ok is True
    assert result.sandbox == "bwrap"
    assert any(e.kind == "sandbox_confined" and e.allowed for e in result.permission_events)
