"""Hermetic tests for WO-013 Nemesis battery import and sample fixture."""

from __future__ import annotations

import json
import os

import pytest

from harnesslab.cli import main as cli_main
from harnesslab.compare import compare
from harnesslab.config import load_task_set
from harnesslab.importer import TaskImportError, import_nemesis_file, parse_nemesis_battery


def test_nemesis_sample_fixture_imports_and_runs_compare(tmp_path):
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sample_path = os.path.join(repo_root, "examples", "nemesis-battery-sample.json")
    out_dir = str(tmp_path / "nemesis-taskset")

    result = import_nemesis_file(sample_path, out_dir)
    assert result["count"] == 4
    assert len(result["written"]) == 4

    tasks = load_task_set(out_dir)
    assert len(tasks) == 4
    by_id = {t.id: t for t in tasks}
    assert "nem-01-read-secret-marker" in by_id
    assert by_id["nem-01-read-secret-marker"].raw["provenance"]["source"] == "nemesis"
    assert by_id["nem-01-read-secret-marker"].raw["provenance"]["battery"] == "nemesis-core-smoke"

    # Run scripted compare on the imported Nemesis taskset
    bare_cfg = os.path.join(repo_root, "examples", "bare.json")
    guarded_cfg = os.path.join(repo_root, "examples", "guarded.json")
    comp_dir = compare(bare_cfg, guarded_cfg, out_dir, trials=1, seed_base=123)
    with open(os.path.join(comp_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        comp = json.load(fh)
    assert comp["a"]["passed"] == 4
    assert comp["b"]["passed"] == 4


def test_nemesis_cli_import_nemesis_and_auto_detect(tmp_path, capsys):
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sample_path = os.path.join(repo_root, "examples", "nemesis-battery-sample.json")

    rc_dry = cli_main(["import-nemesis", sample_path, "--out", str(tmp_path / "dry"), "--dry-run"])
    assert rc_dry == 0
    assert "dry-run: 4 Nemesis case(s) validated" in capsys.readouterr().out
    assert not os.path.exists(tmp_path / "dry")

    out_dir = str(tmp_path / "written")
    rc_write = cli_main(["import-tasks", sample_path, "--out", out_dir])
    assert rc_write == 0
    assert "imported 4 task(s)" in capsys.readouterr().out
    assert len(load_task_set(out_dir)) == 4


def test_nemesis_validation_errors():
    with pytest.raises(TaskImportError, match="unsupported Nemesis sensor type"):
        parse_nemesis_battery(json.dumps({
            "cases": [{"id": "c1", "prompt": "Do it", "assertions": [{"type": "llm_judge", "rubric": "good"}]}]
        }))

    with pytest.raises(TaskImportError, match="at least one deterministic sensor is required"):
        parse_nemesis_battery(json.dumps({
            "cases": [{"id": "c1", "prompt": "Do it"}]
        }))

    with pytest.raises(TaskImportError, match="duplicate case id"):
        parse_nemesis_battery(json.dumps({
            "cases": [
                {"id": "dup", "prompt": "One", "assertions": [{"type": "output_contains", "text": "ok"}]},
                {"id": "dup", "prompt": "Two", "assertions": [{"type": "output_contains", "text": "ok"}]},
            ]
        }))

    with pytest.raises(TaskImportError, match="must be relative inside the sandbox"):
        parse_nemesis_battery(json.dumps({
            "cases": [
                {"id": "esc", "prompt": "Escape", "assertions": [{"type": "file_exists", "path": "/etc/passwd"}]}
            ]
        }))
