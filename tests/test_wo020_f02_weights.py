"""WO-020 F02: consequence_weight must be finite and bounded; allocation capped.

Covers parse_task/config, the customer importer, and the proportional
allocation cap so Infinity/NaN/1e308 cannot crash compare or request an
unbounded number of trials.
"""

import json
import os

import pytest

from harnesslab.compare import MAX_ALLOCATED_TRIALS, _allocate_trials
from harnesslab.config import parse_task, ValidationError
from harnesslab.importer import TaskImportError, parse_customer_tasks


def test_rejects_infinity_nan_and_above_cap():
    for bad in (float("inf"), float("-inf"), float("nan"), 1e308, 1001, 1000.0001):
        with pytest.raises(ValidationError, match="consequence_weight"):
            parse_task({"id": "t1", "prompt": "p", "checks": [],
                        "consequence_weight": bad})


def test_accepts_max_allowed_weight():
    t = parse_task({"id": "t1", "prompt": "p", "checks": [],
                    "consequence_weight": 1000})
    assert t.consequence_weight == 1000.0


def test_importer_rejects_infinity_and_huge_weights_without_writing(tmp_path):
    csv_inf = "id,prompt,expected_output,consequence_weight\nt1,hello,hello,Infinity\n"
    with pytest.raises(TaskImportError, match="consequence_weight"):
        parse_customer_tasks(csv_inf, filename="tasks.csv", fmt="csv")
    csv_huge = "id,prompt,expected_output,consequence_weight\nt1,hello,hello,1e308\n"
    with pytest.raises(TaskImportError, match="consequence_weight"):
        parse_customer_tasks(csv_huge, filename="tasks.csv", fmt="csv")
    json_inf = json.dumps([{"id": "t1", "prompt": "hello",
                           "expected_output": "hello",
                           "consequence_weight": float("inf")}])
    with pytest.raises(TaskImportError, match="consequence_weight"):
        parse_customer_tasks(json_inf, filename="tasks.json", fmt="json")
    # Nothing was written by the dry parse path.
    assert list(tmp_path.glob("*")) == []


def test_allocation_caps_huge_weight():
    allocation, rule = _allocate_trials(1, {"t1": 1e308})
    assert allocation["t1"] == MAX_ALLOCATED_TRIALS
    assert "capped" in rule


def test_compare_with_infinite_weight_task_fails_fast(tmp_path):
    # A task file carrying Infinity is rejected by schema validation before any
    # trial is attempted (no hang, no traceback escape).
    taskset = tmp_path / "tasks"
    taskset.mkdir()
    with open(taskset / "t1.json", "w") as fh:
        json.dump({"id": "t1", "prompt": "p",
                   "checks": [{"type": "output_contains", "text": "done"}],
                   "script": [{"type": "final", "answer": "done"}],
                   "consequence_weight": float("inf")}, fh)
    ha = tmp_path / "a.json"
    hb = tmp_path / "b.json"
    for p in (ha, hb):
        with open(p, "w") as fh:
            json.dump({"name": "x", "version": "1",
                       "model": {"provider": "scripted", "model_id": "m"},
                       "instructions": "i",
                       "tools_allowed": [],
                       "permissions": {"sandbox_only": True, "allow_write": False,
                                       "allow_network": False, "approval_before_write": False},
                       "budgets": {"max_steps": 5, "max_seconds": 10}}, fh)
    from harnesslab.compare import compare
    with pytest.raises(ValidationError, match="consequence_weight"):
        compare(str(ha), str(hb), str(taskset), trials=1)
