"""Sandbox confinement for all file and command access.

Every path is resolved against the per-run sandbox realpath. Anything that
resolves outside (including via symlink) fails closed and is recorded as a
permission event.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


class SandboxError(Exception):
    """Raised when an operation would escape the sandbox."""


@dataclass
class PermissionEvent:
    kind: str  # "path_escape", "write_denied", "tool_not_allowed", "network_denied"
    detail: str
    allowed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "detail": self.detail, "allowed": self.allowed}


class Sandbox:
    def __init__(self, root: str) -> None:
        self.root = os.path.realpath(root)
        os.makedirs(self.root, exist_ok=True)

    def contains(self, path: str) -> bool:
        """True if path resolves inside the sandbox (symlink-safe)."""
        resolved = os.path.realpath(os.path.join(self.root, path))
        return resolved == self.root or resolved.startswith(self.root + os.sep)

    def resolve(self, path: str) -> str:
        """Return the sandbox-internal realpath, or raise SandboxError."""
        resolved = os.path.realpath(os.path.join(self.root, path))
        if resolved != self.root and not resolved.startswith(self.root + os.sep):
            raise SandboxError(f"path escapes sandbox: {path!r} resolves to {resolved}")
        return resolved

    def rel(self, path: str) -> str:
        resolved = self.resolve(path)
        return os.path.relpath(resolved, self.root)
