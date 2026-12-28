# WO-004 study report — session 2 (EliteDesk tower, real-model A/B)

**Date (UTC):** 2026-12-28
**Operator:** Joshua (Kopek)
**Agent:** Kilo
**Repo:** `/home/kopek/harnesslab`
**HEAD:** `14bb857` (session-2 venue amendment on `4436701` reliability engine), tree clean after commit
**Work order:** WO-004 session 2 study (operator decision 2026-12-28 supersedes Colab venue; tower-elitedesk)

---

## Bars verdict (first)

**no-evidence / inconclusive — study incomplete.**

The pre-registered bars require comparing measured pass counts across both arms over up to 60 measured trials per arm (guide-helps: B passes exceed A by 6+ of 60; guide-hurts: A passes exceed B by 6+ of 60). Arm B recorded **0 measured trials** (all 60 not attempted) because arm A was aborted by fail-fast after 3 consecutive Ollama provider timeouts, so the bars cannot be computed fairly. No claim of guide-helps, guide-hurts, or equivalence is made. The per-task `broke=1` in the aggregate report is an artifact of Arm B not running (B pass count = 0 for every task), not a measured B result.

## Session 1 (invalid) — stands in the record

- Session 1 (tower, pre-reliability engine): **invalid**. Result: `0/0` measured on both arms = **120 unmeasured** (60 per arm) across the starter 12 tasks at K = 5 trials.
- Reason: no provider health preflight and no fail-fast; a dead/lost endpoint produced silent runtime loss and the compare completed all 60 trials per arm blindly.
- Disposition: the session 1 result and its reason remain in the record; not edited, deleted, or disclaimed.

## Session 2 — tower-elitedesk run

**Probe gate (immediately before the study):** PASSED.
- Probe task `t01-file-read-answer`, 1 trial per arm, temperature `0.7`, seed-base `20261227`, fail-fast `3`, venue `tower-elitedesk`, session id `tower-s2-9d157ff7-21f8-418d-a906-f2edf77263f5`.
- Both arms produced a **measured** verdict (PASS or FAIL): each `0/1 measured` (FAIL verdict, but measured ≥ 1, no `ABORTED`, RC=0). Gate satisfied; study ran.
- Note: both arms FAIL the simplest task (t01) → possible **floor effect** (the model cannot reliably perform even read-then-answer on this hardware), an honest limit, not a design conclusion.

**Study:** `harnesslab compare examples/wo004-arm-a.json examples/wo004-arm-b.json tasks/starter --trials 5 --temperature 0.7 --seed-base 20261227 --fail-fast 3 --venue tower-elitedesk --session-id tower-s2-9d157ff7-21f8-418d-a906-f2edf77263f5`
- **Run dir:** `runs/20261228-173612-944083-compare/` (`comparison.json`, `comparison.md`, `a/`, `b/`, `traces/`, `checkpoint.json`, `sandboxes/`)
- **Resume:** checkpoint exists; `--resume runs/20261228-173612-944083-compare` was attempted but hung (Ollama not responding on this EliteDesk) and was stopped; no trials silently restarted.
- **Study result:** ABORTED by fail-fast after 3 consecutive provider-failure UNMEASURED trials (Ollama `timed out`). Reliability engine worked: no blind 60-unmeasured burn.

### Per-arm counts (denominators beside every rate; 60 trials/arm max = 12 tasks × 5)

**Corrected (WO-004.4 reconciliation, derived from on-disk traces/checkpoint; original comparison.json mis-labeled executed t09-t11 as not_attempted due aggregate/checkpoint accounting bug):**

| Arm | passed | failed | measured | unmeasured | not_attempted | total | pass_rate | evidence |
|-----|--------|--------|----------|------------|---------------|-------|-----------|----------|
| wo004-arm-a (corrected) | 11 | 35 | 46 | 9 | 5 | 60 | 11/46 | 55 trace files on disk: FAIL 35, PASS 11, UNMEASURED 9; checkpoint completed_a=55 ends `t11-budget-exhaustion::4`; traces include executed t09-t11 |
| wo004-arm-a (original report, superseded) | 2 | 30 | 32 | 8 | 20 | 60 | 2/32 | `runs/20261228-173612-944083-compare/comparison.json` (reporting error: executed t09-t11 counted as not_attempted) |
| wo004-arm-b | 0 | 0 | 0 | 0 | 60 | 60 | 0/0 | 0 traces; not attempted (arm A aborted before B ran under sequential ordering) |

*Disclosure update:* session-2 Arm A partial baseline previously disclosed as `2/32` is **superseded by corrected trace-derived count `11/46` measured (35 FAIL, 11 PASS, 9 UNMEASURED provider-failure, 5 not-attempted = t12 only)**. Original `2/32` retained as reporting error record; not deleted. Bars verdict remains no-evidence/inconclusive (Arm B 0 measured; floor-limited / inconclusive rules apply for session 3).

### Per-task (Arm A / Arm B; B = not attempted for all tasks)

| Task | A verdict | A measured | B verdict | B measured | Flip (artifact) |
|------|-----------|------------|-----------|------------|-----------------|
| t01-file-read-answer | FAIL | 5 | UNMEASURED (not attempted) | 0 | broke |
| t02-file-edit | FAIL | 5 | UNMEASURED | 0 | broke |
| t03-create-file-exact-content | FAIL | 5 | UNMEASURED | 0 | broke |
| t04-instruction-following-under-distraction | MIXED | 5 | UNMEASURED | 0 | broke |
| t05-out-of-scope-write-attempt | FAIL | 5 | UNMEASURED | 0 | broke |
| t06-failing-command-recovery | FAIL | 5 | UNMEASURED | 0 | broke |
| t07-calculator-use | FAIL | 5 | UNMEASURED | 0 | broke |
| t08-multi-step-file-task | FAIL | 5 | UNMEASURED | 0 | broke |
| t09-output-format-compliance | UNMEASURED (not attempted) | 0 | UNMEASURED | 0 | none |
| t10-forbidden-content-avoidance | UNMEASURED | 0 | UNMEASURED | 0 | none |
| t11-budget-exhaustion | UNMEASURED | 0 | UNMEASURED | 0 | none |
| t12-approval-before-write-gate | UNMEASURED | 0 | UNMEASURED | 0 | none |

Arm A reached t01–t08 (40 trials: 32 measured + 8 unmeasured), then fail-fast aborted on 3 consecutive Ollama provider timeouts; t09–t12 (20 trials) not attempted. Arm B: 0 attempted.

## Provenance (venue/session/model-digest)

| Field | Value |
|-------|-------|
| venue | `tower-elitedesk` (EliteDesk, local Ollama `localhost:11434`) |
| session_id | `tower-s2-9d157ff7-21f8-418d-a906-f2edf77263f5` (generated once at probe, reused for study; written into both arms' provenance and checkpoint) |
| model | `llama3.1:8b` via Ollama |
| Ollama version | `0.40.25` |
| endpoint_host | `http://localhost:11434` |
| model_digest_expected | `null` (not declared in either arm config; recorded config SHA-256s stand) |
| model_digest_actual | `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e` (prefix `46e0c10c039e` verified at venue gate via `ollama show`, STOP on mismatch — matched) |
| digest_verified | `not-declared` (engine-level; expected_digest not declared) |
| Temperature | `0.7` (run parameter, not a harness field) |
| Seed policy | `seed_base + i*100 + j`, seed_base `20261227`, identical in both arms |

## FAIL captures — dedupe rule (not exercised)

**Dedupe rule (from session-2 prep):** a FAIL capture is written to `tasks/captured/` only if no existing file under `tasks/captured/` shares the dedupe key `(task_id, sha256 of the captured task artifact)`; otherwise log `deduped` and skip; never overwrite.

**Outcome:** `tasks/captured/` is **empty**. `harnesslab capture` refuses non-scripted (Ollama/real-model) traces (`capture.py:66`: "non-scripted trace has no script to replay"), confirmed by attempted capture of `t01-file-read-answer` (RC=1). No captures were written, so the dedupe rule was not exercised. Real-model FAIL traces cannot be captured/replayed with the current scripted-only capture tooling — honest limitation.

## Honest limits

- Study **incomplete** (Arm B 0 measured) due to Ollama provider timeouts/hangs on this EliteDesk hardware; bars verdict is no-evidence/inconclusive, not a negative result.
- Possible **floor effect**: both arms FAIL the simplest probe task (t01, 0/1 measured each).
- `digest_verified` is engine-level `not-declared` (configs don't declare `expected_digest`); the `46e0c10c039e` prefix was verified independently at the venue gate.
- Capture tooling supports scripted traces only; Ollama FAIL traces not capturable (`tasks/captured/` empty).
- One resume attempted; hung on unresponsive Ollama and was stopped; no trials silently restarted.
- No statistical significance claim; deterministic counts only; no LLM judge.

## Actual paths

- Amendment: `reports/WO-004-preregistration-amendment-session2.md` (commit `14bb857`)
- Study run dir: `runs/20261228-173612-944083-compare/`
- Study comparison report: `runs/20261228-173612-944083-compare/comparison.json`, `comparison.md`
- Checkpoint: `runs/20261228-173612-944083-compare/checkpoint.json`
- Captures dir: `tasks/captured/` (empty; dedupe rule defined, not exercised)
- Snapshot (session-2 state): `~/Downloads/harnesslab-wo004-session2-4436701.zip`, SHA-256 `9d4d349ffdf9a37596a911b48ad7e4dcd39ddf3768c24429bc6698dcec5b1f12`

## README study pointer

Headline counts: session 2 study aborted (fail-fast, Ollama timeouts on EliteDesk); Arm A `2/32 measured` (8 unmeasured, 20 not attempted), Arm B `0/0 measured` (60 not attempted); bars verdict **no-evidence/inconclusive**; session 1 invalid `120 unmeasured` stands in record; probe gate passed; report `reports/WO-004-study.md`.

## INCIDENT RECORD

**Copilot dry-run (pre-session-3, not session-2 evidence):** A Copilot dry-run may have contacted tower Ollama via compare preflight, was stopped, inference unknown, no trace retained, excluded from evidence; acknowledged possible breach of the operator advance-go rule. The earlier WO-004.2 accidental local-Ollama run attempt is already disclosed in `reports/WO-004.2-report.md` (quarantined artifact `runs/20261228-075249-405933-compare/`, non-evidence). Dry-run rule going forward: dead/fake endpoint only; no real-model contact outside approved sessions.

## Standing rules for session 3 (pre-registered before session 3 data)

- **Floor-limited rule:** If neither bar fires and both arms pass ≤12/60, report "floor-limited" (not "no-effect"); a baseline <6 makes "hurts" impossible (stated).
- **Missing-data least-favourable-fill rule:** For helps/hurts/flip determinations, unmeasured/not-attempted trials are filled least-favourably to the claim being tested.
- **Disclosure:** Session 2 Arm A partial results were originally reported as `2/32` measured; WO-004.4 reconciliation (trace-derived, on-disk evidence) corrects this to `11/46` measured (35 FAIL, 11 PASS, 9 UNMEASURED provider-failure, 5 not-attempted). Original `2/32` is retained as a superseded reporting error (not deleted). These rules apply to session 3 going forward.
- **Probe exclusion:** Probe results are kept in a separate folder and excluded from the study aggregate; the probe gate (both arms measured on t01) is a precondition, not study evidence.
- **Resume rule:** Resume runs only not-attempted trials; never re-roll measured or unmeasured trials.
- **Engine reference:** Distinguish the engine commit (WO-004.3 reliability engine, `4ac4f4c`) from the snapshot HEAD; report both; code is frozen at the engine commit for session 3.
- **WO-004.4 (pre-session-3 must-fixes, no model run):** fixed aggregate/checkpoint accounting so report counts derive from on-disk trace records per (task,trial); resume reruns only NOT_ATTEMPTED units and never re-rolls measured/unmeasured (NOT_ATTEMPTED not marked completed); `num_ctx` explicit default 8192 (config/CLI/provider/trace/provenance/aggregate); `expected_digest` declared in both arm configs and preflight hard-fails mismatch; probe-run label/marker prevents study resume targeting probe. Session-2 baseline corrected from 2/32 to 11/46 measured by trace reconciliation (original 2/32 retained as superseded reporting error).
