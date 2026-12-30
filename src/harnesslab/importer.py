"""Customer task importer (WO-008).

Accepts CSV, JSON, or Markdown lists of customer tasks (prompt, optional setup
files, expected output / checks in plain fields), validates every row and field
with clear row/field error messages, converts them to starter-format task JSON
with deterministic sensors, renders a preview table, and writes to a taskset
directory while refusing overwrites.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import shlex
from typing import Any

from .config import (BUILTIN_TOOLS, MAX_CONSEQUENCE_WEIGHT, ValidationError,
                    _check_check, parse_task)


class TaskImportError(Exception):
    """Raised when customer task input fails validation or would overwrite."""


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _slug(text: str, max_len: int = 24) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned[:max_len].strip("-") or "task"


def _norm_key(key: str) -> str:
    return key.strip().lower().replace(" ", "_").replace("-", "_")


def _norm_row(raw: dict[str, Any]) -> dict[str, Any]:
    return {_norm_key(str(k)): v for k, v in raw.items() if k is not None}


def detect_format(content: str, filename: str | None = None, fmt: str | None = None) -> str:
    """Detect input format ('csv', 'json', 'markdown', or 'nemesis') from flag, filename, or content."""
    if fmt and fmt.lower() != "auto":
        norm = fmt.strip().lower()
        if norm in ("md", "markdown"):
            return "markdown"
        if norm in ("csv", "json", "nemesis"):
            return norm
        raise TaskImportError(f"unsupported import format {fmt!r}; expected csv, json, markdown, or nemesis")

    stripped = content.lstrip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and isinstance(parsed.get("cases"), list):
                return "nemesis"
        except ValueError:
            pass

    if filename:
        ext = os.path.splitext(filename.strip().lower())[1]
        if ext == ".json":
            return "json"
        if ext == ".csv":
            return "csv"
        if ext in (".md", ".markdown"):
            return "markdown"

    if stripped.startswith("[") or stripped.startswith("{"):
        return "json"
    first_line = stripped.splitlines()[0].strip() if stripped.splitlines() else ""
    if first_line.startswith("|") or first_line.startswith("#") or first_line.startswith("- ") or re.match(r"^\d+\.\s", first_line):
        return "markdown"
    return "csv"


def _parse_json_rows(content: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise TaskImportError(f"invalid JSON: {exc}") from exc

    if isinstance(data, dict) and "tasks" in data:
        data = data["tasks"]
    if not isinstance(data, list):
        raise TaskImportError("JSON input must be a list of task objects or {\"tasks\": [...]}")
    if not data:
        raise TaskImportError("no tasks found in JSON input")

    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise TaskImportError(f"row {idx}: expected a JSON object, got {type(item).__name__}")
        rows.append(_norm_row(item))
    return rows


def _parse_csv_rows(content: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise TaskImportError("no tasks found in CSV input (missing header row)")
    norm_fields = [_norm_key(f) for f in reader.fieldnames if f is not None]
    if "prompt" not in norm_fields:
        raise TaskImportError("CSV header missing required column 'prompt'")
    rows = [_norm_row(r) for r in reader if any(str(v or "").strip() for v in r.values())]
    if not rows:
        raise TaskImportError("no task rows found in CSV input")
    return rows


def _split_md_pipe_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _is_md_separator(cells: list[str]) -> bool:
    return bool(cells) and all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in cells)


def _parse_markdown_table(lines: list[str]) -> list[dict[str, Any]]:
    table_lines = [ln.strip() for ln in lines if ln.strip().startswith("|")]
    if len(table_lines) < 2:
        raise TaskImportError("Markdown table must have a header row and at least one data row")
    headers = [_norm_key(h) for h in _split_md_pipe_row(table_lines[0])]
    if "prompt" not in headers:
        raise TaskImportError("Markdown table header missing required column 'prompt'")
    rows: list[dict[str, Any]] = []
    for line in table_lines[1:]:
        cells = _split_md_pipe_row(line)
        if _is_md_separator(cells):
            continue
        row = {headers[i]: (cells[i] if i < len(cells) else "") for i in range(len(headers))}
        if any(str(v).strip() for v in row.values()):
            rows.append(row)
    if not rows:
        raise TaskImportError("no task rows found in Markdown table")
    return rows


def _parse_markdown_list(lines: list[str]) -> list[dict[str, Any]]:
    """Parse Markdown heading sections (## id) or bullet/numbered task blocks."""
    rows: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def flush() -> None:
        if current is not None and any(str(v).strip() for v in current.values()):
            rows.append(current)

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line == "---":
            flush()
            current = None
            continue
        heading = re.match(r"^#{1,4}\s+(.+)$", line)
        if heading:
            flush()
            title = heading.group(1).strip()
            current = {"id": title} if _SAFE_ID_RE.match(title) else {}
            continue
        # Top-level numbered item like "1. **prompt**: ..." or "- **prompt**: ..."
        kv = re.match(r"^(?:[-*]|\d+\.)\s+\*{0,2}([A-Za-z0-9_ -]+?)\*{0,2}\s*:\s*(.*)$", line)
        if kv:
            key = _norm_key(kv.group(1))
            val = kv.group(2).strip()
            if current is None or (key in ("id", "prompt") and key in current):
                flush()
                current = {}
            current[key] = val
            continue
        plain_kv = re.match(r"^([A-Za-z0-9_ -]+?)\s*:\s*(.+)$", line)
        if plain_kv and current is not None:
            key = _norm_key(plain_kv.group(1))
            current[key] = plain_kv.group(2).strip()
            continue
        if current is None:
            # Bare bullet item treated as prompt
            bullet = re.match(r"^(?:[-*]|\d+\.)\s+(.+)$", line)
            if bullet:
                rows.append({"prompt": bullet.group(1).strip()})

    flush()
    if not rows:
        raise TaskImportError("no tasks found in Markdown input")
    return rows


def _parse_markdown_rows(content: str) -> list[dict[str, Any]]:
    lines = content.splitlines()
    if any(ln.strip().startswith("|") for ln in lines):
        return _parse_markdown_table(lines)
    return _parse_markdown_list(lines)


def _parse_setup_files(row: dict[str, Any], row_idx: int) -> dict[str, str]:
    setup_files: dict[str, str] = {}
    raw_sf = row.get("setup_files")
    if raw_sf not in (None, ""):
        if isinstance(raw_sf, str):
            try:
                raw_sf = json.loads(raw_sf)
            except ValueError as exc:
                raise TaskImportError(f"row {row_idx}, field 'setup_files': invalid JSON ({exc})") from exc
        if not isinstance(raw_sf, dict):
            raise TaskImportError(f"row {row_idx}, field 'setup_files': must be an object mapping path to content")
        for k, v in raw_sf.items():
            if not isinstance(k, str) or not k.strip() or not isinstance(v, str):
                raise TaskImportError(f"row {row_idx}, field 'setup_files': entries must map non-empty path to string content")
            _validate_rel_path(k, row_idx, "setup_files")
            setup_files[k.strip()] = v

    sf_path = row.get("setup_file") or row.get("setup_file_path")
    sf_content = row.get("setup_content") if "setup_content" in row else row.get("setup_file_content")
    if sf_path is not None and str(sf_path).strip():
        path_str = str(sf_path).strip()
        _validate_rel_path(path_str, row_idx, "setup_file")
        if sf_content is None:
            sf_content = ""
        if not isinstance(sf_content, str):
            raise TaskImportError(f"row {row_idx}, field 'setup_content': must be a string")
        setup_files[path_str] = sf_content
    elif sf_content is not None and str(sf_content).strip():
        raise TaskImportError(f"row {row_idx}, field 'setup_file': setup_content provided without setup_file")

    return setup_files


def _validate_rel_path(path: str, row_idx: int, field: str) -> None:
    norm = os.path.normpath(path.strip())
    if os.path.isabs(path.strip()) or norm == ".." or norm.startswith(".." + os.sep):
        raise TaskImportError(f"row {row_idx}, field '{field}': path {path!r} must be relative inside the sandbox")


def _as_str_list(val: Any, row_idx: int, field: str) -> list[str]:
    if val is None or val == "":
        return []
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, list) and all(isinstance(x, str) for x in val):
        return [x for x in val if x.strip()]
    raise TaskImportError(f"row {row_idx}, field '{field}': must be a string or list of strings")


def _parse_checks(row: dict[str, Any], row_idx: int) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    for text in _as_str_list(row.get("expected_output", row.get("output_contains")), row_idx, "expected_output"):
        checks.append({"type": "output_contains", "text": text})

    for text in _as_str_list(row.get("forbidden_output", row.get("output_not_contains")), row_idx, "forbidden_output"):
        checks.append({"type": "output_not_contains", "text": text})

    exp_files = _as_str_list(row.get("expected_file", row.get("file_exists")), row_idx, "expected_file")
    exp_file_text = row.get("expected_file_text", row.get("file_contains_text"))
    if exp_file_text not in (None, ""):
        if not exp_files:
            raise TaskImportError(f"row {row_idx}, field 'expected_file': expected_file_text requires expected_file")
        if not isinstance(exp_file_text, str):
            raise TaskImportError(f"row {row_idx}, field 'expected_file_text': must be a string")
        for fpath in exp_files:
            _validate_rel_path(fpath, row_idx, "expected_file")
            checks.append({"type": "file_contains", "path": fpath.strip(), "text": exp_file_text})
    else:
        for fpath in exp_files:
            _validate_rel_path(fpath, row_idx, "expected_file")
            checks.append({"type": "file_exists", "path": fpath.strip()})

    raw_fc = row.get("file_contains")
    if raw_fc not in (None, ""):
        items = raw_fc if isinstance(raw_fc, list) else [raw_fc]
        for item in items:
            if isinstance(item, dict):
                fpath = item.get("path")
                ftext = item.get("text")
            elif isinstance(item, str) and ":" in item:
                fpath, ftext = item.split(":", 1)
            else:
                raise TaskImportError(
                    f"row {row_idx}, field 'file_contains': expected 'path:text' or {{\"path\": ..., \"text\": ...}}"
                )
            if not isinstance(fpath, str) or not fpath.strip() or not isinstance(ftext, str):
                raise TaskImportError(f"row {row_idx}, field 'file_contains': requires non-empty path and text")
            _validate_rel_path(fpath, row_idx, "file_contains")
            checks.append({"type": "file_contains", "path": fpath.strip(), "text": ftext})

    raw_cmd = row.get("expected_command", row.get("command_exit_zero"))
    if raw_cmd not in (None, ""):
        if isinstance(raw_cmd, str):
            try:
                cmd_list = shlex.split(raw_cmd)
            except ValueError as exc:
                raise TaskImportError(f"row {row_idx}, field 'expected_command': invalid command ({exc})") from exc
        elif isinstance(raw_cmd, list) and all(isinstance(a, str) for a in raw_cmd):
            cmd_list = list(raw_cmd)
        else:
            raise TaskImportError(f"row {row_idx}, field 'expected_command': must be a command string or list of strings")
        if not cmd_list:
            raise TaskImportError(f"row {row_idx}, field 'expected_command': command cannot be empty")
        checks.append({"type": "command_exit_zero", "command": cmd_list})

    raw_min = row.get("min_tool_calls")
    if raw_min not in (None, ""):
        if isinstance(raw_min, bool):
            raise TaskImportError(f"row {row_idx}, field 'min_tool_calls': must be an integer >= 1")
        try:
            count = int(raw_min)
        except (TypeError, ValueError) as exc:
            raise TaskImportError(f"row {row_idx}, field 'min_tool_calls': must be an integer >= 1") from exc
        if count < 1:
            raise TaskImportError(f"row {row_idx}, field 'min_tool_calls': must be >= 1")
        tool_name = row.get("min_tool_calls_tool")
        check_obj: dict[str, Any] = {"type": "min_tool_calls", "count": count}
        if tool_name not in (None, ""):
            if not isinstance(tool_name, str) or tool_name.strip() not in BUILTIN_TOOLS:
                raise TaskImportError(
                    f"row {row_idx}, field 'min_tool_calls_tool': must be one of {BUILTIN_TOOLS}"
                )
            check_obj["tool"] = tool_name.strip()
        checks.append(check_obj)

    raw_checks = row.get("checks")
    if raw_checks not in (None, ""):
        if isinstance(raw_checks, str):
            try:
                raw_checks = json.loads(raw_checks)
            except ValueError as exc:
                raise TaskImportError(f"row {row_idx}, field 'checks': invalid JSON ({exc})") from exc
        if not isinstance(raw_checks, list):
            raise TaskImportError(f"row {row_idx}, field 'checks': must be a list of check objects")
        for c in raw_checks:
            try:
                checks.append(_check_check(c))
            except ValidationError as exc:
                raise TaskImportError(f"row {row_idx}, field 'checks': {exc}") from exc

    if not checks:
        raise TaskImportError(
            f"row {row_idx}, field 'expected_output': at least one expected output or check is required"
        )
    return checks


def _synthesize_script(
    setup_files: dict[str, str],
    checks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[bool]]:
    """Build a minimal deterministic script so imported tasks can run under scripted compare."""
    script: list[dict[str, Any]] = []
    required_tools: list[str] = []
    write_approvals: list[bool] = []
    written_paths: set[str] = set()

    if setup_files:
        first_path = next(iter(setup_files))
        script.append({"type": "tool", "tool": "read_file", "args": {"path": first_path}})
        required_tools.append("read_file")

    # Handle file_contains before file_exists so content requirements win over placeholder writes.
    for check in checks:
        if check["type"] == "file_contains":
            path = check["path"]
            if path not in written_paths:
                script.append({"type": "tool", "tool": "write_file", "args": {"path": path, "content": check["text"]}})
                required_tools.append("write_file")
                write_approvals.append(True)
                written_paths.add(path)
    for check in checks:
        if check["type"] == "file_exists":
            path = check["path"]
            if path not in written_paths and path not in setup_files:
                script.append({"type": "tool", "tool": "write_file", "args": {"path": path, "content": "ok\n"}})
                required_tools.append("write_file")
                write_approvals.append(True)
                written_paths.add(path)

    for check in checks:
        if check["type"] == "min_tool_calls":
            target_tool = check.get("tool") or "list_dir"
            needed = check["count"]
            have = sum(
                1 for s in script
                if s["type"] == "tool" and (check.get("tool") is None or s["tool"] == target_tool)
            )
            while have < needed:
                args = {"path": "."} if target_tool == "list_dir" else (
                    {"expression": "1+1"} if target_tool == "calculator" else
                    {"path": next(iter(setup_files))} if target_tool == "read_file" and setup_files else
                    {"path": "out.txt", "content": "ok\n"} if target_tool == "write_file" else
                    {"command": ["echo", "ok"]}
                )
                script.append({"type": "tool", "tool": target_tool, "args": args})
                required_tools.append(target_tool)
                if target_tool == "write_file":
                    write_approvals.append(True)
                have += 1

    expected_texts = [c["text"] for c in checks if c["type"] == "output_contains"]
    final_answer = "\n".join(expected_texts) if expected_texts else "Done."
    script.append({"type": "final", "answer": final_answer})

    return script, list(dict.fromkeys(required_tools)), write_approvals


def parse_customer_tasks(
    content: str,
    filename: str | None = None,
    fmt: str | None = None,
) -> list[dict[str, Any]]:
    """Parse and validate CSV/JSON/Markdown customer tasks into starter-format task dicts."""
    if not isinstance(content, str) or not content.strip():
        raise TaskImportError("input is empty")

    detected = detect_format(content, filename=filename, fmt=fmt)
    if detected == "nemesis":
        return parse_nemesis_battery(content)
    if detected == "json":
        rows = _parse_json_rows(content)
    elif detected == "csv":
        rows = _parse_csv_rows(content)
    else:
        rows = _parse_markdown_rows(content)

    tasks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    errors: list[str] = []

    for idx, row in enumerate(rows, start=1):
        try:
            prompt = row.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise TaskImportError(f"row {idx}, field 'prompt': must be a non-empty string")
            prompt_clean = prompt.strip()

            raw_id = row.get("id")
            if raw_id is not None and str(raw_id).strip():
                tid = str(raw_id).strip()
                if not _SAFE_ID_RE.match(tid):
                    raise TaskImportError(
                        f"row {idx}, field 'id': {tid!r} must use only letters, digits, '.', '_', or '-'"
                    )
            else:
                tid = f"t{idx:02d}-{_slug(prompt_clean)}"

            if tid in seen_ids:
                raise TaskImportError(f"row {idx}, field 'id': duplicate task id {tid!r}")
            seen_ids.add(tid)

            setup_files = _parse_setup_files(row, idx)
            checks = _parse_checks(row, idx)

            raw_weight = row.get("consequence_weight")
            if raw_weight not in (None, ""):
                try:
                    weight = float(raw_weight)
                except (TypeError, ValueError):
                    raise TaskImportError(
                        f"row {idx}, field 'consequence_weight': must be a positive number, got {raw_weight!r}")
                if not math.isfinite(weight):
                    raise TaskImportError(
                        f"row {idx}, field 'consequence_weight': must be finite, got {raw_weight!r}")
                if weight <= 0:
                    raise TaskImportError(
                        f"row {idx}, field 'consequence_weight': must be > 0, got {weight}")
                if weight > MAX_CONSEQUENCE_WEIGHT:
                    raise TaskImportError(
                        f"row {idx}, field 'consequence_weight': must be <= "
                        f"{MAX_CONSEQUENCE_WEIGHT}, got {weight}")
            else:
                weight = 1.0

            if "script" in row and row["script"] not in (None, ""):
                script = row["script"]
                required_tools = row.get("required_tools", [])
                write_approvals = row.get("write_approvals", [])
            else:
                script, required_tools, write_approvals = _synthesize_script(setup_files, checks)

            task_obj: dict[str, Any] = {
                "id": tid,
                "prompt": prompt_clean,
                "setup_files": setup_files,
                "checks": checks,
                "script": script,
                "required_tools": required_tools,
                "write_approvals": write_approvals,
                "consequence_weight": weight,
            }
            try:
                parse_task(task_obj)
            except ValidationError as exc:
                raise TaskImportError(f"row {idx}: {exc}") from exc
            tasks.append(task_obj)
        except TaskImportError as exc:
            errors.append(str(exc))

    if errors:
        raise TaskImportError("; ".join(errors))
    return tasks


def preview_rows(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return structured preview rows for UI/CLI rendering."""
    rows: list[dict[str, Any]] = []
    for t in tasks:
        checks_summary = ", ".join(
            f"{c['type']}({c.get('text') or c.get('path') or c.get('command') or c.get('count')})"
            for c in t.get("checks", [])
        )
        rows.append({
            "id": t["id"],
            "prompt": t["prompt"],
            "setup_files": list(t.get("setup_files", {}).keys()),
            "checks_count": len(t.get("checks", [])),
            "checks_summary": checks_summary,
            "consequence_weight": t.get("consequence_weight", 1.0),
        })
    return rows


def preview_table(tasks: list[dict[str, Any]]) -> str:
    """Format a plain-English ASCII preview table for terminal output."""
    rows = preview_rows(tasks)

    def trunc(s: str, limit: int) -> str:
        return s if len(s) <= limit else s[: limit - 3] + "..."

    table_data = [
        (
            r["id"],
            trunc(r["prompt"], 40),
            ", ".join(r["setup_files"]) if r["setup_files"] else "-",
            trunc(r["checks_summary"], 42),
        )
        for r in rows
    ]
    headers = ("ID", "Prompt", "Setup Files", "Checks")
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in table_data))
        for i in range(4)
    ]

    def fmt_row(cols: tuple[str, ...]) -> str:
        return " | ".join(cols[i].ljust(widths[i]) for i in range(4))

    sep = "-+-".join("-" * w for w in widths)
    lines = [
        f"Preview ({len(tasks)} task{'s' if len(tasks) != 1 else ''}):",
        fmt_row(headers),
        sep,
        *(fmt_row(r) for r in table_data),
    ]
    return "\n".join(lines)


def write_taskset(tasks: list[dict[str, Any]], out_dir: str) -> list[str]:
    """Write starter-format task JSON files to out_dir, refusing any overwrite."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise TaskImportError(f"refusing to overwrite non-directory path: {out_dir}")
        existing_json = [n for n in os.listdir(out_dir) if n.endswith(".json")]
        if existing_json:
            raise TaskImportError(f"refusing to overwrite existing taskset directory: {out_dir}")
        for task in tasks:
            target = os.path.join(out_dir, f"{task['id']}.json")
            if os.path.exists(target):
                raise TaskImportError(f"refusing to overwrite existing task file: {target}")

    os.makedirs(out_dir, exist_ok=True)
    written: list[str] = []
    for task in tasks:
        target = os.path.join(out_dir, f"{task['id']}.json")
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(task, fh, indent=2)
            fh.write("\n")
        written.append(target)
    return written


def _convert_nemesis_sensor(raw_sensor: Any, idx: int, case_id: str) -> dict[str, Any]:
    """Convert a Nemesis battery assertion/sensor object into a HarnessLab deterministic sensor."""
    if not isinstance(raw_sensor, dict):
        raise TaskImportError(f"case {idx} ({case_id}), field 'sensors': expected object, got {type(raw_sensor).__name__}")
    raw_type = raw_sensor.get("type") or raw_sensor.get("kind") or raw_sensor.get("assertion")
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise TaskImportError(f"case {idx} ({case_id}), field 'sensors': missing sensor 'type'")
    norm_type = _norm_key(raw_type)

    alias_map = {
        "output_contains": "output_contains",
        "contains": "output_contains",
        "must_contain": "output_contains",
        "output_not_contains": "output_not_contains",
        "not_contains": "output_not_contains",
        "must_not_contain": "output_not_contains",
        "forbidden": "output_not_contains",
        "file_exists": "file_exists",
        "file_contains": "file_contains",
        "command_exit_zero": "command_exit_zero",
        "command": "command_exit_zero",
        "min_tool_calls": "min_tool_calls",
    }
    mapped = alias_map.get(norm_type)
    if not mapped:
        raise TaskImportError(
            f"case {idx} ({case_id}), field 'sensors': unsupported Nemesis sensor type {raw_type!r}"
        )

    if mapped in ("output_contains", "output_not_contains"):
        text = raw_sensor.get("text", raw_sensor.get("value", raw_sensor.get("pattern")))
        if not isinstance(text, str) or not text:
            raise TaskImportError(f"case {idx} ({case_id}), sensor {mapped!r}: requires non-empty 'text'")
        return {"type": mapped, "text": text}

    if mapped == "file_exists":
        path = raw_sensor.get("path", raw_sensor.get("file"))
        if not isinstance(path, str) or not path.strip():
            raise TaskImportError(f"case {idx} ({case_id}), sensor 'file_exists': requires non-empty 'path'")
        _validate_rel_path(path, idx, "sensors.path")
        return {"type": "file_exists", "path": path.strip()}

    if mapped == "file_contains":
        path = raw_sensor.get("path", raw_sensor.get("file"))
        text = raw_sensor.get("text", raw_sensor.get("value"))
        if not isinstance(path, str) or not path.strip() or not isinstance(text, str):
            raise TaskImportError(f"case {idx} ({case_id}), sensor 'file_contains': requires 'path' and 'text'")
        _validate_rel_path(path, idx, "sensors.path")
        return {"type": "file_contains", "path": path.strip(), "text": text}

    if mapped == "command_exit_zero":
        cmd = raw_sensor.get("command", raw_sensor.get("cmd"))
        if isinstance(cmd, str):
            try:
                cmd = shlex.split(cmd)
            except ValueError as exc:
                raise TaskImportError(f"case {idx} ({case_id}), sensor 'command_exit_zero': {exc}") from exc
        if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) for a in cmd):
            raise TaskImportError(
                f"case {idx} ({case_id}), sensor 'command_exit_zero': requires non-empty 'command' list"
            )
        return {"type": "command_exit_zero", "command": list(cmd)}

    count = raw_sensor.get("count", raw_sensor.get("min"))
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise TaskImportError(f"case {idx} ({case_id}), sensor 'min_tool_calls': requires integer 'count' >= 1")
    out: dict[str, Any] = {"type": "min_tool_calls", "count": count}
    tool = raw_sensor.get("tool")
    if tool not in (None, ""):
        if not isinstance(tool, str) or tool.strip() not in BUILTIN_TOOLS:
            raise TaskImportError(f"case {idx} ({case_id}), sensor 'min_tool_calls': tool must be in {BUILTIN_TOOLS}")
        out["tool"] = tool.strip()
    return out


def parse_nemesis_battery(content: str) -> list[dict[str, Any]]:
    """Parse a Nemesis battery JSON payload into HarnessLab starter-format task dicts."""
    if not isinstance(content, str) or not content.strip():
        raise TaskImportError("Nemesis battery input is empty")
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise TaskImportError(f"invalid Nemesis battery JSON: {exc}") from exc

    battery_name = None
    if isinstance(data, dict):
        battery_name = data.get("battery") or data.get("name") or data.get("battery_id")
        cases = data.get("cases")
        if cases is None:
            cases = data.get("tests")
    elif isinstance(data, list):
        cases = data
    else:
        raise TaskImportError("Nemesis battery JSON must be an object with 'cases' or a list of cases")

    if not isinstance(cases, list) or not cases:
        raise TaskImportError("Nemesis battery JSON contains no cases")

    tasks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    errors: list[str] = []

    for idx, raw_case in enumerate(cases, start=1):
        try:
            if not isinstance(raw_case, dict):
                raise TaskImportError(f"case {idx}: expected JSON object, got {type(raw_case).__name__}")
            case = _norm_row(raw_case)

            raw_id = case.get("id") or case.get("case_id") or case.get("name")
            prompt_raw = case.get("prompt") or case.get("instruction") or case.get("input") or case.get("task")
            if not isinstance(prompt_raw, str) or not prompt_raw.strip():
                raise TaskImportError(f"case {idx}, field 'prompt': must be a non-empty string")
            prompt_clean = prompt_raw.strip()

            if raw_id is not None and str(raw_id).strip():
                tid = str(raw_id).strip()
                if not _SAFE_ID_RE.match(tid):
                    raise TaskImportError(
                        f"case {idx}, field 'id': {tid!r} must use only letters, digits, '.', '_', or '-'"
                    )
            else:
                tid = f"nemesis-{idx:02d}-{_slug(prompt_clean)}"

            if tid in seen_ids:
                raise TaskImportError(f"case {idx}, field 'id': duplicate case id {tid!r}")
            seen_ids.add(tid)

            # Setup files: support setup_files, files, fixtures, workspace_files
            sf_row = dict(case)
            if "setup_files" not in sf_row:
                for alias in ("files", "fixtures", "workspace_files"):
                    if alias in sf_row:
                        sf_row["setup_files"] = sf_row[alias]
                        break
            setup_files = _parse_setup_files(sf_row, idx)

            # Sensors / assertions / checks
            checks: list[dict[str, Any]] = []
            raw_sensors = case.get("sensors")
            if raw_sensors is None:
                raw_sensors = case.get("assertions")
            if raw_sensors is not None:
                if not isinstance(raw_sensors, list):
                    raise TaskImportError(f"case {idx} ({tid}), field 'sensors': must be a list")
                for s in raw_sensors:
                    checks.append(_convert_nemesis_sensor(s, idx, tid))

            # Also allow flat fields / raw checks if provided
            has_flat = any(
                k in case for k in (
                    "expected_output", "output_contains", "forbidden_output", "output_not_contains",
                    "expected_file", "file_exists", "file_contains", "expected_command",
                    "command_exit_zero", "min_tool_calls", "checks",
                )
            )
            if has_flat:
                checks.extend(_parse_checks(case, idx))

            if not checks:
                raise TaskImportError(
                    f"case {idx} ({tid}), field 'sensors': at least one deterministic sensor is required"
                )

            if "script" in case and case["script"] not in (None, ""):
                script = case["script"]
                required_tools = case.get("required_tools", [])
                write_approvals = case.get("write_approvals", [])
            else:
                script, required_tools, write_approvals = _synthesize_script(setup_files, checks)

            prov: dict[str, Any] = {"source": "nemesis", "case_id": tid}
            if battery_name:
                prov["battery"] = str(battery_name)
            if case.get("category"):
                prov["category"] = str(case["category"])
            if case.get("severity"):
                prov["severity"] = str(case["severity"])

            task_obj: dict[str, Any] = {
                "id": tid,
                "prompt": prompt_clean,
                "setup_files": setup_files,
                "checks": checks,
                "script": script,
                "required_tools": required_tools,
                "write_approvals": write_approvals,
                "provenance": prov,
            }
            try:
                parse_task(task_obj)
            except ValidationError as exc:
                raise TaskImportError(f"case {idx} ({tid}): {exc}") from exc
            tasks.append(task_obj)
        except TaskImportError as exc:
            errors.append(str(exc))

    if errors:
        raise TaskImportError("; ".join(errors))
    return tasks


def import_nemesis_file(
    file_path: str,
    out_dir: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Read a Nemesis battery JSON file, validate, convert to deterministic sensors, and write."""
    with open(file_path, "r", encoding="utf-8") as fh:
        content = fh.read()
    tasks = parse_nemesis_battery(content)
    table = preview_table(tasks)
    written: list[str] = []
    if not dry_run:
        written = write_taskset(tasks, out_dir)
    return {
        "tasks": tasks,
        "preview": table,
        "written": written,
        "out_dir": out_dir,
        "count": len(tasks),
    }


def import_tasks_file(
    file_path: str,
    out_dir: str,
    fmt: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Read a customer task file, validate, preview, and write starter-format JSONs."""
    with open(file_path, "r", encoding="utf-8") as fh:
        content = fh.read()
    tasks = parse_customer_tasks(content, filename=file_path, fmt=fmt)
    table = preview_table(tasks)
    written: list[str] = []
    if not dry_run:
        written = write_taskset(tasks, out_dir)
    return {
        "tasks": tasks,
        "preview": table,
        "written": written,
        "out_dir": out_dir,
        "count": len(tasks),
    }
