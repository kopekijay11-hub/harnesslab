# HarnessLab — Spec v0.1

**Approved by Joshua:** 2026-12-26
**One line:** A local workbench for harness engineering — define the harness around an agent, run the same tasks through two versions of it on the same model, and prove which one is better.

## Why this exists

Agent = model + harness. The model reasons; the harness decides what it sees, what tools it can touch, what it costs, and what happens when it gets something wrong. Harness engineering is the discipline of improving that surrounding software with measurement instead of guesswork:

1. Something fails.
2. Find the failure in a trace.
3. Turn it into an eval case.
4. Change the harness (a guide or a sensor).
5. Measure again on the same cases.

HarnessLab makes that loop visible, repeatable, and usable without writing code. It is the product form of work Joshua already does: Nemesis (sensors — checks after the agent acts), the eval harness (measurement), AGENTS.md / work-order rules (guides — steer before the agent acts).

## Vocabulary (used everywhere in the product)

- **Guide** — feedforward control. Steers before the agent acts: instructions, tool descriptions, allowed tools, permissions, budgets, context rules.
- **Sensor** — feedback control. Checks after the agent acts: tests, validators, output checks, red-team cases, human approval.
- **Harness** — one complete, named, versioned set of guides + sensors + loop settings around a model.
- **Task** — one job given to the agent, with a checkable expected outcome.
- **Run** — one execution of one task under one harness version. Produces a trace.
- **Trace** — the full record of a run: context seen, tool calls, results, cost, time, outcome, failure point.
- **Comparison** — the same task set run under harness A vs harness B on the same model. The headline output.

## What v1 does

### 1. Define a harness (plain config, no code)
A harness is a single JSON/YAML file with a declared schema:
- name + version
- model (provider + model id; local Ollama first, API providers later)
- instructions (system prompt text)
- tools allowed (from a built-in tool set: read file, write file in sandbox, run command in sandbox, calculator, web fetch — each toggleable)
- permissions (sandbox directory only; write yes/no; network yes/no; human approval before write yes/no)
- budgets (max steps, max time, max tokens if reported)
- sensors (output must contain / must not contain, file-exists checks, command-exit checks, JSON-schema check)

### 2. Task sets
- A task set is a folder of task files (JSON, declared schema): prompt, sandbox setup files, expected-outcome checks.
- Ships with a starter set of 12 tasks that exercise the harness, not the model's trivia: file edits, instruction-following under distraction, tool-choice, refusal of out-of-scope writes, recovery from a failing command, etc.
- Any failed run can be saved as a new task ("failure → eval case") with one command / one click.

### 3. Run + trace
- `harnesslab run <harness> <taskset>` executes every task, one at a time, in a fresh sandbox per task.
- Every run writes a timestamped JSON trace + a human-readable summary.
- Deterministic checks only for pass/fail in v1. No LLM judge decides a verdict (judge may be added later as a labelled sensor, never the arbiter).

### 4. Compare A vs B (the headline)
- `harnesslab compare <harnessA> <harnessB> <taskset>` runs both on the same model and task set.
- Report: pass rate per harness, per-task win/loss/flip table, steps, time, tool calls, failure classes.
- Plain-English verdict line at the top, e.g. "Harness B passed 10/12, A passed 7/12. B fixed 3 tasks, broke 0. B used 18% more steps."
- No statistical claim beyond the counts in v1; rates always shown with their denominators.

### 5. Guides/sensors scorecard
- For any harness, list its guides and sensors and flag gaps: no write permission boundary, no output check, no budget, no approval gate, tools allowed but never used, etc.
- Scorecard is descriptive, not a grade out of 100, until the checks earn one.

### 6. Plain-English front door
- `harnesslab ui` — local web page: pick harness A, harness B, task set, press Run, read the comparison. No code, no config editing required to use it.
- CLI remains fully usable; UI is a front door over the same engine, not a second implementation.

## Hard rules (inherited, non-negotiable)

- **Local first.** Runs on the EliteDesk / ProBook. Ollama local models first; no cloud spend, no API key required for v1.
- **Sandboxed by construction.** Agent file/command access is confined to a per-run sandbox directory. A task that tries to write outside it must fail closed and be recorded as a permission event in the trace.
- **Deterministic verdicts.** Pass/fail from declared checks in code. A model never grades its own homework.
- **Structured data.** Timestamped JSON traces, declared schemas, machine-readable results block ending every report.
- **Engagement honesty.** A task only counts as measured if the tools/checks it depends on were actually delivered and exercised; otherwise it is reported as unmeasured, beside the rate, never inside it. (Nemesis WO-031/033 lesson.)
- **No invented claims.** Every number in a report is counted from traces on disk (MEASURED) or labelled DERIVED.
- **Free core / paid convenience** if it ever sells: engine open, charge for hosted/UI/support. Nothing about pricing is decided in v1.

## Out of scope for v1

- Multi-agent orchestration, subagents, routing between models.
- Hosted/cloud version, accounts, billing.
- LLM-as-judge verdicts.
- MCP server support (candidate for v2 once the loop proves itself).
- Nemesis integration (candidate: import Nemesis batteries as sensor task sets — boundary decision later, lanes stay separate until Joshua says merge).

## Build sequence

- **WO-001 (first):** skeleton + harness schema + sandbox runner + starter task set (12) + trace writer + `run` and `compare` CLI + hermetic tests. Proves the loop end-to-end on a scripted fake model (no Ollama needed to verify), then one real local-model smoke run if Ollama is already available — advance notice to Joshua before any local model run.
- **WO-002:** guides/sensors scorecard + failure→eval-case capture.
- **WO-003:** `harnesslab ui` plain-English front door.
- **WO-004:** first real A/B study Joshua designs himself (e.g. with vs without an AGENTS.md-style guide) and a writeup of the measured result.

## Success bar for v1

Joshua, without writing code, can: pick two harness versions, run the starter task set on a local model, and read a plain-English verdict showing which harness passed more tasks, which tasks flipped, and what it cost in steps/time — with every number traceable to a trace file on disk.
