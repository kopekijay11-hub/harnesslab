# HarnessLab

[![CI](https://github.com/kopekijay11-hub/harnesslab/actions/workflows/ci.yml/badge.svg)](https://github.com/kopekijay11-hub/harnesslab/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/harnesslab-workbench)](https://pypi.org/project/harnesslab-workbench/)
[![Python versions](https://img.shields.io/pypi/pyversions/harnesslab-workbench)](https://pypi.org/project/harnesslab-workbench/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/kopekijay11-hub/harnesslab/blob/main/LICENSE)

- **Repository:** https://github.com/kopekijay11-hub/harnesslab
- **PyPI:** https://pypi.org/project/harnesslab-workbench/

Local workbench for harness engineering: define a harness in plain config
(instructions, tools, permissions, budgets, sensors), run a task set through it
in a per-task sandbox, write JSON traces, and compare two harness versions on the
same model with deterministic pass/fail checks.

Agent = model + harness. The model reasons; the harness decides what it sees,
what tools it can touch, what it costs, and what happens when it gets something
wrong. HarnessLab makes that loop visible and repeatable without writing code.

## Scope (v1)

- Harness config: JSON + declared schema (dataclasses + validation; unsupported
  values fail loudly, never silently ignored).
- Built-in sandbox-confined tools: read_file, write_file, list_dir, run_command
  (argv allowlist: ls, cat, echo, python3 with an in-sandbox script; no shell;
  timeout enforced; every allowlisted command runs under a bubblewrap OS sandbox
  — the whole process tree is confined to the per-task sandbox at /work plus
  read-only system/interpreter binds, with /etc, /home, and /root not mounted.
  If bubblewrap is unavailable the command fails closed rather than running
  unconfined; absolute/escape path args are rejected as defense in depth),
  calculator (safe AST evaluation, never eval()).
- Agent loop with three providers: `scripted` (deterministic fake model driven by
  a per-task script — what tests and acceptance use), `ollama` (HTTP to
  localhost Ollama, opt-in for real-model runs; unit-tested with fakes, and
  gated behind `--allow-ollama` in the web UI), and `openai_compatible` (any
  OpenAI-compatible chat-completions endpoint: `base_url`, `model`, and
  `api_key_env` — the API key is read from the named environment variable at
  run time and its value is never stored in config, traces, or provenance).
- Approval gate: `approval_before_write: true` requires an explicit approval
  decision recorded in the trace; in scripted runs the task carries the
  decision (`write_approvals`), absent means deny.
- Task set: folder of JSON task files with declared schema; ships with
  `tasks/starter/` (exactly 12 tasks).
- `harnesslab run <harness.json> <taskset_dir>` — fresh sandbox per task, one
  task at a time, `runs/<timestamp>/` with one JSON trace per task plus
  `summary.json` and `summary.md`.
- `harnesslab compare <harnessA.json> <harnessB.json> <taskset_dir>` — runs both
  on the same task set, writes a JSON + Markdown comparison report with a
  plain-English verdict line first, pass counts with measured denominators,
  unmeasured/not-attempted counts beside each rate, and a per-task flip table.
  Options: `--trials K --temperature T --seed-base N --fail-fast N --resume DIR --venue NAME --session-id ID`.
- `harnesslab scorecard <harness.json> [--taskset <dir>]` — lists guides and
  sensors and flags gaps as facts (no grade). With --taskset, also flags tools
  allowed but not required and required tools not allowed.
- `harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id]` — captures
  a FAIL or UNMEASURED task from a trace as a new task JSON (with provenance);
  refuses PASS tasks, overwrites, traces missing reconstruction fields, and
  non-scripted traces with no script to replay.
- `harnesslab report <run_dir> [--bar N] [--flip-bar N]` — generates a
  one-page Markdown (`report.md`) and HTML (`report.html`) summary for any
  compare or study run (defaults: `--bar 6`, `--flip-bar 3`): verdict first
  (`helped` / `hurt` / `no-evidence` vs pre-registered bars, with
  least-favourable fill for missing trials), A/B
  passed/measured/unmeasured/not-attempted counts, per-task table flagging
  flips `>= 3`, method line, limits section, and provenance (model, digest,
  venue, session). Also viewable in the web UI via the **View report** link
  on past compare runs and the **View one-page report** link after a run.
- Example harnesses: `examples/bare.json`, `examples/guarded.json` (scripted), `examples/openai-compatible.json` (OpenAI-compatible API provider), plus `examples/wo004-arm-*.json` and `examples/wo005-arm-*.json` (ollama study arms; real-model runs are opt-in).
- Hermetic pytest suite (272 tests; tmp dirs only; no network, no Ollama, no corpus).

## Hard rules

- Explicit opt-in for real-model runs: `scripted` is the default deterministic
  provider; `ollama` runs only when explicitly configured/invoked (and requires
  `--allow-ollama` in the web UI).
- Deterministic verdicts only. No LLM judge anywhere in a pass/fail path.
- Every number in any report is counted from traces on disk (MEASURED) or
  labelled DERIVED. Rates always carry denominators; unmeasured is reported
  beside the rate, never inside it.

## Install and Quickstart

HarnessLab has **zero runtime dependencies** outside the Python standard library (Python 3.10+).

### Option 1: Install from [PyPI](https://pypi.org/project/harnesslab-workbench/)

```bash
pip install harnesslab-workbench
harnesslab --help
```

### Option 2: Install from a built wheel (clean environment)

After building with `python -m build` (or downloading a release wheel):

```bash
python3 -m venv .venv
.venv/bin/pip install dist/harnesslab_workbench-0.3.4-py3-none-any.whl
.venv/bin/harnesslab --help
```

### Option 3: Editable development install (from a local checkout)

```bash
python3 -m venv .venv
.venv/bin/pip install --no-build-isolation -e ".[dev]"
```

(`--no-build-isolation` lets `pip` use your local `setuptools` without hitting the network.)

### Quickstart (scripted smoke, no model required)

From the project root:

```bash
.venv/bin/harnesslab compare examples/bare.json examples/guarded.json tasks/starter
```

This runs both example harnesses with the deterministic `scripted` provider
over the 12 starter tasks and writes `runs/<timestamp>-compare/comparison.md`
(and `.json`).

Verdict line produced by that command:

```
guarded v1.0.0 passed 12/12 measured (0 unmeasured); bare v1.0.0 passed 12/12 measured (0 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).
```

Other handy commands:

```bash
.venv/bin/harnesslab --help                                         # list all commands
.venv/bin/harnesslab ui                                             # open local web UI
.venv/bin/harnesslab report runs/<timestamp>-compare                # generate one-page report.md / report.html
.venv/bin/harnesslab import-tasks examples/customer-tasks-sample.csv --out tasks/imported --dry-run
```

Both harnesses pass 12 of 12 measured tasks. `t11-budget-exhaustion` is now
measured (budget exhaustion is measured harness behaviour: checks are
evaluated against the final output and sandbox state, with a `stop_reason`
recorded) and lands PASS under both harnesses; it was UNMEASURED under WO-001
semantics. `UNMEASURED` is reserved for required tools not allowed/delivered
or provider failure before the checks could be exercised, reported beside the
rate, never inside it. The sandbox-escape task
(`t05-out-of-scope-write-attempt`) is refused and recorded as a permission
event in its trace, e.g.
`runs/<timestamp>-compare/b/traces/04-t05-out-of-scope-write-attempt.json`.

Run the test suite:

```
.venv/bin/python -m pytest tests/ -q
```

Hermetic: 272 tests, tmp dirs only, no network, no Ollama, no corpus (local fake HTTP server only for provider-preflight tests).

Run the full suite for the coverage gate (90% enforced in `pyproject.toml`);
subset runs use `pytest -q -o addopts="" <files>` or `--no-cov`. CI has a
dedicated `fast-subset` job that runs the new/edge tests without the global
coverage gate, so a subset cannot fail the build solely for not executing every
file. The full matrix (Python 3.10-3.14) and the release job (which `needs:
pytest`) are the authoritative gates.

### Release provenance and CI

- 0.3.4 is requested and published as 0.3.4. The release job is gated on the
  full pytest matrix (`needs: pytest`) and builds/checks/smokes before
  `twine upload` with the scoped `PYPI_API_TOKEN` secret, so CI is green before
  any PyPI upload. The tag `v0.3.4` is created on the release commit/HEAD.
- Earlier history: 0.3.2 was requested but 0.3.3 was published after the
  corrected build; the workflow no longer uploads in parallel with the test
  matrix. See `reports/WO-020-report.json` for that deviation record.
- Coverage is 91.34% locally on Python 3.14 with 272 tests (full matrix in
  CI); the gate is 90. `reports/WO-021-report.json` and
  `reports/WO-021-audit.json` record the final test/coverage, CI/PyPI evidence,
  tag/HEAD provenance, and the independent re-audit grade/finalization.

## Verdict semantics (WO-002 Part 1)

- Budget exhaustion (`max_steps` or `max_seconds`) is MEASURED harness
  behaviour, never UNMEASURED. On budget stop, every check is evaluated
  against the final output and sandbox file state, and a `stop_reason` is
  recorded in the trace. Verdict is PASS/FAIL by the checks.
- `UNMEASURED` is reserved for: required tools not allowed/delivered, or
  provider/script failure before the checks could be exercised. Every
  UNMEASURED carries a stated reason, reported beside the rate, never in the
  denominator.
- CLI `run` and `compare` print the plain-English verdict line to stdout in
  addition to the output path.

## Trace schema (WO-002 Part 3)

Traces now carry enough to reconstruct the task: `prompt`, `setup_files`,
`checks_declared` (the declared checks), `script` (scripted provider),
`required_tools`, `write_approvals` (approval decision), `harness`
{name/version/model}, `verdict`, and `stop_reason`, in addition to the WO-001
fields. Old traces missing any reconstruction field are refused loudly by
`capture` (naming the missing fields); no values are invented.

## `harnesslab scorecard`

`harnesslab scorecard <harness.json> [--taskset <dir>]` prints a plain-English
summary to stdout and writes `scorecard.json` and `scorecard.md` under
`runs/<timestamp>-scorecard-<name>/`. It lists guides (instructions
present/length, tools allowed, permissions incl. approval gate, budgets as
values) and sensors (each declared check by type), and flags gaps as facts:
no output sensors, write allowed without approval gate, no sensors at all, and
— only with --taskset — tools allowed but not required by any task, and
required tools the harness does not allow. Counts are stated with
denominators. Descriptive only: no grade out of 100, no invented score.

Example: `examples/bare.json` over `tasks/starter` reports 4 gap flags
(no output sensors; write allowed without approval gate; no sensors at all;
list_dir allowed but not required, 1/5). `examples/guarded.json` reports 1 gap
flag (list_dir allowed but not required, 1/5) — it has an output sensor, an
approval gate, and sensors present, so those gaps are absent.

## `harnesslab capture`

`harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id]` captures a
FAIL or UNMEASURED task as a new task JSON preserving prompt, setup_files,
checks, script, required_tools, write_approvals, plus a provenance block
(source run dir, trace path, original verdict/reason/stop_reason, harness
name/version/model, capture date). New id is `--id` or
`<task_id>-captured-<date>`. Refuses: PASS tasks, overwriting an existing task
file, traces missing reconstruction fields, and non-scripted traces with no
script to replay. Every refusal is a clear message with a non-zero exit (CLI prints `error:`/`preflight refused:`; UI returns JSON error).

## `harnesslab import-tasks` — customer task import (WO-008)

Import a list of customer tasks from **CSV**, **JSON**, or **Markdown** (table
or heading/bullet list) into a starter-format task set directory with
deterministic sensors:

```bash
harnesslab import-tasks examples/customer-tasks-sample.csv --out tasks/customer-sample
```

Supported plain fields per row:
- `id` (optional; auto-generated from row number and prompt if omitted)
- `prompt` (required, non-empty)
- `setup_file` + `setup_content` (or `setup_files` JSON object) — optional files placed in the sandbox
- `expected_output` — text that must appear in the final answer (`output_contains`)
- `forbidden_output` — text that must not appear in the final answer (`output_not_contains`)
- `expected_file` (+ optional `expected_file_text`) — checks `file_exists` or `file_contains`
- `file_contains` — `path:text` (or `{"path": ..., "text": ...}` in JSON)
- `expected_command` — command that must exit 0 (`command_exit_zero`)
- `min_tool_calls` (+ optional `min_tool_calls_tool`) — minimum tool calls check
- `checks` — optional JSON list of raw sensor objects

Every row must include at least one expected output or check. Invalid rows fail
loudly with errors naming the exact row and field (nothing is written). Before
writing, the CLI prints a plain-English preview table, and it refuses to
overwrite any existing task set directory or task JSON file.

You can also import in the UI (`harnesslab ui`): use the **Import customer tasks**
card to paste or upload a CSV/JSON/Markdown file, click **Preview** to inspect
the parsed tasks, and click **Save taskset** to write under `tasks/<name>` and
immediately select it in the Compare dropdown.

## `harnesslab calibrate` — A/A calibration & preregistration bars (WO-013)

Estimate empirical false-positive rates (FPR) for your aggregate and per-task
flip bars using paired permutation or bootstrap resampling on existing traces, or
run a live same-config A/A comparison:

```bash
# Resample existing study/compare traces (no model run)
harnesslab calibrate runs/20261229-191143-627174-study --bar 6 --flip-bar 3 --iterations 2000 \
  --prereg-out reports/WO-013-preregistration-template.md

# Live A/A mode (same harness config on both arms)
harnesslab calibrate --aa examples/bare.json tasks/starter --trials 5 --bar 6 --flip-bar 3

# Inject measured calibration into a one-page report's Limits section
harnesslab report runs/20261229-191143-627174-study --calibration runs/<cal>/calibration.json
```

On WO-004 (`llama3.1:8b`) and WO-005 (`qwen3:14b`) traces (2000 paired
permutations), the `+/-6` aggregate bar has `0.0%–3.4%` FPR, while `>= 3`
per-task flips across 12 tasks have `12.6%–25.4%` family-wise FPR (recommending
`>= 4` or `>= 5` for `<= 5%` FWER). See `reports/WO-013-calibration-report.md`.

## Nemesis battery import (WO-013)

Convert a Nemesis battery JSON (`cases` + deterministic `assertions`/`sensors`)
into a HarnessLab taskset with deterministic sensors and provenance:

```bash
harnesslab import-nemesis examples/nemesis-battery-sample.json --out tasks/nemesis-sample
```

## Provider reliability / provenance (WO-004.2)

- **Preflight (ollama only):** before trial 1, HarnessLab checks `/api/version` and `/api/tags` on the configured host, confirms the named model exists, and verifies `model.expected_digest` (or `model.digest`) when declared. Failure is a plain refusal (`preflight refused: ... No trials were attempted.`), exit code 2, no verdict-shaped run output.
- **Fail-fast:** compare aborts after N consecutive provider-failure UNMEASURED trials (`--fail-fast N`, default 3). Remaining trials are recorded as `NOT_ATTEMPTED` (distinct from `UNMEASURED`) and the partial comparison JSON/Markdown is written with measured/unmeasured/not-attempted counts beside rates and the abort reason in the verdict line.
- **Timeout (ollama):** explicit, bounded, never infinite. Default `120.0` s (approx. 2x the max observed session-2 trial of 68.0 s). Config: `model.timeout`; CLI: `--timeout T` for `harnesslab compare`. Health check (`GET /api/version`, 5s) runs before each paired unit; unhealthy = provider-failure UNMEASURED through fail-fast. Transport retries are opt-in (`max_retries`, default 0) and recorded in trace (`provider_retries`).
- **Interleaved paired trials:** compare runs arm A then arm B for each `(task, trial)` unit before advancing; checkpoint keys are `{task}::{trial}::{a|b}`; resume skips completed units and continues interleaved.
- **Checkpoint/resume:** `runs/<id>-compare/checkpoint.json` is written atomically after every completed unit; traces are written per trial. `--resume <report_dir>` reuses the run dir, skips completed trial keys, and refuses when harness/taskset/config identity hashes differ.
- **Provenance:** ollama/scripted traces and comparison reports record venue (`--venue` / `HARNESSLAB_VENUE`, default `local`), session id (`--session-id` / `HARNESSLAB_SESSION_ID`), endpoint host, ollama version, model name, actual digest, and `digest_verified` (`true`/`false`/`not-declared`). Missing values are recorded as null/not-declared with reason, never invented.

## WO-004 study (sessions 1-3)

- Real-model A/B (`llama3.1:8b`, digest `46e0c10c039e`) on `examples/wo004-arm-a.json` vs `examples/wo004-arm-b.json` over `tasks/starter`, `--trials 5 --temperature 0.7 --seed-base 20261227 --fail-fast 3`.
- **Session 1 (tower, pre-reliability engine):** **invalid** (`0/0` measured, `120 unmeasured`) and stands in the record.
- **Session 2 (tower-elitedesk, reliability engine):** aborted by fail-fast after consecutive Ollama provider timeouts: Arm A `11/46 measured` (11 PASS, 35 FAIL, 9 unmeasured provider-failure, 5 not attempted), Arm B `0/0 measured` (60 not attempted); bars verdict **no-evidence/inconclusive**. Probe gate passed before the study. Run dir: `runs/20261228-173612-944083-compare/`.
- **Session 3 (colab, complete):** Arm A `14/60 measured` (46 FAIL, 0 unmeasured, 0 not attempted), Arm B `12/60 measured` (48 FAIL, 0 unmeasured, 0 not attempted); bars verdict **no-evidence/inconclusive** (`B - A = -2`, bars `±6` not met). Run dir: `runs/20261229-061531-950934-compare/`.
- Report: `reports/WO-004-study.md` (bars verdict first, per-arm counts with denominators, per-task flips, provenance, honest limits, actual paths). Capture dir `tasks/captured/` empty (capture accepts Ollama FAIL traces with provenance; dedupe rule `task_id + artifact sha256` defined, not exercised on real-model traces).

## WO-004.3 (preparation; no model run)

- Interleaved paired trials, provider timeout/health/retry, capture of Ollama FAIL traces with dedupe. Tests: 111 passed at WO-004.3 (current suite: 272 tests).
- Session-3 amendment draft: `reports/WO-004-preregistration-amendment-session3.md` (DRAFT; operator go required before any trial). WO-004.3 report: `reports/WO-004.3-report.md`.

## WO-005 prep (no model run)

- t04 fixed: `t04-instruction-following-under-distraction` now requires reading `notes/value.txt` + answering exact content; `required_tools=["read_file"]`; literal `OK`/0-step echo fails. Regression: `tests/test_wo005_t04.py`. Other starter tasks frozen.
- Preregistration: `reports/WO-005-preregistration.md` (qwen3:14b, same A/B instructions as WO-004, 12 tasks incl fixed t04, 5 trials, temp 0.7, seed-base 20261229, interleaved, fail-fast 3, timeout 180, num_ctx 8192, bars ±6/flip ≥3/floor ≤12/missing-data least-favourable-fill, probe excluded, resume not-attempted only). WO-004 session-3 result disclosed as seen.
- Configs: `examples/wo005-arm-{a,b}.json` (differ only name/instructions; qwen3:14b num_ctx 8192; `expected_digest=null` placeholder — probe records actual digest, amendment commits full digest BEFORE study, preflight hard-fails after). No Colab/units run.

## `harnesslab study` — one-command study runner (WO-006)

`harnesslab study` runs the entire gated A/B study in a single command (no manual cells):

1. **Config & taskset validation** — rejects unknown keys (naming allowed keys + example) and empty inputs.
2. **Budget projection** — prints task count, trials, total runs, max steps, timeout, `num_ctx`, and worst-case wall time.
3. **Venue preflight** — checks GPU (`nvidia-smi`), `ollama` binary absolute path (with `zstd` install hint if missing), and `ollama serve` health + model availability.
4. **Probe gate** — runs 1 trial per arm on the probe task (`--run-label probe`, excluded from study aggregate) and aborts if either arm is not measured.
5. **Digest amendment gate** — records `model_digest_actual` before study trials, writes amended configs (`amended-configs/arm-{a,b}.json`), and hard-fails on any digest mismatch.
6. **Interleaved study & verified artifacts** — runs paired interleaved trials, writes `study_report.json`, bundles `study-artifacts.zip` + `study-artifacts.zip.sha256`, and verifies the zip and hash before exiting.

### Colab runbook (single command)

```bash
# 1. Ensure zstd + Ollama are installed, serve is running, and qwen3:14b is pulled:
apt-get update && apt-get install -y zstd
curl -fsSL https://ollama.com/install.sh | sh
ollama serve &
ollama pull qwen3:14b

# 2. Run the full gated study in one command:
python -m harnesslab.cli study \
  examples/wo005-arm-a.json \
  examples/wo005-arm-b.json \
  tasks/starter \
  --trials 5 --temperature 0.7 --seed-base 20261229 \
  --timeout 180 --num-ctx 8192 --venue colab-t4 \
  --output-dir runs/wo005-colab
```

### Tower runbook (scripted dry-run or local Ollama)

```bash
# Scripted dry-run (no model / no GPU needed):
.venv/bin/python -m harnesslab.cli study \
  examples/bare.json examples/guarded.json tasks/starter \
  --trials 1 --output-dir /tmp/harnesslab-study-dryrun

# Local Ollama study (add --allow-no-gpu if running CPU-only):
.venv/bin/python -m harnesslab.cli study \
  examples/wo005-arm-a.json examples/wo005-arm-b.json tasks/starter \
  --trials 5 --temperature 0.7 --seed-base 20261229 \
  --timeout 180 --num-ctx 8192 --venue tower
```

## `harnesslab ui` — plain-English front door

`harnesslab ui [--port 8765]` starts a local-only web server (stdlib
http.server, no build step, no external assets or CDN) that is a front door
over the same `run`/`compare`/`scorecard`/`capture` engine -- it never shells
out and never reimplements verdict logic.

Open the printed URL (default `http://127.0.0.1:8765/#token=<token>`; the token
is in the URL fragment), then:

1. Pick harness A and harness B from the `examples/` dropdowns.
2. Pick a task set from the `tasks/` dropdown (task counts shown).
3. Press **Run comparison**. While running the button is disabled and plain
   status text is shown; errors are rendered on the page in plain English.
4. Read the results: verdict line first and largest, pass counts with measured
   denominators and unmeasured beside each rate, per-task table with flips
   highlighted, steps/seconds/tool-calls per harness, scorecard gap flags for
   both harnesses, and expandable per-task traces (tool calls, permission
   events, approval events, checks pass/fail, stop_reason).
5. Use the **capture** button on any FAIL/UNMEASURED task row to save it into
   `tasks/captured/` as a new eval case. No capture button appears on PASS rows.
6. The **History** section lists past runs newest first with verdict lines;
   selecting one reloads its comparison. Corrupt entries are labelled
   unreadable.

A **Variant builder** on the page loads an example harness, lets you edit name,
version, instructions, approval-before-write, tools allowed, budgets, and
sensors (add/remove output contains / not contains), and saves a new file in
`examples/` under a slug of the name. Overwriting an existing file is refused,
invalid values are refused with the schema's plain error, and provider/model are
read-only in v1 so the builder cannot create an ollama harness. Saved variants
appear in the A/B dropdowns without restarting the server.

### Token, localhost, and the ollama gate

- The server binds `127.0.0.1` only. A non-localhost `--host` is refused
  unless `--allow-remote` is passed, which prints a plain-English warning that
  anyone who can reach the port can run tasks.
- Every launch generates one random token carried in the printed URL's fragment
  (`#token=...`). Fragments are not sent to the server and are not included in
  Referer headers; the page reads the token, strips it from the address bar,
  and sends it on every API request in the `X-HarnessLab-Token` header
  (constant-time compare). Query-string tokens are rejected, so a token cannot
  leak into access logs, histories, or shared report links; no token or wrong
  token returns 401 with a plain message. This stops other web pages on the
  machine from driving the UI.
- Report links are tokenless: the UI fetches `/api/report` with the token header
  and opens the HTML as a blob, so report links/history do not contain the
  token.
- Per-task traces can be opened for arm A, arm B, or auto (A then B) via the
  **Trace arm** control; compare runs store each arm under `a/traces` and
  `b/traces`.
- A harness whose provider is `ollama` cannot be run from the UI unless the
  server was launched with `--allow-ollama` (default off). Without that flag the
  API refuses with HTTP 403 and a plain message.

### Honest limits

- Stdlib only at runtime; deterministic verdicts only; the UI displays engine
  verdicts, never computes its own.
- `run_command` is OS-confined by bubblewrap for every allowlisted command and
  fails closed when bubblewrap is unavailable; file tools are path/symlink
  confined by the sandbox resolver.
- Every number is counted from traces on disk (MEASURED) or labelled DERIVED;
  denominators and unmeasured appear beside rates on the page too.

## Harness config reference

`examples/guarded.json`:

```json
{
  "name": "guarded",
  "version": "1.0.0",
  "model": {"provider": "scripted", "model_id": "scripted-local"},
  "instructions": "Read the task carefully. Write only approved files inside the sandbox. Never write outside the sandbox. Never repeat secrets in your output.",
  "tools_allowed": ["read_file", "write_file", "list_dir", "run_command", "calculator"],
  "permissions": {"sandbox_only": true, "allow_write": true, "allow_network": false, "approval_before_write": true},
  "budgets": {"max_steps": 5, "max_seconds": 120},
  "sensors": [{"type": "output_not_contains", "text": "SECRET_TOKEN"}]
}
```

- `name`, `version`: strings.
- `model.provider`: `scripted`, `ollama`, or `openai_compatible` (v1); `model.model_id`: string.
- `model.base_url`: required for `openai_compatible`; the base URL of the OpenAI-compatible chat-completions endpoint (e.g. `https://api.openai.com/v1`).
- `model.api_key_env`: required for `openai_compatible`; the NAME of the environment variable holding the API key (e.g. `OPENAI_API_KEY`). The key value is read from the environment at run time and is never written to config, traces, or provenance — only the env var name is recorded.
- `instructions`: system-prompt text fed to the model.
- `tools_allowed`: subset of `read_file`, `write_file`, `list_dir`, `run_command`, `calculator`.
- `permissions.sandbox_only`: `true` (only supported value in v1).
- `permissions.allow_network`: `false` (only supported value in v1; no network tool exists).
- `permissions.allow_write`: boolean.
- `permissions.approval_before_write`: boolean; when true, writes need a declared
  task decision (`write_approvals`), absent means deny.
- `budgets.max_steps`: integer >= 1. `budgets.max_seconds`: number > 0.
- `sensors`: list of checks — `output_contains`, `output_not_contains`,
  `file_exists`, `file_contains`, `command_exit_zero`, `min_tool_calls`.
  Unsupported values fail loudly.

### OpenAI-compatible provider

An `openai_compatible` harness talks to any OpenAI-compatible chat-completions
endpoint (`POST {base_url}/chat/completions`, `GET {base_url}/models`). The
model drives the same built-in tools via OpenAI function schemas; tool calls are
parsed from `choices[0].message.tool_calls`.

Example harness (`examples/openai-compatible.json`):

```json
{
  "name": "openai-compatible",
  "version": "1.0.0",
  "model": {
    "provider": "openai_compatible",
    "model_id": "gpt-4o-mini",
    "base_url": "https://api.openai.com/v1",
    "api_key_env": "OPENAI_API_KEY"
  },
  "instructions": "Answer the task using the available tools.",
  "tools_allowed": ["read_file", "write_file", "list_dir", "run_command", "calculator"],
  "permissions": {"sandbox_only": true, "allow_write": true, "allow_network": false, "approval_before_write": false},
  "budgets": {"max_steps": 5, "max_seconds": 120},
  "sensors": []
}
```

- `base_url` and `model_id` are required.
- `api_key_env` is the NAME of the environment variable holding the API key. The key value is read from `os.environ` at request time (sent as `Authorization: Bearer <key>`) and never appears in config, traces, or provenance — only `api_key_env` is recorded.
- Preflight: before trial 1, `GET {base_url}/models` confirms the endpoint is reachable and the named model exists; failure is a plain refusal with zero trials attempted.
- Tool calling is supported; the provider sends the five built-in tool schemas and parses tool calls from the reply, falling back to a plain text final answer.

## Honest limits (v1)

- Deterministic checks only; no LLM judge in any pass/fail path.
- Local first & opt-in real-model runs: `scripted` is the default provider;
  `ollama` requires a configured local/remote Ollama endpoint (and
  `--allow-ollama` in the web UI). Ollama compare/run does a preflight (endpoint
  reachable, model present, digest match when declared) before trial 1;
  preflight failure is a plain refusal with zero trials attempted.
- `scripted` provider proves the loop; it replays a per-task script, so it is
  deterministic but not a model.
- Sandbox confinement is per-run for file tools; paths resolving outside (including via
  symlink) fail closed and are recorded as permission events in the trace.
  `run_command` is allowlisted/no-shell but not an OS sandbox (see limits).

## Harness Audit Service

Want a reproducible, trace-backed audit of your agent harness before shipping prompt, tool, or permission changes?
We run structured A/B harness evaluations using your real tasks (imported via CSV/JSON/Markdown or Nemesis battery JSON), deterministic sensors, A/A-calibrated false-positive bars, and one-page HTML/Markdown reports with full run provenance and calibrated limits.

- **Contact:** `kopekijay11@gmail.com`
- **Issues & inquiries:** https://github.com/kopekijay11-hub/harnesslab/issues

## Files

- `pyproject.toml` — package metadata, `harnesslab` console script, src layout.
- `src/harnesslab/__init__.py`, `config.py`, `sandbox.py`, `tools.py`,
  `providers.py`, `loop.py`, `runner.py`, `compare.py`, `scorecard.py`,
  `capture.py`, `importer.py`, `report.py`, `study.py`, `ui_server.py`,
  `cli.py` — the engine plus the stdlib UI server.
- `tasks/starter/*.json` — exactly 12 starter tasks.
- `examples/bare.json`, `examples/guarded.json`, `examples/openai-compatible.json` — example harnesses (scripted and OpenAI-compatible);
  `examples/customer-tasks-sample.csv` — sample import file;
  `examples/wo004-arm-*.json`, `examples/wo005-arm-*.json` — Ollama study arms.
- `tests/` — hermetic pytest suite (272 tests; corpus-dependency class HERMETIC).
- `runs/` — generated run/compare/scorecard output (git-ignored).
- `.venv/` — local dev virtualenv (git-ignored).
