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
import os
import re
import shlex
from typing import Any

from .config import BUILTIN_TOOLS, ValidationError, _check_check, parse_task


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
    """Detect input format ('csv', 'json', or 'markdown') from explicit flag, filename, or content."""
    if fmt and fmt.lower() != "auto":
        norm = fmt.strip().lower()
        if norm in ("md", "markdown"):
            return "markdown"
        if norm in ("csv", "json"):
            return norm
        raise TaskImportError(f"unsupported import format {fmt!r}; expected csv, json, or markdown")

    if filename:
        ext = os.path.splitext(filename.strip().lower())[1]
        if ext == ".json":
            return "json"
        if ext == ".csv":
            return "csv"
        if ext in (".md", ".markdown"):
            return "markdown"

    stripped = content.lstrip()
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

    for check in checks:
        ctype = check["type"]
        if ctype == "file_contains":
            path = check["path"]
            if path not in written_paths:
                script.append({"type": "tool", "tool": "write_file", "args": {"path": path, "content": check["text"]}})
                required_tools.append("write_file")
                write_approvals.append(True)
                written_paths.add(path)
        elif ctype == "file_exists":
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
