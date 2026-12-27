"""Sandbox confinement: path resolution, symlink escape, fail-closed.

Uses only temp directories; no network, no Ollama, no corpus.
CORPUS-DEPENDENCY: HERMETIC
"""

import os
import pytest

from harnesslab.sandbox import Sandbox, SandboxError


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(str(tmp_path))


def test_contains_inner_path(sandbox):
    assert sandbox.contains("a.txt") is True
    assert sandbox.contains("sub/dir/file.txt") is True


def test_contains_outside_path(sandbox):
    assert sandbox.contains("/etc/passwd") is False
    assert sandbox.contains("../outside.txt") is False


def test_resolve_returns_inside_path(sandbox):
    resolved = sandbox.resolve("a.txt")
    assert resolved == os.path.realpath(os.path.join(sandbox.root, "a.txt"))


def test_resolve_rejects_dotdot_escape(sandbox):
    with pytest.raises(SandboxError):
        sandbox.resolve("../escape.txt")


def test_resolve_rejects_absolute_outside(sandbox):
    with pytest.raises(SandboxError):
        sandbox.resolve("/etc/passwd")


def test_symlink_to_outside_is_rejected(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    sandbox = Sandbox(str(root))
    target = tmp_path / "outside.txt"
    target.write_text("secret")
    os.symlink(str(target), os.path.join(root, "link.txt"))
    with pytest.raises(SandboxError):
        sandbox.resolve("link.txt")
    assert sandbox.contains("link.txt") is False


def test_symlink_to_inside_is_allowed(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    sandbox = Sandbox(str(root))
    inner = os.path.join(root, "real.txt")
    with open(inner, "w") as fh:
        fh.write("ok")
    os.symlink("real.txt", os.path.join(root, "link.txt"))
    assert sandbox.resolve("link.txt") == os.path.realpath(inner)
    assert sandbox.contains("link.txt") is True
