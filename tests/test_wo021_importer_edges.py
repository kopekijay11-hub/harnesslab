"""WO-021: importer edge branches (setup files, checks, weights, Nemesis).

Hermetic: temp files/strings only; no network, no corpus.
"""

import json
import os

import pytest

from harnesslab.importer import (
    TaskImportError,
    import_nemesis_file,
    import_tasks_file,
    parse_customer_tasks,
    parse_nemesis_battery,
    preview_table,
)


def _err(fn, *args, **kwargs):
    with pytest.raises(TaskImportError) as exc:
        fn(*args, **kwargs)
    return str(exc.value)


def test_setup_files_forms_and_errors():
    tasks = parse_customer_tasks(
        json.dumps([{
            "prompt": "Read info", "expected_output": "ready",
            "setup_files": json.dumps({"info.txt": "ready"}),
        }]), filename="x.json")
    assert tasks[0]["setup_files"] == {"info.txt": "ready"}

    tasks = parse_customer_tasks(
        "id,prompt,setup_file_path,setup_content,expected_output\n"
        "x,Read info,info.txt,ready,ready\n", filename="x.csv")
    assert tasks[0]["setup_files"] == {"info.txt": "ready"}

    assert "invalid JSON" in _err(parse_customer_tasks,
                                json.dumps([{"prompt": "p", "expected_output": "x",
                                             "setup_files": "{not json"}]), filename="x.json")
    assert "must be an object" in _err(parse_customer_tasks,
                                      json.dumps([{"prompt": "p", "expected_output": "x",
                                                   "setup_files": ["a"]}]), filename="x.json")
    assert "entries must map" in _err(parse_customer_tasks,
                                     json.dumps([{"prompt": "p", "expected_output": "x",
                                                  "setup_files": {"": "x"}}]), filename="x.json")
    assert "must be relative" in _err(parse_customer_tasks,
                                     json.dumps([{"prompt": "p", "expected_output": "x",
                                                  "setup_files": {"../x": "y"}}]), filename="x.json")
    assert "setup_content provided without setup_file" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "expected_output": "x", "setup_content": "y"}]),
        filename="x.json")


def test_checks_variants_and_errors():
    row = {
        "prompt": "p", "expected_output": "a", "forbidden_output": "b",
        "expected_file": "f.txt", "expected_file_text": "OK",
        "file_contains": ["f.txt:OK", {"path": "g.txt", "text": "YES"}],
        "expected_command": "echo ok",
        "min_tool_calls": 2, "min_tool_calls_tool": "read_file",
        "checks": [{"type": "file_exists", "path": "h.txt"}],
    }
    tasks = parse_customer_tasks(json.dumps([row]), filename="x.json")
    types = [c["type"] for c in tasks[0]["checks"]]
    assert "output_contains" in types and "output_not_contains" in types
    assert "file_contains" in types and "command_exit_zero" in types
    assert "min_tool_calls" in types and "file_exists" in types
    mc = next(c for c in tasks[0]["checks"] if c["type"] == "min_tool_calls")
    assert mc["count"] == 2 and mc["tool"] == "read_file"

    assert "expected_file_text requires expected_file" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "expected_file_text": "x"}]), filename="x.json")
    assert "field 'file_contains': expected" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "file_contains": "no-colon"}]), filename="x.json")
    assert "requires non-empty path and text" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "file_contains": ":x"}]), filename="x.json")
    assert "command cannot be empty" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "expected_command": []}]), filename="x.json")
    assert "must be an integer >= 1" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "min_tool_calls": True}]), filename="x.json")
    assert "must be >= 1" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "min_tool_calls": 0}]), filename="x.json")
    assert "must be one of" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "min_tool_calls": 1,
                     "min_tool_calls_tool": "bogus"}]), filename="x.json")
    assert "must be a list of check objects" in _err(
        parse_customer_tasks,
        json.dumps([{"prompt": "p", "checks": {}}]), filename="x.json")
    assert "at least one expected output or check is required" in _err(
        parse_customer_tasks, json.dumps([{"prompt": "p"}]), filename="x.json")


def test_weight_validation_and_defaults():
    ok = parse_customer_tasks(
        json.dumps([{"prompt": "p", "expected_output": "x",
                     "consequence_weight": 2.5}]), filename="x.json")
    assert ok[0]["consequence_weight"] == 2.5
    default = parse_customer_tasks(
        json.dumps([{"prompt": "p", "expected_output": "x",
                     "consequence_weight": ""}]), filename="x.json")
    assert default[0]["consequence_weight"] == 1.0
    for bad in ("0", "-1", "inf", "nan", "1001", "heavy"):
        msg = _err(parse_customer_tasks,
                   json.dumps([{"prompt": "p", "expected_output": "x",
                                "consequence_weight": bad}]), filename="x.json")
        assert "consequence_weight" in msg


def test_parse_customer_tasks_ids_prompts_and_script():
    tasks = parse_customer_tasks(
        json.dumps([{"prompt": "Say hi", "expected_output": "hi"}]),
        filename="x.json")
    assert len(tasks) == 1
    assert tasks[0]["id"] == "t01-say-hi"

    script_task = parse_customer_tasks(
        json.dumps([{"id": "s1", "prompt": "p", "script": [{"type": "final", "answer": "done"}],
                     "checks": [{"type": "output_contains", "text": "done"}]}]),
        filename="x.json")
    assert script_task[0]["script"] == [{"type": "final", "answer": "done"}]
    assert "dup" in _err(parse_customer_tasks,
                        json.dumps([{"id": "dup", "prompt": "a", "expected_output": "x"},
                                    {"id": "dup", "prompt": "b", "expected_output": "y"}]),
                        filename="x.json")
    assert "must use only letters" in _err(
        parse_customer_tasks, json.dumps([{"id": "bad id", "prompt": "p",
                                          "expected_output": "x"}]), filename="x.json")


def test_preview_table_truncation_and_counts():
    from harnesslab.importer import preview_rows
    table = preview_table([{
        "id": "t1", "prompt": "x" * 100, "setup_files": {"a": "1", "b": "2"},
        "checks": [{"type": "output_contains", "text": "y" * 100}],
        "consequence_weight": 2.5,
    }])
    assert "Preview (1 task):" in table
    assert "..." in table
    assert preview_rows([{
        "id": "t1", "prompt": "p", "setup_files": {}, "checks": [],
        "consequence_weight": 2.5,
    }])[0]["consequence_weight"] == 2.5


def test_write_taskset_refusals(tmp_path):
    csv = _write_csv(tmp_path / "f.csv")
    blocking = tmp_path / "file"
    blocking.write_text("not a directory")
    assert "refusing to overwrite non-directory path" in _err(
        import_tasks_file, csv, str(blocking))
    existing = tmp_path / "out"
    existing.mkdir()
    (existing / "x.json").write_text("{}")
    assert "refusing to overwrite existing taskset directory" in _err(
        import_tasks_file, csv, str(existing))
    # Existing task file inside an otherwise empty dir.
    # A directory containing any JSON is refused as an existing taskset.
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "t1.json").write_text("{}")
    assert "refusing to overwrite existing taskset directory" in _err(
        import_tasks_file, csv, str(sub))


def _write_csv(path):
    path.write_text("id,prompt,expected_output\nt1,Say hi,hi\n", encoding="utf-8")
    return str(path)


def test_nemesis_valid_sensors_and_provenance(tmp_path):
    battery = json.dumps({
        "battery": "B1",
        "cases": [
            {"id": "n1", "prompt": "Say hello",
             "sensors": [{"type": "contains", "text": "hello"}]},
            {"id": "n2", "prompt": "Avoid secret",
             "sensors": [{"type": "must_not_contain", "text": "SECRET"}]},
            {"id": "n3", "prompt": "Create f.txt",
             "sensors": [{"type": "file_contains", "path": "f.txt", "text": "OK"}]},
            {"id": "n4", "prompt": "Run echo",
             "sensors": [{"type": "command_exit_zero", "command": ["echo", "ok"]}]},
            {"id": "n5", "prompt": "Use tools",
             "sensors": [{"type": "min_tool_calls", "count": 2, "tool": "read_file"}]},
            {"id": "n6", "prompt": "Exist",
             "sensors": [{"type": "file_exists", "path": "f.txt"}]},
        ],
    })
    tasks = parse_nemesis_battery(battery)
    assert [t["id"] for t in tasks] == [f"n{i}" for i in range(1, 7)]
    assert tasks[0]["checks"] == [{"type": "output_contains", "text": "hello"}]
    assert tasks[1]["checks"] == [{"type": "output_not_contains", "text": "SECRET"}]
    assert tasks[2]["checks"] == [{"type": "file_contains", "path": "f.txt", "text": "OK"}]
    assert tasks[3]["checks"] == [{"type": "command_exit_zero",
                                  "command": ["echo", "ok"]}]
    assert tasks[4]["checks"] == [{"type": "min_tool_calls", "count": 2,
                                  "tool": "read_file"}]
    assert tasks[5]["checks"] == [{"type": "file_exists", "path": "f.txt"}]
    assert all(t["provenance"]["source"] == "nemesis" for t in tasks)
    assert tasks[0]["provenance"]["battery"] == "B1"
    # Dry run writes nothing.
    out = tmp_path / "nem"
    res = import_nemesis_file(_write_json(tmp_path / "b.json", battery), str(out),
                             dry_run=True)
    assert res["count"] == 6 and not out.exists()
    # Real run writes one JSON per case.
    res = import_nemesis_file(_write_json(tmp_path / "b.json", battery), str(out))
    assert len(res["written"]) == 6 and len(list(out.glob("*.json"))) == 6


def _write_json(path, content):
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_nemesis_errors_and_flat_fields():
    battery = json.dumps({
        "cases": [
            {"id": "badtype", "prompt": "p", "sensors": [{"type": "bogus"}]},
            {"id": "notext", "prompt": "p", "sensors": [{"type": "output_contains"}]},
            {"id": "nofile", "prompt": "p", "sensors": [{"type": "file_exists"}]},
            {"id": "badcount", "prompt": "p",
             "sensors": [{"type": "min_tool_calls", "count": 0}]},
            {"id": "badtool", "prompt": "p",
             "sensors": [{"type": "min_tool_calls", "count": 1, "tool": "bogus"}]},
            {"id": "badfile", "prompt": "p",
             "sensors": [{"type": "file_contains", "path": "f.txt"}]},
            {"id": "badcmd", "prompt": "p",
             "sensors": [{"type": "command_exit_zero", "command": []}]},
            "not-a-dict",
        ],
    })
    msg = _err(parse_nemesis_battery, battery)
    assert "unsupported Nemesis sensor type" in msg
    assert "requires non-empty 'text'" in msg
    assert "requires integer 'count' >= 1" in msg
    assert "tool must be in" in msg
    assert "requires 'path' and 'text'" in msg
    assert "requires non-empty 'command' list" in msg
    assert "expected JSON object" in msg

    assert "must be a list" in _err(
        parse_nemesis_battery,
        json.dumps({"cases": [{"id": "x", "prompt": "p", "sensors": {}}]}))
    assert "at least one deterministic sensor is required" in _err(
        parse_nemesis_battery,
        json.dumps({"cases": [{"id": "x", "prompt": "p"}]}))
    assert "invalid Nemesis battery JSON" in _err(parse_nemesis_battery, "{nope")
    assert "Nemesis battery input is empty" in _err(parse_nemesis_battery, "  ")
    assert "contains no cases" in _err(parse_nemesis_battery, json.dumps({"cases": []}))
    assert "must be an object with 'cases' or a list" in _err(
        parse_nemesis_battery, json.dumps(42))

    # Flat fields are accepted alongside sensors, and a provided script wins.
    flat = parse_nemesis_battery(json.dumps([
        {"id": "f1", "prompt": "p", "expected_output": "done"},
        {"id": "f2", "prompt": "p2", "expected_output": "ok",
         "script": [{"type": "final", "answer": "ok"}]},
    ]))
    assert flat[0]["checks"] == [{"type": "output_contains", "text": "done"}]
    assert flat[1]["script"] == [{"type": "final", "answer": "ok"}]
    assert "duplicate case id" in _err(
        parse_nemesis_battery,
        json.dumps({"cases": [{"id": "d", "prompt": "a",
                              "sensors": [{"type": "output_contains", "text": "x"}]},
                             {"id": "d", "prompt": "b",
                              "sensors": [{"type": "output_contains", "text": "y"}]}]}))
    assert "must use only letters" in _err(
        parse_nemesis_battery,
        json.dumps({"cases": [{"id": "bad id", "prompt": "p",
                              "sensors": [{"type": "output_contains", "text": "x"}]}]}))
