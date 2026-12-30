# WO-014 pre-registration — Calibrated Stronger-Model Harness A/B

**Status:** Pre-registered template (derived from A/A calibration). No model run performed. Operator GO required before any probe/study trial.

**Calibration basis:** `20261229-220418-968662` (`permutation`, 2000 resamples, seed `20261229`).

## Research question

Does the Arm B harness configuration change measured pass rate vs Arm A (baseline) on `tasks/starter/` (`12` tasks x `5` trials = `60` opportunities/arm) for `ollama:qwen3:14b`, under calibrated decision bars?

## Subject / arms (freeze before study)

- Subject model: `ollama:qwen3:14b` (`num_ctx=8192` explicit in both configs and CLI).
- Arm A: `<examples/arm-a.json>` — baseline instructions/config.
- Arm B: `<examples/arm-b.json>` — candidate instructions/config.
- Budgets/permissions/tools: identical across arms unless the treatment explicitly tests a budget/permission change.

## Task set (freeze before study)

- `tasks/starter/` (`12` tasks).

## Design (fixed before data)

- Trials: `K = 5` per task per arm (`60` measured opportunities per arm max).
- Temperature: `0.7`.
- Seed base: `20261229`. Paired seed policy identical across arms: `seed = seed_base + i*100 + j`.
- Interleaved paired execution: for each `(task i, trial j)` run Arm A then Arm B before advancing.
- Fail-fast: `3` consecutive provider-failure UNMEASURED trials => abort; mark remaining `NOT_ATTEMPTED`.
- Deterministic checks only; no LLM judge.

## Calibrated bars / decision rules (derived from A/A calibration)

- **guide-helps:** Arm B passes exceed Arm A by `>= 6` of `60` measured (calibrated two-sided FPR `<= 5%`: `0.00%` at `+/-6`; stricter `<= 1%` bar is `>= 6`).
- **guide-hurts:** Arm A passes exceed Arm B by `>= 6` of `60` measured.
- **no-evidence / inconclusive:** neither bar fires (`|B - A| < 6`).
- **Task flip:** per-task delta `>= 4` of `5` trials (calibrated family-wise FPR `<= 5%` across `12` tasks: `0.00%`; stricter `<= 1%` flip bar is `>= 4`).
- **Prior uncalibrated bar reference:** at `+/-6` aggregate, measured FPR was `0.00%`; at `>=3` per-task flip, measured family-wise FPR was `25.35%`.
- **Floor-limited rule:** if neither bar fires and BOTH arms pass `<= 12/60` (`<= 20%`), report "floor-limited" (not "no-effect").
- **Missing-data / abort rule (least-favourable-fill):** `UNMEASURED`/`NOT_ATTEMPTED` trials are filled least-favourably to the claim being tested; report both observed and filled counts.
- **Probe exclusion:** probe results never counted in study aggregate.

## Execution constraints

- No model run without operator GO.
- Digest gate: commit full `expected_digest` in both arm configs before study trials.
- Final report must include calibrated FPR limits in the `## Limits` section.
