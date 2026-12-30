"""Built-in sandbox-confined tools: read_file, write_file, list_dir,
run_command, calculator. File-tool paths are confinement-checked by Sandbox.
run_command uses argv allowlist only, no shell, timeout enforced, but is NOT an
OS sandbox: allowlisted commands can still read host files via absolute paths or
via in-sandbox scripts. python3 script path is confinement-checked.
calculator uses safe AST evaluation, never eval().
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

# Host-filesystem confinement for python3 scripts. The script itself runs in a
# wrapper process whose open()/os.open() are confined to the sandbox root (and
# the Python installation needed for imports). Anything that resolves outside
# fails closed with PermissionError. This is not a full OS sandbox (no
# seccomp/bubblewrap), but it closes the open()-based host-FS leakage path
# (e.g. /etc/passwd, env) cited in WO015-F01.
_PYTHON_CONFINEMENT_WRAPPER = r'''
import os as _os, sys as _sys, builtins as _builtins, runpy as _runpy
_ROOT = _os.path.realpath(_os.environ.get("HL_SANDBOX_ROOT", ""))
if not _ROOT:
    raise SystemExit("HL_SANDBOX_ROOT not set")
_ALLOWED = [_ROOT] + [_os.path.realpath(p) for p in (_sys.prefix, _sys.exec_prefix) if p]
def _inside(path):
    try:
        resolved = _os.path.realpath(path) if _os.path.isabs(path) else _os.path.realpath(_os.path.join(_ROOT, path))
    except Exception:
        return False
    for _base in _ALLOWED:
        if resolved == _base or resolved.startswith(_base + _os.sep):
            return True
    return False
_real_open = _builtins.open
_real_os_open = _os.open
def _confined_open(path, *a, **k):
    if not _inside(path):
        raise PermissionError("path escapes sandbox: %r" % (path,))
    return _real_open(path, *a, **k)
def _confined_os_open(path, *a, **k):
    if not _inside(path):
        raise PermissionError("path escapes sandbox: %r" % (path,))
    return _real_os_open(path, *a, **k)
_builtins.open = _confined_open
_os.open = _confined_os_open
_script = _sys.argv[1] if len(_sys.argv) > 1 else None
if not _script:
    raise SystemExit("no script argument")
_sys.argv[0] = _script
try:
    _runpy.run_path(_script, run_name="__main__")
except SystemExit:
    raise
except Exception as exc:
    import traceback as _tb
    _tb.print_exc()
    raise SystemExit(1)
'''


@dataclass
class ToolResult:
    ok: bool
    output: str
    error: str | None = None
    permission_events: list[PermissionEvent] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "permission_events": [e.to_dict() for e in (self.permission_events or [])],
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
    # This is not OS sandboxing; in-sandbox scripts can still access host paths.
    for arg in argv[1:]:
        if os.path.isabs(arg):
            return ToolResult(ok=False, output="", error=f"absolute path argument not allowed: {arg}",
                              permission_events=[_escape_event(f"absolute path arg: {arg}")])
        if arg == ".." or arg.startswith("../") or "/.." in arg:
            return ToolResult(ok=False, output="", error=f"path escape argument not allowed: {arg}",
                              permission_events=[_escape_event(f"escape path arg: {arg}")])

    args = list(argv)
    if binary == "python3":
        if len(args) < 2:
            return ToolResult(ok=False, output="", error="python3 requires a script argument",
                              permission_events=events)
        script = args[1]
        if script.startswith("-"):
            return ToolResult(ok=False, output="", error="python3 -c / options not allowed",
                              permission_events=events)
        try:
            sandbox.resolve(script)
        except SandboxError as exc:
            events.append(_escape_event(str(exc)))
            return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
        # Fail-closed host-FS confinement: run the script in a wrapper whose
        # open()/os.open() reject anything outside the sandbox root (and the
        # Python installation needed for imports).
        wrapper = _PYTHON_CONFINEMENT_WRAPPER
        run_env = dict(os.environ)
        run_env["HL_SANDBOX_ROOT"] = sandbox.root
        try:
            proc = subprocess.run(["python3", "-", script], cwd=sandbox.root,
                                  input=wrapper, env=run_env, capture_output=True,
                                  text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            return ToolResult(ok=False, output=exc.stdout or "", error=f"command timed out after {timeout}s",
                              permission_events=events)
        except OSError as exc:
            return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
        output = proc.stdout
        if proc.stderr:
            output = output + ("\n" if output else "") + proc.stderr
        return ToolResult(ok=(proc.returncode == 0), output=output,
                          error=None if proc.returncode == 0 else f"exit code {proc.returncode}",
                          permission_events=events)

    try:
        proc = subprocess.run(args, cwd=sandbox.root, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return ToolResult(ok=False, output=exc.stdout or "", error=f"command timed out after {timeout}s",
                          permission_events=events)
    except OSError as exc:
        return ToolResult(ok=False, output="", error=str(exc), permission_events=events)
    output = proc.stdout
    if proc.stderr:
        output = output + ("\n" if output else "") + proc.stderr
    return ToolResult(ok=(proc.returncode == 0), output=output,
                      error=None if proc.returncode == 0 else f"exit code {proc.returncode}",
                      permission_events=events)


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
