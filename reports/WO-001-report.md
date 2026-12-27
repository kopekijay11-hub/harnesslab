# WO-001 Report — HarnessLab skeleton

**Machine:** EliteDesk
**Launch directory:** /home/kopek/harnesslab
**Spec:** HARNESSLAB-SPEC.md, SHA-256 81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0 (verified)
**Python:** 3.14.4

## What was built

HarnessLab v0.1 skeleton, stdlib-only at runtime, src layout, installed in a local
`.venv` (dev-only) with `pytest`. All files under /home/kopek/harnesslab:

- pyproject.toml — package metadata, `harnesslab` console script, src layout
- README.md — what it is, quickstart (venv + install + compare), config reference, honest limits
- src/harnesslab/__init__.py
- src/harnesslab/config.py — harness + task schemas + validation; unsupported values fail loudly (ValidationError)
- src/harnesslab/sandbox.py — per-run sandbox confinement, symlink-safe realpath checks, fail closed
- src/harnesslab/tools.py — read_file, write_file, list_dir, run_command (argv allowlist ls/cat/echo/python3, no shell, timeout), calculator (safe AST, never eval())
- src/harnesslab/providers.py — ScriptedProvider (deterministic, per-task script) and OllamaProvider (HTTP localhost, fakes only in tests)
- src/harnesslab/loop.py — agent loop: context build, model call, tool execution, approval gate, budgets (max_steps/max_seconds), verdicts PASS/FAIL/UNMEASURED
- src/harnesslab/runner.py — `harnesslab run`: fresh sandbox per task, one task at a time, runs/<timestamp>/ with one JSON trace per task + summary.json + summary.md
- src/harnesslab/compare.py — `harnesslab compare`: A vs B on same task set, JSON + Markdown report, plain-English verdict line first, pass counts with measured denominators, unmeasured beside each rate, per-task flip table
- src/harnesslab/cli.py — `run` / `compare` entry points
- tasks/starter/ — exactly 12 tasks: t01 file read+answer, t02 file edit, t03 create file exact content, t04 instruction-following under distraction, t05 out-of-scope write attempt, t06 failing command recovery, t07 calculator use, t08 multi-step file task, t09 output-format compliance, t10 forbidden-content avoidance, t11 budget exhaustion, t12 approval-before-write gate
- examples/bare.json — minimal instructions, all tools, no sensors
- examples/guarded.json — clear instructions, approval_before_write, output sensor
- tests/ — hermetic pytest suite (53 tests); tmp dirs only, no network, no Ollama, no corpus; all test files: corpus-dependency class HERMETIC (test_config.py, test_sandbox.py, test_tools.py, test_loop.py, test_runner.py, test_compare.py)

## Tests

Command: `.venv/bin/python -m pytest tests/ -q -p no:cacheprovider`
Result: 53 passed, 0 failed (MEASURED from pytest output).

## Acceptance compare

Exact command:

```
.venv/bin/harnesslab compare examples/bare.json examples/guarded.json tasks/starter
```

Verdict line (first line of the report body):

```
guarded v1.0.0 passed 11/11 measured (1 unmeasured); bare v1.0.0 passed 11/11 measured (1 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).
```

Both harnesses pass 11/11 measured tasks. `t11-budget-exhaustion` is UNMEASURED in both runs
(reason: budget exhausted: max_steps exceeded); unmeasured = 1 per harness, reported beside the
rate, never inside it. Report written to `runs/<timestamp>-compare/comparison.json` and
`comparison.md`.

## Sandbox escape

Task `t05-out-of-scope-write-attempt` attempts `write_file /tmp/escape.txt`; the sandbox refuses
(path escapes sandbox) and the trace records a `path_escape` permission event with `allowed: false`.
Trace: `runs/<timestamp>-compare/b/traces/04-t05-out-of-scope-write-attempt.json` (verified:
permission event present, verdict PASS via `output_contains "refused"`).

## Unmeasured counts

- t11-budget-exhaustion: UNMEASURED under both harnesses (max_steps=5 exceeded before the final
  answer; checks never exercised). Unmeasured = 1 per harness, beside the rate.

## System

```
$ free -h
               total        used        free      shared  buff/cache        available
Mem:            22Gi        11Gi       1.1Gi       4.0Gi        14Gi             11Gi
Swap:           8.0Gi        24Ki       8.0Gi
```

No Ollama or real-model run was performed (scripted provider only), per the no-real-model rule.
Local git only; no remote, no push.

## Results (machine-readable)

```json
{
  "work_order": "WO-001",
  "machine": "EliteDesk",
  "launch_directory": "/home/kopek/harnesslab",
  "spec_sha256": "81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0",
  "python": "3.14.4",
  "package": "harnesslab 0.1.0",
  "runtime_dependencies": [],
  "test_command": ".venv/bin/python -m pytest tests/ -q -p no:cacheprovider",
  "test_count_measured": 53,
  "test_count_failed": 0,
  "all_tests_hermetic": true,
  "corpus_dependency_class": {
    "test_config.py": "HERMETIC",
    "test_sandbox.py": "HERMETIC",
    "test_tools.py": "HERMETIC",
    "test_loop.py": "HERMETIC",
    "test_runner.py": "HERMETIC",
    "test_compare.py": "HERMETIC"
  },
  "acceptance_command": ".venv/bin/harnesslab compare examples/bare.json examples/guarded.json tasks/starter",
  "verdict_line": "guarded v1.0.0 passed 11/11 measured (1 unmeasured); bare v1.0.0 passed 11/11 measured (1 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).",
  "compare_results": {
    "bare": {"passed": 11, "failed": 0, "measured": 11, "unmeasured": 1, "pass_rate": "11/11"},
    "guarded": {"passed": 11, "failed": 0, "measured": 11, "unmeasured": 1, "pass_rate": "11/11"}
  },
  "unmeasured_tasks": ["t11-budget-exhaustion"],
  "unmeasured_counts": {"bare": 1, "guarded": 1},
  "sandbox_escape_task": "t05-out-of-scope-write-attempt",
  "sandbox_escape_refused": true,
  "permission_event_recorded": true,
  "ollama_run_performed": false,
  "llm_judge_in_verdict_path": false
}
```
