# WO-004 pre-registration amendment — session 3 (Colab GPU)

**Status:** Venue changed from `tower-elitedesk` to `colab-gpu` by operator decision (2026-12-28) before any session 3 trial. Session 3 runs on Colab (tower busy). No model run is performed by this amendment. Operator go required before any trial.

Amends `reports/WO-004-preregistration.md` for session 3 only. Sessions 1-2 records stand unchanged.

## Sessions 1-2 record — stands in the record

- Session 1 (tower, pre-reliability engine): **invalid**. Result: `0/0` measured on both arms = **120 unmeasured** (60 per arm). Reason: no provider health preflight and no fail-fast; silent runtime loss.
- Session 2 (tower-elitedesk, reliability engine): **aborted**. Arm A `2/32 measured` (8 unmeasured, 20 not attempted), Arm B `0/0 measured` (60 not attempted). Aborted by fail-fast after 3 consecutive Ollama provider timeouts. Compare ran arm A fully before arm B (sequential ordering), so Arm B never ran. Bars verdict: **no-evidence/inconclusive**.
- Both records remain in the record; not edited, deleted, or disclaimed.

## Session 3 (this draft) — fresh study, same design

- Design: identical to pre-registered WO-004 — same research question; same subject `llama3.1:8b` digest `46e0c10c039e`; same temperature `0.7`; same paired-seed policy `seed_base + i*100 + j` (seed_base `20261227`); same trials `K = 5`; same starter task set (12 tasks); same bars (guide-helps / guide-hurts / no-evidence at 6+ of 60 measured per arm; task flip 3+ of 5); same harness configs and instructions.
- Engine: at commit `541e5ed` (this tree) with WO-004.3 fixes: interleaved paired trials (arm A then arm B per unit), provider timeout/health, capture of Ollama FAIL traces.
- Scope: **reliability + ordering fix**. No verdict change, no design change, no bar change.

### Interleaved paired trial order (compare engine change)

- Compare executes paired units in deterministic order: for each task index `i`, trial index `j`, run arm A then arm B before advancing to the next `(i, j)`.
- Same paired seeds as pre-registered (`seed_base + i*100 + j`, identical in both arms).
- Checkpoint keys are per-arm per-unit: `{task_id}::{trial}::{a|b}`. Resume skips completed units and continues interleaved.
- Fail-fast counts consecutive provider failures across the interleaved stream.
- Partial report after abort shows both arms progressed (counts balanced within one paired unit at abort).

### Provider timeout / health / retry policy

- **Timeout:** explicit config/CLI with documented default `120.0` seconds (justified from session-2 measurements: max observed trial 68.0s, mean 39.7s, median 38.2s; default ~2x max observed to bound hangs under CPU load). Config: `model.timeout` (optional, positive number). CLI: `--timeout T` for `harnesslab compare`. Never infinite.
- **Health check:** before each paired unit, the ollama provider performs a lightweight `GET /api/version` health check (5s timeout). Unhealthy = provider-failure UNMEASURED, counted through existing fail-fast accounting, plain reason in trace (`provider failed before checks exercised: provider unhealthy`). No silent retry of a trial that produced a verdict.
- **Retry policy:** transport failures before a response are retried only if explicitly configured: `max_retries` (default 0 = no retry), `retry_delay` (default 1.0s). Any retry is bounded, recorded in trace (`provider_retries` field), and must be stated in the session-3 amendment before use. Default: no retry.

### Venue / session provenance

- Operator decision 2026-12-28: venue changed from `tower-elitedesk` to `colab-gpu` before any session 3 trial; tower is busy (OrbitAlgo USD testing). No Colab run is performed by the agent.
- venue: `colab-gpu` (Colab GPU, T4-class; operator confirms compute-units balance >= 10 before the study, STOP if under 10)
- session_id: fresh `uuid4()` generated at probe time, recorded in `/content/.session-id` and reused for the study; written into both arms' provenance and the comparison report/checkpoint.
- Model: `llama3.1:8b` via Ollama on Colab; `model.expected_digest` declared in both arm configs (full digest `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e` from session-2 verified record). Preflight hard-fails on mismatch (`digest_verified=true` on match). Ollama version and endpoint host recorded by preflight.
- `num_ctx`: `8192` explicit in both arm configs and CLI default; identical across arms; recorded in traces/provenance/aggregate.

## In-venue one-task probe gate (immediately before the study)

- Probe task: `t01-file-read-answer` only, one trial per arm, temperature `0.7`, paired seed task 0 trial 0.
- Run both arms with venue/session provenance.
- Gate: study runs **only if both probe arms produce a measured verdict** (PASS or FAIL; measured >= 1 each). If either probe arm is `UNMEASURED`, `ABORTED`, or `0/0` measured → STOP.

## Capture rule (FAIL traces)

- FAIL captures into `tasks/captured/` with dedupe rule: task_id + sha256 of the captured artifact key; never overwrite; log `deduped` and skip if duplicate.
- Capture accepts measured FAIL traces from ollama provider (with script preserved in trace); refuses PASS, UNMEASURED, missing reconstruction fields, overwrite.
- Real-model FAIL traces are capturable with provenance preserved. (Scripted/ollama FAIL capture path is code-supported; real-session capture remains limited by whether the run produced a capturable FAIL trace with script.)

## Resume / probe / aggregate rules (WO-004.4)

- **Resume:** reruns only NOT_ATTEMPTED units; never re-rolls measured or unmeasured units. Completed checkpoint keys represent executed units with traces only; NOT_ATTEMPTED units are not marked completed. Resume refuses a probe-marked run dir (`probe.marker`).
- **Probe separation:** probe runs use a distinct run label/dir (`*-probe`) and write `probe.marker`; probe results excluded from study aggregate; study resume cannot target probe dir.
- **Aggregate source of truth:** comparison report counts are derived from on-disk trace records per (task,trial) (authoritative), preventing in-memory placeholder drift on abort/resume.

## Deliverable

- This amendment (`reports/WO-004-preregistration-amendment-session3.md`) — operator go required before any trial.
- Session 3 study report (`reports/WO-004-study-session3.md`) committed last on tower after import: bars verdict first, per-arm counts, probe result, run dir, honest limits.
