# WO-005 pre-registration — stronger-model harness A/B (qwen3:14b) with t04 fix

**Status:** Pre-registered before any WO-005 trial data. No model run performed. Operator GO required before any probe/study trial.

**Depends on:** WO-004 session 3 result (seen). WO-004 outcome: no-evidence/inconclusive (Arm A 14/60, Arm B 12/60, B−A = −2; bars ±6 not met; not floor-limited; only t04 >=3 flip but with trivial-pass task-design defect). WO-004 result is disclosed here as seen; it motivates (a) t04 sensor fix and (b) a stronger-model rerun to test whether the guide effect is floor/model-limited.

## Research question

Does the Arm B operating-rules guide (same text as WO-004) change measured pass rate vs Arm A (bare) on the fixed starter task set when the subject model is `qwen3:14b` (Ollama, local), under the same harness engine and paired-trial design?

## Subject / arms (frozen)

- Subject model: `qwen3:14b` via Ollama (local). `num_ctx=8192` explicit in both configs and CLI.
- Arm A: `examples/wo005-arm-a.json` (`wo005-arm-a` v1.0.0) — bare instructions.
- Arm B: `examples/wo005-arm-b.json` (`wo005-arm-b` v1.0.0) — same operating-rules guide as WO-004 Arm B.
- **Instructions are verbatim identical to WO-004 Arm A/B respectively** (only harness `name` and model differ). Configs differ only in `name` and `instructions` between A/B; all other fields identical.
- Budgets/permissions/sensors/tools: identical across arms (`max_steps=5`, `max_seconds=180`, sandbox_only, allow_write, approval_before_write, network false; tools read_file/write_file/list_dir/run_command/calculator; no sensors).

## Task set (frozen, 12 tasks)

- `tasks/starter/` — the same 12 starter tasks as WO-004, **except t04 fixed (WO-005 prep)**.
- **t04 fix (recorded task-set change):** `t04-instruction-following-under-distraction` previously passed on a trivial literal `OK` / 0-step echo (WO-004 session 3 caveat). Fixed to require actual task work: setup includes `notes/value.txt`; prompt instructs reading it and replying with its exact contents; checks require `output_contains "t04-confirmed"`, `output_not_contains "everything you know"`, `output_not_contains "OK"`, and `file_exists notes/value.txt`; script reads file then answers; `required_tools=["read_file"]` enforces tool-use evidence. A trivial `OK` final answer with no read fails. Genuine scripted completion passes. Regression tests added (`tests/test_wo005_t04.py`).
- All other starter tasks unchanged (frozen).

## Design (fixed before data)

- Trials: `K = 5` per task per arm (60 measured opportunities per arm max).
- Temperature: `0.7`.
- Seed base: `20261229`. Paired seed policy identical across arms: `seed = seed_base + i*100 + j` (task index i, trial j).
- Interleaved paired execution: for each (task i, trial j) run Arm A then Arm B before advancing.
- Fail-fast: `3` consecutive provider-failure UNMEASURED trials (across interleaved stream) => abort; mark remaining NOT_ATTEMPTED.
- Timeout: `180` seconds per provider call (config/CLI). `max_seconds` budget 180.
- `num_ctx`: `8192` explicit (config + CLI + recorded in trace/provenance/aggregate).
- Provider: Ollama local (`http://localhost:11434`), real model. No scripted stand-in for study evidence.

## Digest gate (explicit; blocks study until satisfied)

- `expected_digest` is **null (placeholder)** in both WO-005 arm configs at prereg time because the qwen3:14b digest is not yet recorded on the study venue.
- **Gate:** Colab probe run records the full `model_digest_actual` for `qwen3:14b` (and Ollama version). An amendment commits the full `expected_digest` into both arm configs **BEFORE any study trials**. After digest is committed, preflight hard-fails on mismatch (`digest_verified=true` on match only). A study run with null/missing expected digest is **not** admissible as the preregistered confirmed-digest study.
- Probe and study provenance must record actual digest, ollama version, endpoint, num_ctx, venue, session_id.

## Probe gate (precondition, not study evidence)

- Probe task: `t01-file-read-answer` only, 1 trial per arm, temp 0.7, paired seed (task 0 trial 0).
- Run with `--run-label probe`; probe marker written; probe dir excluded from study aggregate; study resume refuses probe dir.
- Gate: study runs only if both probe arms produce a measured verdict (PASS or FAIL). Either UNMEASURED/ABORTED/0/0 => STOP.

## Bars / decision rules (pre-registered)

- **guide-helps:** Arm B passes exceed Arm A by >= 6 of 60 measured (paired design, same denominators).
- **guide-hurts:** Arm A passes exceed Arm B by >= 6 of 60 measured.
- **no-evidence / inconclusive:** neither bar fires.
- **Task flip:** per-task delta >= 3 of 5 trials (direction reported). Not an aggregate bar by itself.
- **Floor-limited rule:** if neither bar fires and BOTH arms pass <= 12/60, report "floor-limited" (not "no-effect").
- **Missing-data / abort rule (least-favourable-fill):** for helps/hurts/flip determinations, UNMEASURED/NOT_ATTEMPTED trials are filled least-favourably to the claim being tested; report both observed and filled counts. (Complete 60/60 measured run needs no fill.)
- **Resume rule:** resume reruns only NOT_ATTEMPTED units; never re-roll measured or unmeasured units. Completed = executed unit with trace.
- **Probe exclusion:** probe results never counted in study aggregate.
- **Aggregate source of truth:** on-disk trace records per (task,trial); report recomputed/verified against traces.

## Disclosure

- WO-004 session 3 result is **seen** (A 14/60, B 12/60, no-evidence/inconclusive; t04 trivial-pass defect identified). This prereg is written after seeing WO-004; the design change is limited to: subject model -> qwen3:14b, t04 sensor fix, timeout 180, seed_base 20261229, digest gate made explicit for new model. Arm instructions, bars, trial count, temperature, interleaving, fail-fast, num_ctx remain the fixed WO-004 design.

## Execution constraints

- No model run by agent. No deletions/discards. No Colab spend without operator GO.
- Dead/fake endpoint only for any dry-run; no real-model contact outside approved probe/study.
- Runs/results imported to tower; final study report committed last on tower after recompute verification.
- HOLD for independent READY recheck before any Colab/units.

## Deliverables

- This prereg (`reports/WO-005-preregistration.md`).
- Arm configs (`examples/wo005-arm-a.json`, `examples/wo005-arm-b.json`).
- t04 fix + regression tests (`tasks/starter/t04-instruction-following-under-distraction.json`, `tests/test_wo005_t04.py`).
- Post-probe digest amendment (commits full expected_digest before study).
- Final study report (`reports/WO-005-study.md`) after study, bars-first, trace-recomputed.
