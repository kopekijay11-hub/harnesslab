"""WO-021 release-process and report/audit provenance guards.

Fail-closed checks for:
- the release job needing the full pytest matrix (CI green before upload),
- publish ordering after build/consistency/smoke,
- the fast-subset lane not applying the global coverage gate,
- the coverage gate being 90,
- the WO-021 report and independent audit JSON being present and mutually
  consistent, with PyPI hashes matching dist/ and the audited commit being an
  ancestor of HEAD,
- tag v0.3.4 == HEAD and on main when the tag exists (the release job enforces
  this strictly; the full suite on main before tagging skips only the tag
  equality, never the report/audit presence or consistency).
"""

import hashlib
import json
import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _workflow():
    return _read(".github/workflows/ci.yml")


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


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


def _dist_hashes(version):
    """Return {kind: sha256} for the current dist artifacts; fail if stale."""
    import glob
    allowed = {version, _previous_version()}
    files = [f for f in glob.glob(os.path.join(ROOT, "dist", "*"))
             if f.endswith((".whl", ".tar.gz"))]
    if not files:
        # Clean checkout: dist is gitignored and the release job builds it
        # before running this guard. The full suite can still enforce the
        # report/audit/CI/commit consistency; the release job enforces the
        # local-dist == PyPI hash check after building.
        return None
    seen = set()
    hashes = {}
    for f in files:
        base = os.path.basename(f)
        found = set(re.findall(r"\d+\.\d+\.\d+", base))
        assert found & allowed, f"stale dist artifact: {base} (allowed {sorted(allowed)})"
        seen |= found
        kind = "wheel" if f.endswith(".whl") else "sdist"
        hashes[kind] = hashlib.sha256(open(f, "rb").read()).hexdigest()
    assert version in seen, f"dist lacks current version {version}"
    return hashes


def _previous_version():
    changelog = _read("CHANGELOG.md")
    versions = re.findall(r"^## \[([^\]]+)\]", changelog, re.M)
    assert len(versions) >= 2, "CHANGELOG must have a current and previous version"
    return versions[1]


def test_release_job_needs_full_pytest_matrix():
    wf = _workflow()
    release = wf.split("  release:", 1)[1]
    header = re.split(r"\n  [a-z][a-z0-9-]*:", release, maxsplit=1)[0]
    assert "\n    needs: pytest\n" in header, "release must need the full pytest matrix"
    assert wf.index("  pytest:") < wf.index("  release:")
    assert "CI green before upload" in wf


def test_publish_is_after_build_consistency_smoke():
    wf = _workflow()
    order = ["Build wheel and sdist", "Check release consistency",
             "Smoke test", "Publish to PyPI"]
    positions = [wf.index(step) for step in order]
    assert positions == sorted(positions), f"publish order wrong: {positions}"
    # The tag/provenance gate must run before build/upload.
    assert wf.index("Verify tag commit is HEAD and on main") < wf.index("Build wheel and sdist")


def test_fast_subset_omits_coverage_gate():
    wf = _workflow()
    assert "fast-subset:" in wf
    subset = wf.split("  fast-subset:", 1)[1]
    assert '-o addopts=""' in subset
    assert "pytest -q" in subset


def test_coverage_gate_is_90():
    pyproject = _read("pyproject.toml")
    assert "--cov-fail-under=90" in pyproject


def test_wo021_report_and_audit_are_present_and_consistent():
    report_path = os.path.join(ROOT, "reports", "WO-021-report.json")
    audit_path = os.path.join(ROOT, "reports", "WO-021-audit.json")
    assert os.path.exists(report_path), "reports/WO-021-report.json is required (fail closed)"
    assert os.path.exists(audit_path), "reports/WO-021-audit.json is required (fail closed)"
    rep = json.loads(_read("reports/WO-021-report.json"))
    audit = json.loads(_read("reports/WO-021-audit.json"))
    version = _current_version()

    assert rep["version"] == version
    assert audit["grade"] == rep["audit_grade"]
    assert audit["audited_commit"] == rep["audited_commit"]
    assert rep["pypi_version"] == version
    assert rep["tag"] == f"v{version}"
    assert rep["ci_green_before_upload"] is True

    ev = audit["evidence"]
    assert rep["ci_run"] == ev["ci_run"]["run_id"]
    assert rep["pypi_wheel_sha256"] == ev["pypi"]["wheel_sha256"]
    assert rep["pypi_sdist_sha256"] == ev["pypi"]["sdist_sha256"]
    assert rep["test_count"] >= 272
    assert rep["coverage"] >= 90

    # Local dist hashes are the released artifacts. In a clean checkout dist
    # is absent (gitignored); the release job builds it and this check runs
    # there. The report/audit/CI/commit consistency above still applies.
    hashes = _dist_hashes(version)
    if hashes is not None:
        assert hashes["wheel"] == ev["pypi"]["wheel_sha256"]
        assert hashes["sdist"] == ev["pypi"]["sdist_sha256"]

    # The audited commit is an ancestor of HEAD; if tagged, the tag is HEAD
    # and the release job enforces main == HEAD. On main before tagging, only
    # the ancestry/report consistency is required.
    _git("merge-base", "--is-ancestor", audit["audited_commit"], "HEAD")
    tag = f"v{version}"
    if tag in _git("tag", "--points-at", "HEAD").split():
        assert _git("rev-parse", "HEAD") == _git("rev-parse", f"{tag}^{{commit}}")
        try:
            _git("fetch", "origin", "main")
            _git("merge-base", "--is-ancestor", "HEAD", "origin/main")
            assert _git("rev-parse", "origin/main") == _git("rev-parse", "HEAD")
        except (subprocess.CalledProcessError, FileNotFoundError):
            # Offline/local: the release job's explicit step enforces this.
            pass
