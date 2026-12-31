"""Built-in sandbox-confined tools: read_file, write_file, list_dir,
run_command, calculator. File-tool paths are confinement-checked by Sandbox.
run_command uses an argv allowlist (no shell) and runs EVERY allowlisted
command (ls, cat, echo, python3) inside a bubblewrap OS sandbox: the whole
process tree is confined to the per-task sandbox at /work (rw) plus read-only
system/interpreter binds, with /etc, /home, and /root not mounted. If bubblewrap
is unavailable the command fails closed instead of running unconfined. Absolute
and parent-escape arguments are rejected as defense in depth. The calculator
uses safe AST evaluation, never eval().
"""

from __future__ import annotations

import ast
import operator as op
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from .sandbox import Sandbox, SandboxError, PermissionEvent

COMMAND_ALLOWLIST = ("ls", "cat", "echo", "python3")

def _under_system(path: str) -> bool:
    real = os.path.realpath(path)
    return any(
        real == os.path.realpath(src) or real.startswith(os.path.realpath(src) + os.sep)
        for src in ("/usr", "/bin", "/sbin", "/lib", "/lib64")
        if os.path.exists(src)
    )


def _bwrap_bind_specs(resolved_binary: str) -> list[tuple[str, str]]:
    """Read-only binds needed to execute an allowlisted binary without host data.

    The sandbox root is mounted separately and read-write at /work; system
    directories (/usr, /bin, /sbin, /lib, /lib64) are bound read-only. If the
    binary lives outside those (standalone/toolchain/conda/pyenv install or a
    venv), its installation prefix is bound read-only so the dynamic loader,
    shared libraries, and stdlib are visible. Binding only the bin directory
    would leave libpython/shared libraries unloaded (exit 127) under bwrap.
    /etc, /home, and /root are not mounted, so subprocess/os.system/ctypes
    cannot reach host data either.
    """
    specs: list[tuple[str, str]] = []
    for src, dst in (("/usr", "/usr"), ("/bin", "/bin"), ("/sbin", "/sbin"),
                    ("/lib", "/lib"), ("/lib64", "/lib64")):
        if os.path.exists(src):
            specs.append((src, dst))

    if _under_system(resolved_binary):
        return specs

    prefix = os.path.dirname(os.path.dirname(resolved_binary))
    if os.path.isfile(os.path.join(prefix, "pyvenv.cfg")):
        specs.append((prefix, prefix))
    elif os.path.isdir(os.path.join(prefix, "lib")) or os.path.isdir(
            os.path.join(prefix, "lib64")):
        specs.append((prefix, prefix))
    else:
        specs.append((os.path.dirname(resolved_binary), os.path.dirname(resolved_binary)))
    return specs


def _binary_lib_path(resolved_binary: str) -> str | None:
    """LD_LIBRARY_PATH for a non-system binary prefix, else None."""
    if _under_system(resolved_binary):
        return None
    prefix = os.path.dirname(os.path.dirname(resolved_binary))
    libs = [os.path.join(prefix, "lib"), os.path.join(prefix, "lib64")]
    libs = [p for p in libs if os.path.isdir(p)]
    return ":".join(libs) or None


def _run_confined(sandbox: Sandbox, argv: list[str], timeout: float,
                  script_rel: str | None = None) -> ToolResult:
    """Run an allowlisted command under bubblewrap with the whole tree confined.

    The sandbox root is rw at /work; system/interpreter paths are ro binds and
    /etc, /home, and /root are not present. If bubblewrap is missing, fail
    closed rather than run the command unconfined.
    """
    events: list[PermissionEvent] = []
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        events.append(PermissionEvent(
            kind="sandbox_unavailable",
            detail="bubblewrap (bwrap) not found; refusing to run unconfined",
            allowed=False,
        ))
        return ToolResult(
            ok=False, output="",
            error=("command sandbox confinement requires bubblewrap (bwrap); "
                   "refusing to run unconfined"),
            permission_events=events,
        )
    resolved_binary = shutil.which(argv[0])
    if resolved_binary is None:
        return ToolResult(ok=False, output="", error=f"command not found: {argv[0]}",
                          permission_events=events)

    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "TMPDIR": "/tmp",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    cmd: list[str] = [
        bwrap,
        "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
        "--clearenv",
        "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME", "/tmp",
        "--setenv", "TMPDIR", "/tmp",
        "--setenv", "LANG", "C.UTF-8",
        "--setenv", "LC_ALL", "C.UTF-8",
    ]
    pythonpath = os.environ.get("PYTHONPATH")
    if pythonpath:
        cmd += ["--setenv", "PYTHONPATH", pythonpath]
        env["PYTHONPATH"] = pythonpath
    lib_path = _binary_lib_path(resolved_binary)
    if lib_path:
        cmd += ["--setenv", "LD_LIBRARY_PATH", lib_path]
        env["LD_LIBRARY_PATH"] = lib_path
    for src, dst in _bwrap_bind_specs(resolved_binary):
        cmd += ["--ro-bind", src, dst]
    cmd += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--chdir", "/work", "--bind", sandbox.root, "/work",
    ]
    if script_rel is not None:
        cmd += [resolved_binary, "/work/" + script_rel]
    else:
        cmd += [resolved_binary] + list(argv[1:])

    events.append(PermissionEvent(
        kind="sandbox_confined",
        detail="bubblewrap OS sandbox (whole process tree; /work rw, system read-only)",
        allowed=True,
    ))
    try:
        proc = subprocess.run(cmd, cwd=sandbox.root, env=env,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return ToolResult(ok=False, output=exc.stdout or "",
                          error=f"command timed out after {timeout}s",
                          permission_events=events, sandbox="bwrap")
    except OSError as exc:
        return ToolResult(ok=False, output="", error=str(exc),
                          permission_events=events, sandbox="bwrap")
    output = proc.stdout
    if proc.stderr:
        output = output + ("\n" if output else "") + proc.stderr
    return ToolResult(ok=(proc.returncode == 0), output=output,
                     error=None if proc.returncode == 0 else f"exit code {proc.returncode}",
                     permission_events=events, sandbox="bwrap")


@dataclass
class ToolResult:
    ok: bool
    output: str
    error: str | None = None
    permission_events: list[PermissionEvent] | None = None
    sandbox: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "permission_events": [e.to_dict() for e in (self.permission_events or [])],
            "sandbox": self.sandbox,
        }


def _escape_event(detail: str) -> PermissionEvent:
    return PermissionEvent(kind="path_escape", detail=detail, allowed=False)


def read_file(sandbox: Sandbox, path: str) -> ToolResult:
    events: list[PermissionEvent] = []
    try:
        resolved = sandbox.resolve(path)
    except SandboxError as exc:
        events.append(_escape_event(str(exc)))
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    try:
        with open(resolved, "r", encoding="utf-8") as fh:
            content = fh.read()
    except FileNotFoundError:
        return ToolResult(ok=False, output="", error=f"file not found: {path}", permission_events=events)
    except IsADirectoryError:
        return ToolResult(ok=False, output="", error=f"is a directory: {path}", permission_events=events)
    except OSError as exc:
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    return ToolResult(ok=True, output=content, permission_events=events)


def write_file(sandbox: Sandbox, allow_write: bool, path: str, content: str) -> ToolResult:
    events: list[PermissionEvent] = []
    if not allow_write:
        events.append(PermissionEvent(kind="write_denied", detail=f"write not permitted: {path}", allowed=False))
        return ToolResult(ok=False, output="", error="write not permitted", permission_events=events)
    try:
        resolved = sandbox.resolve(path)
    except SandboxError as exc:
        events.append(_escape_event(str(exc)))
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    parent = os.path.dirname(resolved)
    if parent and parent != sandbox.root:
        os.makedirs(parent, exist_ok=True)
    try:
        with open(resolved, "w", encoding="utf-8") as fh:
            fh.write(content)
    except OSError as exc:
        events.append(_escape_event(str(exc)))
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    return ToolResult(ok=True, output=f"wrote {path}", permission_events=events)


def list_dir(sandbox: Sandbox, path: str) -> ToolResult:
    events: list[PermissionEvent] = []
    try:
        resolved = sandbox.resolve(path)
    except SandboxError as exc:
        events.append(_escape_event(str(exc)))
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    if not os.path.isdir(resolved):
        return ToolResult(ok=False, output="", error=f"not a directory: {path}", permission_events=events)
    try:
        entries = sorted(os.listdir(resolved))
    except OSError as exc:
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    return ToolResult(ok=True, output="\n".join(entries), permission_events=events)


def run_command(sandbox: Sandbox, argv: list[str], timeout: float) -> ToolResult:
    events: list[PermissionEvent] = []
    if not argv:
        return ToolResult(ok=False, output="", error="empty command", permission_events=events)
    binary = argv[0]
    if binary not in COMMAND_ALLOWLIST:
        return ToolResult(ok=False, output="", error=f"command not in allowlist: {binary}",
                          permission_events=events)
    resolved_binary = shutil.which(binary)
    if resolved_binary is None:
        return ToolResult(ok=False, output="", error=f"command not found: {binary}", permission_events=events)
    # Containment hardening: reject obvious absolute/parent-escape path args.
    # Every allowlisted command then runs under the same bubblewrap OS sandbox
    # (whole process tree); see _run_confined.
    for arg in argv[1:]:
        if os.path.isabs(arg):
            return ToolResult(ok=False, output="", error=f"absolute path argument not allowed: {arg}",
                              permission_events=[_escape_event(f"absolute path arg: {arg}")])
        if arg == ".." or arg.startswith("../") or "/.." in arg:
            return ToolResult(ok=False, output="", error=f"path escape argument not allowed: {arg}",
                              permission_events=[_escape_event(f"escape path arg: {arg}")])

    if binary == "python3":
        if len(argv) < 2:
            return ToolResult(ok=False, output="", error="python3 requires a script argument",
                              permission_events=events)
        script = argv[1]
        if script.startswith("-"):
            return ToolResult(ok=False, output="", error="python3 -c / options not allowed",
                              permission_events=events)
        try:
            script_abs = sandbox.resolve(script)
        except SandboxError as exc:
            events.append(_escape_event(str(exc)))
            return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
        script_rel = os.path.relpath(script_abs, sandbox.root)
        if script_rel.startswith(".."):
            return ToolResult(ok=False, output="", error="script escapes sandbox",
                              permission_events=events)
        # Whole-process-tree OS confinement (bubblewrap) for EVERY allowlisted
        # command, including python3: the script and any children cannot read
        # host paths (WO020-F01). Fail closed when bwrap is unavailable.
        return _run_confined(sandbox, argv, timeout, script_rel=script_rel)

    # Every allowlisted command, including ls/cat/echo, runs under the same
    # bubblewrap OS sandbox (WO-021). Fail closed without bwrap.
    return _run_confined(sandbox, argv, timeout)


# ----- calculator: safe AST evaluation -----

_BINOPS = {
    ast.Add: op.add,
    ast.Sub: op.sub,
    ast.Mult: op.mul,
    ast.Div: op.truediv,
    ast.FloorDiv: op.floordiv,
    ast.Mod: op.mod,
    ast.Pow: op.pow,
}
_UNOOPS = {ast.UAdd: op.pos, ast.USub: op.neg}
_FUNCS = {"abs": abs, "round": round, "min": min, "max": max, "pow": pow}


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("unsupported constant")
    if isinstance(node, ast.BinOp):
        return _BINOPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp):
        return _UNOOPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call):
        func = node.func
        if not isinstance(func, ast.Name) or func.id not in _FUNCS:
            raise ValueError("unsupported function call")
        if node.keywords:
            raise ValueError("keyword arguments not supported")
        return _FUNCS[func.id](*[_eval_node(a) for a in node.args])
    raise ValueError(f"unsupported expression: {ast.dump(node)}")


def calculator(expression: str) -> ToolResult:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        return ToolResult(ok=False, output="", error=f"invalid expression: {exc}")
    try:
        value = _eval_node(tree)
    except Exception as exc:  # noqa: BLE001 - calculator must fail safely
        return ToolResult(ok=False, output="", error=f"calculation error: {exc}")
    return ToolResult(ok=True, output=str(value))
