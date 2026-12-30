# WO-019 — Final full-system audit + grading

**Auditor:** Kilo (audit only; no fixes, model changes, or deletions)  
**Date (UTC):** 2026-12-30T23:26:45Z  
**Working directory:** `/home/kopek/harnesslab`  
**Audited commit:** `ca1e4c66412d3c4eb37d350553ec93cb2f677ab4` (`ca1e4c6`, main)  
**Release/tag:** `v0.3.1` → `1a3e6aa` (one report-only commit behind HEAD)  
**Version:** 0.3.1  
**Overall grade:** **75.0 / 100** (prior WO-015: **84**; **−9.0**)  
**Basis:** simple mean of six category scores: measurement 75, execution 85, security_sandbox 54, ui_front_door 78, docs_release 74, tests 84 → 450/6 = 75.0.

## Premise verification

| Premise | Status | Evidence |
|---|---|---|
| main `ca1e4c6` | VERIFIED | HEAD is `ca1e4c66…`, commit "WO-018: report JSON (CI, PyPI URL)", only adds `reports/WO-018-report.json` |
| v0.3.1 | VERIFIED CONTENT, TAG NOT ON HEAD | Tag → `1a3e6aa` (release commit), one commit behind HEAD. pyproject/`__init__`/wheel/PyPI all 0.3.1. `ca1e4c6` adds only the report JSON, so release content is identical. |
| 201 tests | VERIFIED | `pytest -q` → **201 passed in 18.13s**, coverage **84.93%** (gate 84) |
| CI green | VERIFIED | `52843401735` (ca1e4c6) success, all 5 pytest jobs, release skipped; `52843084992` (1a3e6aa) success including release; `52842932561` (1a3e6aa) success |
| **STOP mismatch** | **CONFIRMED** | WO-018 report says commit `1a3e6aa`, `ci_main_run 52842932561`, `ci_tag_run 52843084992`; both runs are `1a3e6aa`, and the actual ca1e4c6 main run `52843401735` is omitted. README still says 0.3.0 wheel (line 96) and 191 tests (line 289). dist has 0.3.0 + 0.3.1. Substantive regressions also found (F-019-01/02/03/04). The audit proceeds to grade rather than halt because the mismatches are reportable; no fixes applied. |

The package/release content itself is sound: PyPI 0.3.1 wheel/sdist SHA-256 match local `dist/` exactly, `requires_dist` is dev-only, and a clean venv installs 0.3.1 and passes a 12/12 compare/report.

## Test evidence

- Full suite: **201 passed**, **84.93% coverage**, gate 84 (`pyproject.toml` `--cov-fail-under=84`).
- 10 new WO-018 tests in `tests/test_wo018_consequence.py`.
- Targeted closure tests (F02/F09/F10 + reliability): **16 passed** with `--no-cov`.
- Subset quirk: `pytest tests/test_openai_provider.py` → 18 passed but 7.48% coverage/exit 1; a closure subset → 16 passed but 43.59%/exit 1. The full suite is the intended gate.

## Assembled proofs (seven requested paths + release)

| Proof | Result | Evidence |
|---|---|---|
| compare (bare vs guarded, starter, 1 trial) | **PASS** | `runs/20261230-232435-175755-w019-compare`: a 12/12, b 12/12, fixed 0, broke 0, 0 flips |
| report (md + html) | **PASS** | Verdict/Method/Per-Task/Consequence/Limits/Provenance; no-evidence, delta 0; HTML 7,414 bytes |
| import-tasks CSV + import-nemesis JSON | **PASS** | 12 CSV + 4 Nemesis validated/written; overwrite refused; invalid row rejected; UI preview preserves weight 2.5 |
| calibrate (A/A, 200 resamples) | **PASS WITH CAVEAT** | FPR 0.0% (0/200), flip FWER 24.5%, weighted section present; **bar_rate 1.2** (bar 6 / 5 pairs) and FPR 0.0 — metric caveat F-019-06 |
| consequence (weights 3.0/0.4/1.0) | **PASS WITH CAVEAT** | Allocation 3/1/1; B weighted **0.318182** vs unweighted **2/5 = 0.4**; A 1.0/5/5; report Consequence section; calibration weighted section |
| universal fake (per-arm fake OpenAI servers) | **PASS** | 1/1 both; successful `read_file`; final `done`; no key in traces; `api_key_env` only; server received bearer key; wrong-model preflight exit 2, zero trials |
| UI (in-process server matrix) | **PASS WITH ONE KNOWN GAP** | `/`, harnesses, tasksets, scorecard, history, compare 12/12, report, import preview weights, 401/403, harness, run-output trace all PASS. Known gap: `/api/trace` on a **compare** run 404 (handler expects `<run>/traces`; compare writes `a/traces` + `b/traces`); run-output trace 200. |
| release / clean-venv wheel (extra) | **PASS** | Fresh venv + 0.3.1 wheel → version 0.3.1, 12/12 both, report generated; PyPI hashes match |

## Claims vs README/PyPI/WO-018

| Claim | Status | Evidence |
|---|---|---|
| README 201 tests | VERIFIED | 201 passed; changelog 191→201 |
| README line 96 installs 0.3.0 wheel | STALE | Current is 0.3.1; PyPI latest 0.3.1 |
| README line 289 says 191 tests | STALE | Current is 201 |
| PyPI 0.3.1 published/installable | VERIFIED | Exists; wheel/sdist hashes match local dist; clean venv 12/12/report; dev-only deps; Python ≥3.10 |
| PyPI description inherits README | STALE INHERITED | 0.3.1 sdist/wheel README includes stale 0.3.0/191 lines |
| WO-018 report commit/CI IDs | PARTIAL MISMATCH | Commit `1a3e6aa` ≠ HEAD `ca1e4c6`; both CI IDs are `1a3e6aa`; `52843401735` omitted |
| v0.3.1 tag on HEAD | TAG NOT ON HEAD | Tag → `1a3e6aa`; HEAD `ca1e4c6` is report-only |
| dist current artifacts only | PARTIAL | 0.1.0 gone, but 0.3.0 remains alongside 0.3.1 |
| clean-venv smoke | VERIFIED | 0.3.1, 12/12, report |
| consequence feature | VERIFIED WITH CAVEATS | Allocation/weighted/report/calibrate work; floor/rounding and bar_rate 1.2 caveats |
| universal fake | VERIFIED | 1/1, tool call, no key leak, preflight 2 |
| UI core | VERIFIED WITH GAPS | Core matrix PASS; compare-trace 404, no knobs, report `?token=` residual |

## Prior findings closure (WO-015 F01–F12)

| ID | WO-015 | Status now | Evidence |
|---|---|---|---|
| F01 | MEDIUM host-FS access | **NOT CLOSED / BYPASSED → HIGH** | `subprocess`/`os.system`/`ctypes` read `/etc/hostname` and write it into the sandbox; task passes with `pwned.txt` = EliteDesk (`runs/20261230-231953`). Test only covers `open()`. |
| F02 | MEDIUM amend mutates original | CLOSED | `test_study.py` default/backup tests pass (16/16 targeted). |
| F03 | MEDIUM digest prefix | CLOSED | `providers.py:163` exact `!=`; reliability tests pass. |
| F04 | MEDIUM temp/seed ignored | **PARTIAL / REGRESSED** | Direct provider with None unchanged (`test_trials.py:156`), but engine/CLI default `seed_base=20261227` makes suffix default-on; t-forbid 0/3 default. |
| F05 | MEDIUM setup_files bypass | **PARTIAL / REGRESSION** | allow_write true works; allow_write false does not materialize setup fixtures, so read-only fixture tasks fail (`/tmp/kilo/w019/proofs/setup_gate`). |
| F06 | MEDIUM token in query | PARTIAL | API uses header; report link still `?token=` and initial URL has token. |
| F07 | LOW fixed/broke not statistical | CLOSED | Report Limits/statistical note and explicit no-significance wording. |
| F08 | LOW mixed dist | PARTIAL | 0.1.0 gone; 0.3.0 remains; README points to 0.3.0. |
| F09 | LOW silent calibration blend | CLOSED | `test_wo013_calibrate.py::test_report_no_silent_calibration_blend_without_flag` passes. |
| F10 | LOW cwd-dependent variant path | CLOSED | `test_ui_server.py::test_ui_project_root_anchored_to_source_tree` passes. |
| F11 | LOW no coverage gate | CLOSED WITH QUIRK | Gate exists; full 84.93%; subsets still fail the global gate. |
| F12 | INFO no HIGH | SUPERSEDED | This audit finds HIGH F-019-01/02. |

## Category scores vs WO-015

| Category | WO-015 | WO-019 | Delta | Why |
|---|---:|---:|---:|---|
| measurement | 82 | **75** | −7 | Consequence allocation/weighted math works, but default suffix false failures, unbounded-weight hang/crash, bar_rate 1.2, banker's rounding, and `--trials 0/-1` exit 0 |
| execution | 88 | **85** | −3 | All seven paths execute; 201/84.93; clean venv; CI green; deducts for defaults/0−1/compare-trace gap |
| security_sandbox | 76 | **54** | −22 | HIGH subprocess/ctypes sandbox escape, F05 setup regression, Infinity crash/hang, residual token query; file tools/allowlist/AST/UI auth/preflight/key-non-leak are solid |
| ui_front_door | 82 | **78** | −4 | Core endpoints/compare/report/import/auth/gate pass; compare-trace 404, no knobs, report token residual |
| docs_release | 86 | **74** | −12 | PyPI hashes/clean venv/CI/changelog good; report CI IDs/commit/tag-HEAD, README 0.3.0/191, dist 0.3.0 stale |
| tests | 90 | **84** | −6 | 201/84.93, 10 new tests, 16/16 closure; missing bypass/default-suffix/non-finite/trials/compare-trace tests; subset gate quirk |
| **Overall** | **84** | **75.0** | **−9.0** | Mean of six; security/docs/measurement drags |

## Findings, ranked

1. **HIGH — F-019-01: `run_command python3` confinement bypass.** The wrapper patches only `builtins.open`/`os.open`; `subprocess.run(["cat","/etc/hostname"])`, `os.system`, and `ctypes.CDLL(None).open/read` all read `/etc/hostname` and write it into the sandbox (`runs/20261230-231953`, `pwned.txt` = EliteDesk; task passed with `file_contains`). F01 is not closed; the README's "fail-closed wrapper" is misleading. Fix: real OS confinement (bubblewrap/firejail/container/seccomp) or remove host access; add subprocess/ctypes/symlink regression tests.
2. **HIGH — F-019-02: unbounded/non-finite `consequence_weight`.** Importer writes `Infinity` (non-standard JSON) and accepts `1e308`; compare raises `OverflowError` for Infinity (exit 1) and attempts ~1e308 trials for 1e308 (timeout/exit 124). No `math.isfinite`/cap. A malformed/imported taskset can crash or hang the pipeline. Fix: validate finite/capped, reject non-standard JSON, cap allocation, test.
3. **MEDIUM-HIGH — F-019-03: default scripted suffix is on and mutates answers.** Default `seed_base=20261227` makes `ScriptedProvider` append ` [trial:…]` even without `--temperature/--seed-base`; an `output_not_contains "trial:"` task fails 0/3 by default. F04's test only covers direct provider calls with None. Fix: default None for scripted or keep the suffix out of the checked answer; engine/CLI regression test.
4. **MEDIUM — F-019-04: `allow_write:false` suppresses setup fixtures (F05 over-correction).** A read-only harness with `setup_files notes/value.txt` and `min_tool_calls read_file 1` fails (file not found); allow_write true passes. Fix: privileged setup fixtures or `setup_allow_write` default true; test both.
5. **MEDIUM — F-019-05: WO-018 report/tag/README/dist provenance mismatch (the "STOP mismatch").** Report commit `1a3e6aa`/CI IDs `52842932561`+`52843084992` are both tag commits; ca1e4c6 run `52843401735` omitted; tag not on HEAD; README 0.3.0/191; dist 0.3.0+0.3.1. Package content is correct (PyPI/dist hashes match). Fix: correct report JSON/IDs, refresh README, prune/document dist, add release-consistency check.
6. **MEDIUM — F-019-06: weighted calibration `bar_rate` can be 1.2 (>1) with FPR 0.0 by construction.** `bar_rate = bar/total_pairs` (3 tasks/5 pairs, bar 6); the weighted per-task rate and aggregate bar/opportunities units mix; test checks keys only. Fix: clamp/explain or use a per-task weighted bar; document units; add range/small-set tests.
7. **LOW — F-019-07: banker's rounding** (weight 2.5 base 1 → 2 trials, not 3); rule says "round" ambiguous. Fix: specify half-up/floor/ceil and test.
8. **LOW — F-019-08: `--trials 0/-1`** exit 0 with 0/0 meaningless reports; no validation. Fix: require ≥1 and exit 2; test.
9. **LOW — F-019-09: UI compare hardcodes 1 trial/default seed/no knobs; `/api/trace` 404 for compare runs; report link still `?token=`.** Run-output trace works. Fix: UI knobs or documented defaults, compare a/b trace layout, header/one-time token; test.
10. **LOW — F-019-10: test gaps + subset coverage quirk.** No bypass/default-suffix/non-finite/trials/compare-trace tests; targeted pytest subsets exit 1 on coverage despite passing (7.48%/43.59%). Fix: add tests; scope/document the gate.

## Delivery

- Added `reports/WO-019-audit.json`, `reports/WO-019-audit.md`, `reports/WO-019-ci.json`.
- Committed and pushed as the WO-019 audit commit; source tree otherwise unchanged (no fixes/models/deletions).
- `reports/WO-019-ci.json` contains the three GitHub Actions runs, commit/tag mapping, PyPI file hashes, local-dist matches, and the WO-018 report mislabel note.
- The audited commit is `ca1e4c6`; the delivery commit is the audit commit that adds these report files. Generated `runs/` and `.coverage` are gitignored/untracked and not staged.
