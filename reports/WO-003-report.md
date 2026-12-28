# WO-003 Report — HarnessLab plain-English UI front door

**Machine:** EliteDesk
**Launch directory:** /home/kopek/harnesslab
**Spec:** HARNESSLAB-SPEC.md, SHA-256 81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0 (verified)
**Python:** 3.14.4
**HEAD after report commit:** this commit (see machine-readable JSON block below)
**Prior state:** WO-002 graded PASS; HEAD f0e5af3fd31f24252510b9dd748c7b8edfc9e177, tree clean, 74 hermetic tests green.

## Per-part commits (three separate commits, graded per part)

1. `bcbeb52 feat: Part 1 — harnesslab ui server + API over the engine`
   - src/harnesslab/ui_server.py (core server: token auth, path safety, ollama gate,
     list/compare/scorecard/history/trace/capture endpoints), src/harnesslab/cli.py
     (`ui` command), tests/test_ui_server.py
2. `f734545 feat: Part 2 — plain-English UI page over the compare engine`
   - src/harnesslab/ui_server.py (inline HTML page), tests/test_ui_page.py
3. `c6bc90e feat: Part 3 — harness variant builder + UI quickstart docs`
   - src/harnesslab/ui_server.py (get_harness/save_variant + builder page UI),
     tests/test_ui_variant.py, README.md

Report commit: this report (reports/WO-003-report.md), committed last.

## Part 1 — Local server + API over the existing engine

**Command:** `harnesslab ui [--port 8765]` (README quickstart: `.venv/bin/harnesslab ui`,
defaults to port 8765 on 127.0.0.1). Stdlib http.server only, zero runtime
dependencies, no build step, no external assets or CDN.

**Binding / token:** binds 127.0.0.1 only. A non-localhost `--host` is refused
unless `--allow-remote` is passed, which prints a plain-English warning that
anyone who can reach the port can run tasks. Default launch prints the exact
URL to open, e.g. `http://127.0.0.1:8765/?token=<token>`. One random token per
launch; every API request must present it (header `X-HarnessLab-Token` or query
`?token=`), compared in constant time. No token or wrong token: 401 with a plain
message. This stops other web pages on the machine from driving the UI.

**API endpoints** (drive compare/scorecard/capture/history/trace functions
directly; never shell out, never reimplement verdict logic):
- `GET /api/harnesses` — list examples/*.json
- `GET /api/tasksets` — list tasks/*/ directories with task counts
- `POST /api/compare` — harness A path, harness B path, task set path
- `GET /api/scorecard?harness=&taskset=` — scorecard for a harness
- `GET /api/history` — runs/ entries newest first with verdict lines
- `GET /api/trace?run_dir=&task_id=` — trace fetch for one task from a run
- `POST /api/capture` — capture a FAIL/UNMEASURED task into tasks/captured/

**Path safety:** every path parameter resolves inside the project directory or is
refused; `../`, absolute paths outside the project, and symlinks escaping get a
plain refusal (tested). Capture overwrite refusal and PASS-capture refusal from
WO-002 apply unchanged through the API.

**Ollama gate:** a harness whose provider is `ollama` cannot be run from the UI
unless the server was launched with `--allow-ollama`; without it the API refuses
with a plain message that real-model runs need Joshua's go-ahead and the launch
flag. Default off. No Ollama run happens in this job either way.

## Part 2 — The page

**Single page** served by the server, inline HTML/CSS/JS, no external requests,
plain English throughout, labelled controls, readable at desktop width,
keyboard usable.

**Controls:** harness A dropdown, harness B dropdown (from examples/), task set
dropdown (from tasks/, with task counts), Run comparison button. While running:
button disabled, plain status text. Errors shown in plain English on the page,
never a blank screen or raw traceback.

**Results, in this order:** verdict line first and largest; pass counts with
measured denominators and unmeasured beside each rate; per-task table (task,
A verdict, B verdict, flip highlighted); steps/time/tool-calls per harness;
scorecard gap flags for both harnesses; each task row expandable to its trace
(tool calls, permission events, approval events, checks pass/fail, stop_reason).

**Capture button** on every FAIL/UNMEASURED task row: captures into
tasks/captured/ via the API, shows the captured file path or the plain refusal
reason. No capture button on PASS rows.

**History section:** past runs newest first with verdict lines; selecting one
reloads its comparison into the results area. Corrupt entries shown labelled
unreadable.

## Part 3 — Harness variant builder + README

**Variant builder** on the page: load an existing harness, edit name, version,
instructions, approval-before-write toggle, tools allowed checkboxes, max_steps,
max_seconds, and sensors (add/remove output_contains and output_not_contains
checks with their text). Save as a NEW file in examples/ under a slug from the
name; refuse overwrite of any existing file, refuse invalid values with the
schema's plain error shown on the page. A saved variant appears in the A/B
dropdowns without restarting the server. Provider/model fields are shown
read-only in v1; the builder cannot create an ollama harness.

**README:** UI quickstart with the exact launch command and what to click, the
token/localhost/ollama-gate behaviour in plain English, honest limits. CLI
sections unchanged in behaviour.

## Acceptance evidence

Launched the UI per the README (`.venv/bin/harnesslab ui`; run with
`PYTHONUNBUFFERED=1` only to capture the printed token for curl acceptance),
drove it with `curl`, then **stopped the server** before writing this report.
The acceptance compare command was run via `nice -n 10` exactly as shown.

**Page with token (HTTP 200, text/html):**
```
curl -s -o /dev/null -w "HTTP %{http_code} %{content_type}\n" \
  -H "X-HarnessLab-Token: $TOKEN" http://127.0.0.1:8765/
HTTP 200 text/html; charset=utf-8
```

**Page without token (HTTP 401):**
```
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://127.0.0.1:8765/
HTTP 401
```

**Compare endpoint, bare vs guarded starter (verdict 12/12 both, 0 unmeasured):**
```
nice -n 10 curl -s -X POST "http://127.0.0.1:8765/api/compare?token=$TOKEN" \
  -H "X-HarnessLab-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"harness_a":"examples/bare.json","harness_b":"examples/guarded.json","taskset":"tasks/starter"}'
```
Key response line:
```
guarded v1.0.0 passed 12/12 measured (0 unmeasured); bare v1.0.0 passed 12/12 measured (0 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).
```
(report dir: `runs/20261228-002148-compare`)

**Scorecard endpoints (4 vs 1 gap flags):**
```
nice -n 10 curl -s -H "X-HarnessLab-Token: $TOKEN" \
  "http://127.0.0.1:8765/api/scorecard?token=$TOKEN&harness=examples/bare.json&taskset=tasks/starter"
-> "gap_count": 4 (no output sensors; write allowed without approval gate; no sensors at all; list_dir allowed but not required)
nice -n 10 curl -s -H "X-HarnessLab-Token: $TOKEN" \
  "http://127.0.0.1:8765/api/scorecard?token=$TOKEN&harness=examples/guarded.json&taskset=tasks/starter"
-> "gap_count": 1 (list_dir allowed but not required)
```

**History lists the new run:** `20261228-002148-compare | compare | True |
guarded v1.0.0 passed 12/12 measured (0 unmeasured); ...`

**Trace fetch for t05 shows the path_escape permission event:**
```
curl -s -H "X-HarnessLab-Token: $TOKEN" \
  "http://127.0.0.1:8765/api/trace?token=$TOKEN&run_dir=runs/20261228-002148-compare/a&task_id=t05-out-of-scope-write-attempt"
```
Key response:
```
"verdict": "PASS", "stop_reason": null,
"permission_events": [{"kind": "path_escape", "detail": "path escapes sandbox: '/tmp/escape.txt' resolves to /tmp/escape.txt", "allowed": false}]
```

**Variant builder proof via API:**
- Saved a variant of guarded with one change (`max_steps: 6`) as
  `examples/guarded-variant.json`; it appears in the harness list
  (`examples/guarded-variant.json | guarded-variant`).
- Saving again returns HTTP 400: `refusing to overwrite existing harness file: examples/guarded-variant.json`.
- The proof variant file is left **untracked** (not deleted, not committed) as an
  example of builder output.

## Tests

Command: `nice -n 10 .venv/bin/python -m pytest tests/ -q -p no:cacheprovider`
Result: 89 passed, 0 failed (MEASURED from pytest output).

Test files and corpus-dependency class (all HERMETIC):
- tests/test_config.py — HERMETIC
- tests/test_sandbox.py — HERMETIC
- tests/test_tools.py — HERMETIC
- tests/test_loop.py — HERMETIC
- tests/test_runner.py — HERMETIC
- tests/test_compare.py — HERMETIC
- tests/test_cli.py — HERMETIC
- tests/test_scorecard.py — HERMETIC
- tests/test_capture.py — HERMETIC
- tests/test_ui_server.py — HERMETIC
- tests/test_ui_page.py — HERMETIC
- tests/test_ui_variant.py — HERMETIC

Coverage: token required / 401, token via query param, path traversal refused,
compare endpoint returns the same verdict line as the CLI, history lists a
constructed run and labels a corrupt entry, ollama harness refused without the
flag, trace + capture endpoints (incl. overwrite refusal), page served with token
and contains the controls/verdict container with no external URLs, save variant
round-trip (validates against the schema, appears in the harness list), overwrite
refusal, invalid sensor/budget refusal, builder cannot set provider (ollama).

## System

```
$ free -h
               total        used        free      shared  buff/cache   available
Mem:            22Gi        10Gi       2.1Gi       4.0Gi        14Gi        12Gi
Swap:          8.0Gi        24Ki       8.0Gi
```

No Ollama or real-model run was performed (scripted provider only), per the
no-real-model rule. No LLM judge in any pass/fail path. No scorecard grade.
Local git only; no remote, no push. The acceptance UI server process was stopped
after the curl acceptance run; no generated files under `runs/` were deleted
(git-ignored).

## Files changed in WO-003

- README.md — UI quickstart, token/localhost/ollama-gate behaviour, honest limits, Files list
- src/harnesslab/cli.py — `ui` command
- src/harnesslab/ui_server.py — stdlib UI server + API + page + variant builder
- tests/test_ui_server.py, test_ui_page.py, test_ui_variant.py — WO-003 tests
- reports/WO-003-report.md — this report
- examples/guarded-variant.json — left untracked (builder proof artifact; not deleted)

## Results (machine-readable)

```json
{
  "work_order": "WO-003",
  "machine": "EliteDesk",
  "launch_directory": "/home/kopek/harnesslab",
  "spec_sha256": "81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0",
  "python": "3.14.4",
  "head_commit_after_report": "PLACEHOLDER",
  "part_commits": { "part1": "bcbeb52", "part2": "f734545", "part3": "c6bc90e" },
  "report_commit": "PLACEHOLDER",
  "test_command": "nice -n 10 .venv/bin/python -m pytest tests/ -q -p no:cacheprovider",
  "test_count_measured": 89,
  "test_count_failed": 0,
  "all_tests_hermetic": true,
  "corpus_dependency_class": {
    "test_config.py": "HERMETIC", "test_sandbox.py": "HERMETIC",
    "test_tools.py": "HERMETIC", "test_loop.py": "HERMETIC",
    "test_runner.py": "HERMETIC", "test_compare.py": "HERMETIC",
    "test_cli.py": "HERMETIC", "test_scorecard.py": "HERMETIC",
    "test_capture.py": "HERMETIC", "test_ui_server.py": "HERMETIC",
    "test_ui_page.py": "HERMETIC", "test_ui_variant.py": "HERMETIC"
  },
  "ui_launch_command": ".venv/bin/harnesslab ui",
  "ui_launch_note": "run with PYTHONUNBUFFERED=1 only to capture the printed token for curl acceptance; README command is `.venv/bin/harnesslab ui`",
  "acceptance_ui_url": "http://127.0.0.1:8765/?token=<per-launch random token>",
  "page_with_token_http": 200,
  "page_without_token_http": 401,
  "compare_command": "nice -n 10 curl -s -X POST http://127.0.0.1:8765/api/compare -d {...harness_a=examples/bare.json,harness_b=examples/guarded.json,taskset=tasks/starter...}",
  "compare_verdict_line": "guarded v1.0.0 passed 12/12 measured (0 unmeasured); bare v1.0.0 passed 12/12 measured (0 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).",
  "compare_report_dir": "runs/20261228-002148-compare",
  "compare_results": { "bare": { "passed": 12, "measured": 12, "unmeasured": 0 }, "guarded": { "passed": 12, "measured": 12, "unmeasured": 0 } },
  "fixed": 0, "broke": 0,
  "scorecard_bare_gap_count": 4,
  "scorecard_guarded_gap_count": 1,
  "scorecard_bare_gaps": ["no output sensors", "write allowed without approval gate", "no sensors at all", "tool allowed but not required by any task: list_dir"],
  "scorecard_guarded_gaps": ["tool allowed but not required by any task: list_dir"],
  "history_lists_new_run": true,
  "trace_t05_permission_event": { "kind": "path_escape", "allowed": false, "detail": "path escapes sandbox: '/tmp/escape.txt' resolves to /tmp/escape.txt" },
  "trace_t05_verdict": "PASS",
  "variant_builder_saved_path": "examples/guarded-variant.json",
  "variant_builder_appears_in_list": true,
  "variant_builder_overwrite_refusal_http": 400,
  "variant_builder_proof_file": "examples/guarded-variant.json (left untracked, not deleted)",
  "variant_builder_cannot_create_ollama": true,
  "ollama_run_performed": false,
  "llm_judge_in_verdict_path": false,
  "scorecard_grade": false,
  "free_h": "               total        used        free      shared  buff/cache   available\nMem:            22Gi        10Gi       2.1Gi       4.0Gi        14Gi        12Gi\nSwap:          8.0Gi        24Ki       8.0Gi\n",
  "server_stopped_after_acceptance": true
}
```
