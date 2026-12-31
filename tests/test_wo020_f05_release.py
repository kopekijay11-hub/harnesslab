"""WO-020 F05: release provenance consistency guards.

Checks the corrected WO-018 report commit/CI IDs and that pyproject, the
package __version__, the CHANGELOG top entry, the README install wheel, and
(dist, when present) the built artifacts all agree on the current version.
Dist is skipped in a clean CI checkout where it has not been built.
"""

import glob
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _current_version():
    pyproject = _read("pyproject.toml")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    assert m, "pyproject.toml version not found"
    version = m.group(1)
    init = _read("src/harnesslab/__init__.py")
    m2 = re.search(r'__version__\s*=\s*"([^"]+)"', init)
    assert m2 and m2.group(1) == version, "__init__ version mismatch"
    changelog = _read("CHANGELOG.md")
    m3 = re.search(r'^## \[([^\]]+)\]', changelog, re.M)
    assert m3 and m3.group(1) == version, "CHANGELOG top version mismatch"
    readme = _read("README.md")
    assert f"harnesslab_workbench-{version}-py3-none-any.whl" in readme, (
        "README install wheel does not match the current version")
    return version


def _previous_version():
    changelog = _read("CHANGELOG.md")
    versions = re.findall(r'^## \[([^\]]+)\]', changelog, re.M)
    assert len(versions) >= 2, "CHANGELOG must have a current and previous version"
    return versions[1]


def test_version_consistency():
    version = _current_version()
    dist_files = [f for f in glob.glob(os.path.join(ROOT, "dist", "*"))
                  if f.endswith((".whl", ".tar.gz"))]
    if dist_files:
        allowed = {version, _previous_version()}
        seen = set()
        for f in dist_files:
            base = os.path.basename(f)
            found = set(re.findall(r'\d+\.\d+\.\d+', base))
            assert found & allowed, f"stale dist artifact: {f} (allowed: {sorted(allowed)})"
            seen |= found
        # A dist directory must contain the current build; the immediately
        # preceding release may remain as a superseded artifact, but older
        # versions (or a missing current build) fail loudly.
        assert version in seen, f"dist lacks current version {version}"


def test_wo018_report_provenance_corrected():
    rep = json.loads(_read("reports/WO-018-report.json"))
    assert rep["commit"] == "ca1e4c6"
    assert rep["tag_commit"] == "1a3e6aa"
    assert rep["ci_main_run"] == "52843401735"
    assert rep["ci_tag_run"] == "52843084992"
    assert rep["tag"] == "v0.3.1"
    assert rep["pypi_version"] == "0.3.1"
    assert "ca1e4c6" in rep.get("note", "")
    assert "1a3e6aa" in rep.get("note", "")
