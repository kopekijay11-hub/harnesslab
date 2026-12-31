"""WO-021 release-process and report guards.

Asserts the release job is gated on the full pytest matrix (CI green before
upload), the fast-subset lane does not apply the global coverage gate, the
coverage gate is 90, and the WO-021 report JSON is accurate when present.
"""

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _workflow():
    return _read(".github/workflows/ci.yml")


def test_release_job_needs_full_pytest_matrix():
    wf = _workflow()
    release = wf.split("  release:", 1)[1]
    # The needs line must be in the release job header, before the next job.
    header = re.split(r"\n  [a-z][a-z0-9-]*:", release, maxsplit=1)[0]
    assert "\n    needs: pytest\n" in header, "release must need the full pytest matrix"
    assert wf.index("  pytest:") < wf.index("  release:")
    assert "ci green before upload" in wf.lower() or "CI green before upload" in wf


def test_publish_is_after_build_consistency_smoke():
    wf = _workflow()
    order = ["Build wheel and sdist", "Check release consistency",
             "Smoke test", "Publish to PyPI"]
    positions = [wf.index(step) for step in order]
    assert positions == sorted(positions), f"publish order wrong: {positions}"


def test_fast_subset_omits_coverage_gate():
    wf = _workflow()
    assert "fast-subset:" in wf
    subset = wf.split("  fast-subset:", 1)[1]
    assert "-o addopts=\"\"" in subset
    assert "pytest -q" in subset


def test_coverage_gate_is_90():
    pyproject = _read("pyproject.toml")
    assert "--cov-fail-under=90" in pyproject


def test_wo021_report_json_when_present():
    path = os.path.join(ROOT, "reports", "WO-021-report.json")
    if not os.path.exists(path):
        import pytest
        pytest.skip("WO-021 report JSON not present yet")
    rep = json.loads(_read("reports/WO-021-report.json"))
    pyproject = _read("pyproject.toml")
    version = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M).group(1)
    assert rep["version"] == version
    assert rep["test_count"] >= 267
    assert rep["coverage"] >= 90
    assert rep["audit_grade"] >= 90
    assert rep["pypi_version"] == version
    assert rep["tag"] == f"v{version}"
    assert rep["ci_green_before_upload"] is True
