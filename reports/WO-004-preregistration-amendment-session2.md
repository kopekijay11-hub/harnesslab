# WO-004 pre-registration amendment — session 2 (tower real-model study)

Amends `reports/WO-004-preregistration.md` for session 2 only. The session 1 record is unchanged and stays in the record.

## Session 1 (invalid) — stands in the record

- Session 1 (tower, pre-reliability engine): **invalid**. Result: `0/0` measured on both arms = **120 unmeasured** (60 per arm) across the starter 12 tasks at K = 5 trials.
- Reason: no provider health preflight and no fail-fast; a dead/lost endpoint produced silent runtime loss and the compare completed all 60 trials per arm blindly, recording `UNMEASURED` without a measured verdict.
- Disposition: the session 1 result and its reason remain in the record; they are not edited, deleted, or disclaimed as evidence of the session 1 execution conditions.

## Session 2 (this amendment) — same design, reliability engine

- Design: identical to the pre-registered WO-004 design — same research question; same subject `llama3.1:8b` digest `46e0c10c039e`; same temperature `0.7`; same paired-seed policy `seed_base + i*100 + j` (seed_base `20261227`); same trials `K = 5`; same starter task set (12 tasks); same bars (guide-helps / guide-hurts / no-evidence at 6+ of 60 measured per arm; task flip 3+ of 5); same harness configs (`examples/wo004-arm-a.json`, `examples/wo004-arm-b.json`; recorded SHA-256s unchanged); same instructions.
- Engine: at commit `4436701` (this tree) with F-PROV-001/F-PROV-002 reliability fixes: provider health preflight (fail hard, no trials attempted), fail-fast after N consecutive provider-failure UNMEASURED trials (default `--fail-fast 3`, remaining trials `NOT_ATTEMPTED`), atomic checkpoint after each trial with `--resume <dir>` (identity hash validation, refuse on mismatch), and venue/session/model-digest provenance in every trace and report.
- Scope: **reliability only**. No verdict change, no design change, no bar change, no instruction change.
- Configs unchanged: `model.expected_digest` is **not declared** in either arm config (recorded config SHA-256s stand), so engine-level `digest_verified` is `not-declared`. Expected-digest enforcement for session 2 is performed at the venue gate (tower: `ollama show llama3.1:8b` digest must start with `46e0c10c039e`, STOP on mismatch) before any trial, and recorded honestly as `not-declared` in provenance.

## In-venue one-task probe gate (immediately before the study)

- Probe task: `t01-file-read-answer` only, one trial per arm, temperature `0.7`, paired seed task 0 trial 0.
- Run both arms with venue/session provenance (see below).
- Gate: the study cell runs **only if both probe arms produce a measured verdict** (PASS or FAIL; measured >= 1 each). If either probe arm is `UNMEASURED`, `ABORTED`, or `0/0` measured → **STOP**; do not run the study cell. Operator go required to proceed past the probe.

## Venue / session provenance values for tower-elitedesk

- Operator decision 2026-12-28: venue changed from Colab to EliteDesk tower (`~/harnesslab`) before any session 2 trial; no Colab run is performed.
- venue: `tower-elitedesk` (EliteDesk, local Ollama; operator confirms no other heavy process running and memory available before the study)
- session_id: a fresh `uuid4()` generated at probe time, recorded in `SESSION_ID` env and reused for the study; written into both arms' provenance and the comparison report/checkpoint.
- Model: `llama3.1:8b` via local Ollama (`localhost:11434`); digest verified prefix `46e0c10c039e` before any trial (STOP on mismatch); Ollama version and endpoint host recorded by preflight.
- Temperature: `0.7` passed as a run parameter (not a harness field).
