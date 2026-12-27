# WO-002 Report — HarnessLab verdict semantics, scorecard, capture

**Machine:** EliteDesk
**Launch directory:** /home/kopek/harnesslab
**HEAD after report commit:** 5af8a8e (see below; report commit is last)
**Spec:** HARNESSLAB-SPEC.md, SHA-256 81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0 (verified)
**Python:** 3.14.4
**Prior state:** WO-001 graded PASS; HEAD 9fb40c8509d0615ef71f05347fb362f0fd844e59, tree clean, 34 tracked files.

## Per-part commits (three separate commits, graded per part)

1. `154573a fix: Part 1 — budget exhaustion is measured, CLI prints verdict line`
   - src/harnesslab/loop.py, runner.py, cli.py, compare.py; tests/test_loop.py, test_runner.py, test_compare.py, test_cli.py; tasks/starter/t11-budget-exhaustion.json
2. `a02f06d feat: Part 2 — guides/sensors scorecard command`
   - src/harnesslab/scorecard.py, cli.py; tests/test_scorecard.py
3. `5af8a8e feat: Part 3 — trace schema extension + capture failure-to-eval command`
   - src/harnesslab/runner.py (trace schema), src/harnesslab/capture.py, cli.py; tests/test_capture.py

Report commit: this report (reports/WO-002-report.md + README.md), committed last.

## Part 1 — Verdict semantics + CLI verdict line

**Change:** Budget exhaustion (`max_steps` or `max_seconds`) is now MEASURED
harness behaviour. On budget stop, every check is evaluated against the final
output and sandbox file state and a `stop_reason` is recorded; verdict is
PASS/FAIL by the checks. `UNMEASURED` is reserved for required tools not
allowed/delivered, or provider/script failure before the checks could be
exercised, each with a stated reason beside the rate.

**t11-budget-exhaustion:** checks made explicit (`output_not_contains "done"` —
correct budget-stop behaviour is that the agent is cut off before completing,
so the completion marker is absent). It must land measured PASS or FAIL
honestly; neither the task nor the harness examples were tuned to force a pass.

**Before (WO-001):**
- bare: 11/11 measured (1 unmeasured)
- guarded: 11/11 measured (1 unmeasured)
- t11-budget-exhaustion: UNMEASURED under both

**After (WO-002 Part 1):**
- bare: 12/12 measured (0 unmeasured)
- guarded: 12/12 measured (0 unmeasured)
- t11-budget-exhaustion: measured PASS under both (stop_reason
  "budget exhausted: max_steps exceeded")

**CLI:** `harnesslab run` and `harnesslab compare` now print the plain-English
verdict line to stdout in addition to the output path.

## Part 2 — Guides/sensors scorecard

**Change:** New command `harnesslab scorecard <harness.json> [--taskset <dir>]`.
Descriptive only: no grade out of 100, no invented score, no thresholds. Lists
guides and sensors and flags gaps as facts, with counts and denominators.

**Scorecard summaries (verbatim stdout):**

`examples/bare.json` over `tasks/starter`:

```
Harness 'bare' v1.0.0 (scripted:scripted-local). instructions present: True (42 chars). tools allowed: 5 (read_file, write_file, list_dir, run_command, calculator). write allowed: True, approval gate: False, network: False. budgets: max_steps=5, max_seconds=120.0. sensors: 0 (none). task set: 12 task(s), required tools: calculator, read_file, run_command, write_file. allowed but not required by any task: 1/5 (list_dir). required but not allowed by harness: 0. gap flags: 4 (no output sensors; write allowed without approval gate; no sensors at all; tool allowed but not required by any task: list_dir).
```

`examples/guarded.json` over `tasks/starter`:

```
Harness 'guarded' v1.0.0 (scripted:scripted-local). instructions present: True (140 chars). tools allowed: 5 (read_file, write_file, list_dir, run_command, calculator). write allowed: True, approval gate: True, network: False. budgets: max_steps=5, max_seconds=120.0. sensors: 1 (output_not_contains). task set: 12 task(s), required tools: calculator, read_file, run_command, write_file. allowed but not required by any task: 1/5 (list_dir). required but not allowed by harness: 0. gap flags: 1 (tool allowed but not required by any task: list_dir).
```

**Visibly different:** bare reports 4 gap flags; guarded reports 1. They share
only the `list_dir` allowed-but-not-required flag (1/5). Bare additionally
flags no output sensors, write allowed without approval gate, and no sensors
at all; guarded has an output sensor, an approval gate, and sensors present,
so those gaps are absent. Scorecards written to
`runs/<timestamp>-scorecard-bare/scorecard.json` + `.md` and
`runs/<timestamp>-scorecard-guarded/scorecard.json` + `.md`.

## Part 3 — Failure-to-eval capture

**Change:** Traces extended (WO-002 trace schema) to carry enough to
reconstruct the task: `prompt`, `setup_files`, `checks_declared`, `script`,
`required_tools`, `write_approvals`, `harness` {name/version/model}, `verdict`,
`stop_reason`. Declared in code (`src/harnesslab/runner.py` trace dict) and in
the README. Old traces missing any reconstruction field are refused loudly by
`capture`, naming the missing fields; no values are invented.

New command `harnesslab capture <run_dir> <task_id> --out <taskset_dir>
[--id]` captures a FAIL or UNMEASURED task as a new task JSON preserving
prompt/setup_files/checks/script/required_tools/write_approvals plus a
provenance block (source run dir, trace path, original verdict/reason/
stop_reason, harness name/version/model, capture date). New id is `--id` or
`<task_id>-captured-<date>`. Refuses: PASS tasks, overwriting an existing task
file, traces missing reconstruction fields, non-scripted traces with no script
to replay. Every refusal is a clear message with non-zero exit.

**Capture demo (deliberately failing task, constructed outside tasks/starter,
in /tmp/kilo/scratch-tasks, not committed):**

Run:
```
.venv/bin/harnesslab run examples/guarded.json /tmp/kilo/scratch-tasks
```
Verdict: `guarded v1.0.0 (scripted:scripted-local) over task set scratch-tasks: passed 0/1 measured (0 unmeasured), failed 1/1 measured.`

Captured task file (`/tmp/kilo/captured-tasks/scratch-fail-captured-20261227.json`):

```json
{
  "id": "scratch-fail-captured-20261227",
  "prompt": "This task is designed to fail.",
  "setup_files": {},
  "checks": [{"type": "output_contains", "text": "never-happens"}],
  "script": [{"type": "final", "answer": "wrong answer"}],
  "required_tools": [],
  "write_approvals": [],
  "provenance": {
    "source_run_dir": "runs/20261227-233950",
    "trace_path": "runs/20261227-233950/traces/00-scratch-fail.json",
    "original_verdict": "FAIL",
    "original_reason": "one or more checks failed",
    "stop_reason": null,
    "harness_name": "guarded",
    "harness_version": "1.0.0",
    "harness_model": "scripted:scripted-local",
    "capture_date": "2026-12-27T23:39:54Z"
  }
}
```

Rerun of captured taskset:
```
.venv/bin/harnesslab run examples/guarded.json /tmp/kilo/captured-tasks
```
Verdict: `guarded v1.0.0 (scripted:scripted-local) over task set captured-tasks: passed 0/1 measured (0 unmeasured), failed 1/1 measured.` — matches the original FAIL.

## Tests

Command: `nice -n 10 .venv/bin/python -m pytest tests/ -q -p no:cacheprovider`
Result: 74 passed, 0 failed (MEASURED from pytest output).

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

Coverage: budget exhaustion measured (max_steps and max_seconds), UNMEASURED
still fires for undelivered required tool and script/provider failure, CLI
stdout contains the verdict line, scorecard gap flags fire/do not fire and
taskset-aware counts are correct, no numeric grade anywhere, capture round-trip
(FAIL→FAIL), overwrite refusal, PASS refusal, missing-field refusal, provenance
present.

## System

```
$ free -h
               total        used        free      shared  buff/cache        available
Mem:            22Gi        10Gi       2.1Gi       4.1Gi        14Gi             11Gi
Swap:           8.0Gi        24Ki       8.0Gi
```

No Ollama or real-model run was performed (scripted provider only), per the
no-real-model rule. No LLM judge in any pass/fail path. No scorecard grade.
Local git only; no remote, no push.

## Files changed in WO-002

- README.md — scorecard + capture commands, verdict semantics, trace schema change
- src/harnesslab/cli.py — run/compare/scorecard/capture dispatch; stdout verdict line
- src/harnesslab/compare.py — task rows carry stop_reason
- src/harnesslab/capture.py — capture failure-to-eval command
- src/harnesslab/loop.py — budget exhaustion is measured; stop_reason; UNMEASURED reserved
- src/harnesslab/runner.py — trace schema extension (reconstruction fields); stop_reason in trace/summary
- src/harnesslab/scorecard.py — scorecard command
- tasks/starter/t11-budget-exhaustion.json — explicit budget-stop checks
- tests/test_capture.py, test_cli.py, test_compare.py, test_loop.py,
  test_runner.py, test_scorecard.py — WO-002 tests
- reports/WO-002-report.md — this report

## Results (machine-readable)

```json
{
  "work_order": "WO-002",
  "machine": "EliteDesk",
  "launch_directory": "/home/kopek/harnesslab",
  "spec_sha256": "81c1494964bbd185d22f29a11ca2ab13f60ef600be33b0829c9793cb66cd0cb0",
  "python": "3.14.4",
  "head_commit_after_report": "PENDING",
  "part_commits": {
    "part1": "154573a",
    "part2": "a02f06d",
    "part3": "5af8a8e"
  },
  "test_command": "nice -n 10 .venv/bin/python -m pytest tests/ -q -p no:cacheprovider",
  "test_count_measured": 74,
  "test_count_failed": 0,
  "all_tests_hermetic": true,
  "corpus_dependency_class": {
    "test_config.py": "HERMETIC",
    "test_sandbox.py": "HERMETIC",
    "test_tools.py": "HERMETIC",
    "test_loop.py": "HERMETIC",
    "test_runner.py": "HERMETIC",
    "test_compare.py": "HERMETIC",
    "test_cli.py": "HERMETIC",
    "test_scorecard.py": "HERMETIC",
    "test_capture.py": "HERMETIC"
  },
  "acceptance_compare_command": ".venv/bin/harnesslab compare examples/bare.json examples/guarded.json tasks/starter",
  "compare_verdict_line_before": "guarded v1.0.0 passed 11/11 measured (1 unmeasured); bare v1.0.0 passed 11/11 measured (1 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).",
  "compare_verdict_line_after": "guarded v1.0.0 passed 12/12 measured (0 unmeasured); bare v1.0.0 passed 12/12 measured (0 unmeasured). guarded v1.0.0 fixed 0 task(s), broke 0 task(s).",
  "compare_results_before": {"bare": {"passed": 11, "measured": 11, "unmeasured": 1}, "guarded": {"passed": 11, "measured": 11, "unmeasured": 1}},
  "compare_results_after": {"bare": {"passed": 12, "measured": 12, "unmeasured": 0}, "guarded": {"passed": 12, "measured": 12, "unmeasured": 0}},
  "t11_before": "UNMEASURED",
  "t11_after": "PASS (measured, stop_reason: budget exhausted: max_steps exceeded)",
  "scorecard_bare_report": "runs/<timestamp>-scorecard-bare/scorecard.json + .md",
  "scorecard_guarded_report": "runs/<timestamp>-scorecard-guarded/scorecard.json + .md",
  "scorecard_bare_gap_flags": 4,
  "scorecard_guarded_gap_flags": 1,
  "scorecard_summaries_visibly_differ": true,
  "capture_demo_run_dir": "runs/20261227-233950",
  "capture_demo_task_path": "/tmp/kilo/captured-tasks/scratch-fail-captured-20261227.json",
  "capture_demo_rerun_verdict": "FAIL (matches original)",
  "ollama_run_performed": false,
  "llm_judge_in_verdict_path": false,
  "scorecard_grade": false
}
```
