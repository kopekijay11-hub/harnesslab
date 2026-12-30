"""Hermetic tests for WO-008: customer task import (CLI, UI, formats, 12/12 scripted compare)."""

import json
import os
import shutil

import pytest

import harnesslab.compare as compare_mod
import harnesslab.runner as runner_mod
from harnesslab.cli import main as cli_main
from harnesslab.compare import compare
from harnesslab.config import load_task_set
from harnesslab.importer import TaskImportError, import_tasks_file, parse_customer_tasks, preview_table
from tests.test_ui_server import _request, _start_server


def test_parse_csv_json_markdown_formats():
    csv_text = (
        "id,prompt,setup_file,setup_content,expected_output,forbidden_output\n"
        "c1,Read a.txt and answer.,a.txt,hello 42,hello 42,SECRET\n"
    )
    csv_tasks = parse_customer_tasks(csv_text, filename="tasks.csv")
    assert len(csv_tasks) == 1
    assert csv_tasks[0]["id"] == "c1"
    assert csv_tasks[0]["setup_files"] == {"a.txt": "hello 42"}
    assert csv_tasks[0]["checks"] == [
        {"type": "output_contains", "text": "hello 42"},
        {"type": "output_not_contains", "text": "SECRET"},
    ]

    json_text = json.dumps([
        {
            "id": "j1",
            "prompt": "Create out.txt with OK.",
            "expected_file": "out.txt",
            "expected_file_text": "OK",
            "expected_command": "python3 --version",
        }
    ])
    json_tasks = parse_customer_tasks(json_text, filename="tasks.json")
    assert len(json_tasks) == 1
    assert json_tasks[0]["checks"] == [
        {"type": "file_contains", "path": "out.txt", "text": "OK"},
        {"type": "command_exit_zero", "command": ["python3", "--version"]},
    ]

    md_table = (
        "| id | prompt | expected_file | min_tool_calls |\n"
        "| --- | --- | --- | --- |\n"
        "| m1 | Create flag.txt | flag.txt | 2 |\n"
    )
    md_tasks = parse_customer_tasks(md_table, filename="tasks.md")
    assert len(md_tasks) == 1
    assert md_tasks[0]["checks"] == [
        {"type": "file_exists", "path": "flag.txt"},
        {"type": "min_tool_calls", "count": 2},
    ]

    md_list = (
        "## ml1\n"
        "- **prompt**: Read info.txt and reply.\n"
        "- **setup_file**: info.txt\n"
        "- **setup_content**: ready\n"
        "- **expected_output**: ready\n"
    )
    md_list_tasks = parse_customer_tasks(md_list, filename="list.md")
    assert len(md_list_tasks) == 1
    assert md_list_tasks[0]["id"] == "ml1"
    assert md_list_tasks[0]["setup_files"] == {"info.txt": "ready"}
    assert md_list_tasks[0]["checks"] == [{"type": "output_contains", "text": "ready"}]


def test_validation_errors_name_row_and_field():
    bad_csv = (
        "id,prompt,expected_output\n"
        "ok1,Valid prompt,Valid out\n"
        "bad2,,Missing prompt\n"
        "bad3,No checks here,\n"
    )
    with pytest.raises(TaskImportError) as exc_info:
        parse_customer_tasks(bad_csv, filename="bad.csv")
    msg = str(exc_info.value)
    assert "row 2" in msg and "field 'prompt'" in msg
    assert "row 3" in msg and "field 'expected_output'" in msg

    dup_json = json.dumps([
        {"id": "dup", "prompt": "First", "expected_output": "A"},
        {"id": "dup", "prompt": "Second", "expected_output": "B"},
    ])
    with pytest.raises(TaskImportError) as dup_exc:
        parse_customer_tasks(dup_json, filename="dup.json")
    assert "row 2" in str(dup_exc.value) and "field 'id'" in str(dup_exc.value)

    escape_json = json.dumps([
        {"id": "esc", "prompt": "Read", "setup_files": {"../etc/passwd": "x"}, "expected_output": "x"}
    ])
    with pytest.raises(TaskImportError) as esc_exc:
        parse_customer_tasks(escape_json, filename="esc.json")
    assert "row 1" in str(esc_exc.value) and "field 'setup_files'" in str(esc_exc.value)


def test_cli_import_tasks_preview_and_refuse_overwrite(tmp_path, capsys):
    src_file = tmp_path / "cust.csv"
    src_file.write_text(
        "id,prompt,expected_output\nt1,Say hello,hello\nt2,Say bye,bye\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "taskset"

    rc = cli_main(["import-tasks", str(src_file), "--out", str(out_dir)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Preview (2 tasks):" in captured.out
    assert "t1" in captured.out and "t2" in captured.out
    assert "imported 2 task(s)" in captured.out

    loaded = load_task_set(str(out_dir))
    assert [t.id for t in loaded] == ["t1", "t2"]

    # Refuses overwrite on second run
    rc2 = cli_main(["import-tasks", str(src_file), "--out", str(out_dir)])
    assert rc2 == 1
    err = capsys.readouterr().err
    assert "refusing to overwrite" in err


def test_ui_import_preview_save_and_compare(tmp_path, monkeypatch):
    # Copy examples/bare.json and examples/guarded.json into temp project root
    ex_dir = tmp_path / "examples"
    ex_dir.mkdir()
    shutil.copy("examples/bare.json", ex_dir / "bare.json")
    shutil.copy("examples/guarded.json", ex_dir / "guarded.json")
    (tmp_path / "tasks").mkdir()

    server, port, token, _ = _start_server(tmp_path, monkeypatch)
    try:
        csv_body = "id,prompt,expected_output\nu1,Reply pong,pong\n"

        # 1. Preview valid
        code, prev = _request(port, token, "POST", "/api/import/preview", {
            "content": csv_body, "format": "csv"
        })
        assert code == 200
        assert prev["count"] == 1
        assert prev["tasks"][0]["id"] == "u1"

        # 2. Preview invalid names row and field
        code, bad = _request(port, token, "POST", "/api/import/preview", {
            "content": "id,prompt,expected_output\nu1,,pong\n", "format": "csv"
        })
        assert code == 400
        assert "row 1" in bad["error"] and "field 'prompt'" in bad["error"]

        # 3. Save taskset
        code, saved = _request(port, token, "POST", "/api/import/save", {
            "name": "Customer Alpha", "content": csv_body, "format": "csv"
        })
        assert code == 200
        assert saved["path"] == "tasks/customer-alpha"
        assert saved["count"] == 1

        # 4. Refuse overwrite
        code, dup = _request(port, token, "POST", "/api/import/save", {
            "name": "Customer Alpha", "content": csv_body, "format": "csv"
        })
        assert code == 400
        assert "refusing to overwrite" in dup["error"]

        # 5. Selectable in /api/tasksets and runnable in /api/compare
        code, ts_res = _request(port, token, "GET", "/api/tasksets")
        assert code == 200
        assert any(t["path"] == "tasks/customer-alpha" for t in ts_res["tasksets"])

        code, cmp_res = _request(port, token, "POST", "/api/compare", {
            "harness_a": "examples/bare.json",
            "harness_b": "examples/guarded.json",
            "taskset": "tasks/customer-alpha",
        })
        assert code == 200
        assert cmp_res["a"]["passed"] == 1
        assert cmp_res["b"]["passed"] == 1
    finally:
        server.shutdown()


def test_sample_customer_file_12_of_12_scripted_compare(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_mod, "RESULTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(compare_mod, "RESULTS_DIR", str(tmp_path / "runs"))

    out_dir = tmp_path / "customer-sample"
    res = import_tasks_file("examples/customer-tasks-sample.csv", str(out_dir))
    assert res["count"] == 12
    assert "Preview (12 tasks):" in res["preview"]

    report_dir = compare("examples/bare.json", "examples/guarded.json", str(out_dir))
    with open(os.path.join(report_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        report = json.load(fh)

    assert report["a"]["passed"] == 12
    assert report["a"]["measured"] == 12
    assert report["a"]["unmeasured"] == 0
    assert report["b"]["passed"] == 12
    assert report["b"]["measured"] == 12
    assert report["b"]["unmeasured"] == 0
