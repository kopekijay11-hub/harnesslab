# Changelog

All notable changes to `harnesslab-workbench` are documented in this file.

## [0.3.4] - 2026-12-30 (WO-021 residuals + independent re-audit)

### Fixed
- **F01 scope: every allowlisted `run_command` under bwrap.** `ls`, `cat`,
  `echo`, and `python3` all run inside the same bubblewrap OS sandbox (whole
  process tree; /work rw; system/interpreter read-only; /etc, /home, /root not
  mounted). Non-python binaries outside /usr get their prefix and
  LD_LIBRARY_PATH binds; missing bubblewrap fails closed for every command.
  Guards cover non-python confinement, symlink escapes, no-bwrap fail-closed,
  and prefix/LD_LIBRARY_PATH binding.
- **F06/F09 token URL.** The UI token is carried in the URL fragment
  (`/#token=...`), never in the query; the page reads it, strips it from the
  address bar, and sends it in `X-HarnessLab-Token`. Query tokens are rejected.
  Report links are tokenless (fetch with the header, open as a blob). The CLI
  prints the fragment URL. Guards cover header-only auth, public shell, and
  tokenless report wiring.
- **F07 allocation rounding.** Consequence allocation now uses half-up rounding
  (2.5 -> 3) instead of Python's banker's rounding; the rule string says
  "half-up". Affects half-integer consequence weights from 0.3.1 onward.
- **F10 coverage-gate scope.** CI has a `fast-subset` job that runs edge/subset
  tests with `-o addopts=""` (no global coverage gate), so a subset cannot fail
  the build solely for not executing every file. The full matrix remains the
  authoritative gate; the release job `needs: pytest`.
- **Release gate / provenance.** Release requires the full pytest matrix
  (`needs: pytest`), verifies the tag matches the package version, and builds/
  checks/smokes before `twine upload` with the scoped token. Added the WO-021
  report JSON and release/report guard tests. This closes the WO-020 0.3.2
  parallel-upload deviation.

### Changed
- Bumped package version to `0.3.4`.
- Test suite: 227 -> 272 tests (+45 WO-021 guard/edge tests); coverage
  85.17% -> 91.34% locally on Python 3.14; gate raised 84 -> 90.
- Allocation rule string changed from `round(...)` to `half-up(...)`.
- Docs: README/CHANGELOG test counts, fragment-token URL, all-command bwrap,
  fast-subset lane, release provenance, and the 0.3.2/0.3.3 deviation record.

### Added
- WO-021 guard/edge tests: importer edges, UI token/report/arm edges, CLI
  usage/option/engine-error edges, study helper edges, tools runner/calculator
  edges, release workflow/report guards, and the independent re-audit.

### Note
- Allocation rounding is a behavior change: 0.3.1-0.3.3 used Python's `round`
  (banker's rounding for half-integers); 0.3.4 uses half-up. This can add one
  trial to tasks with a half-integer weight (e.g. 2.5 -> 3). The allocation
  rule is recorded in every comparison for auditability.

## [0.3.3] - 2026-12-30 (WO-020 CI correction)

### Fixed
- **F01 interpreter-prefix binding**: bind the python3 installation prefix
  (venv root or standalone/toolchain prefix containing lib/lib64) so conda,
  pyenv, and CI toolcache Pythons outside /usr load libpython under bwrap
  (previously exit 127 on Python 3.10-3.13). Adds bind-spec unit tests.
- **Release job**: run the release-consistency check with `-o addopts=""` so it
  does not require the pytest-cov coverage addopts in the release job.

> **Note:** 0.3.2 was uploaded/tagged before the CI-green gate and predates the
> F01 interpreter-prefix bind fix; CI on 0.3.2 was red (Python 3.10-3.13 exit
> 127). 0.3.3 is the corrected release; 0.3.2 is superseded and should not be
> used for standalone/conda/pyenv Pythons.

### Changed
- Bumped package version to `0.3.3`.
- Test suite: 224 -> 227 tests (+3 F01 bind-spec guard tests); coverage 85.17%.

## [0.3.2] - 2026-12-30 (WO-020)

### Fixed
- **F01 confinement**: python3 scripts now run under a bubblewrap OS sandbox
  (whole process tree; `--unshare-all`, `--cap-drop ALL`, sandbox rw at /work,
  interpreter/system read-only). `subprocess`, `os.system`/`os.popen`, and
  `ctypes` can no longer reach `/etc/hostname` or exfiltrate it. Fail closed
  when bubblewrap is unavailable instead of running unconfined. Non-python
  allowlisted commands keep argv/parent-escape guards (not a full OS sandbox).
- **F02 consequence_weight**: reject NaN/Infinity and weights > 1000 in
  `config.py` and the customer importer; cap proportional trial allocation at
  100000 trials/task. Malformed tasksets fail fast instead of hanging/crashing.
- **F03 scripted suffix default**: the per-trial ` [trial:...]` suffix is off
  by default for scripted compares/runs/UI (no default seed base); explicit
  `--temperature`/`--seed-base` still apply it. Real providers keep the
  historical default seed base.
- **F04 setup fixtures**: `setup_files` are materialized as privileged harness
  inputs regardless of the agent-facing `allow_write`, while the agent's own
  writes remain denied. Read-only harnesses that require provided fixtures no
  longer fail.
- **F05 provenance**: corrected `reports/WO-018-report.json` to HEAD ca1e4c6 /
  ci_main_run 52843401735 (tag v0.3.1 -> 1a3e6aa, ci_tag_run 52843084992),
  updated README stale 0.3.0/191 references, pruned superseded dist 0.3.0, and
  added release-consistency guard tests.
- **F06 calibration**: weighted `bar_rate` is clamped to [0,1] with the raw
  value, clamp flag, units, and a by-construction note when `bar` exceeds the
  paired opportunities (no more 1.2 / misleading 0 FPR).
- **LOW trials/UI**: `--trials 0/-1` now exits 2 (and `compare()` raises
  ValidationError) with no report; the UI exposes trials/temperature/seed-base
  controls; `/api/trace` resolves compare runs (top-level a/b layout) with
  explicit arm selection while keeping single-run/direct-arm layouts.

### Added
- WO-020 guard tests for F01-F06 and the LOW trials/UI-trace gaps (224 total).
- Release-consistency check (pyproject/`__version__`/CHANGELOG/README/dist and
  the corrected WO-018 report) run in the release job.
- CI installs bubblewrap for the F01 confinement guard and uses
  `twine upload --skip-existing` for idempotent releases.

### Changed
- Bumped package version to `0.3.2`.
- Test suite: 201 -> 224 tests (+23 WO-020 guard tests); coverage 85.08%.
- Documented: run the full suite for the coverage gate; single-file/subset runs
  use `--no-cov` (subset coverage failures are a gate-scope quirk, not test
  failures).

## [0.3.1] - 2026-12-30 (WO-018)

### Added
- **Consequence-weighted task schema**: tasks carry an optional `consequence_weight`
  (default `1.0`, must be > 0), validated in `config.py` and exposed through
  `harnesslab import-tasks` (CSV/JSON/Markdown) and the UI import preview.
- **Preregistered proportional trial allocation**: each task gets
  `max(1, half-up(base_trials * consequence_weight))` trials per arm, recorded
  in the comparison report (`consequence.task_trials`,
  `consequence.task_weights`, `consequence.allocation_rule`). Uniform when all
  weights are `1.0`. (0.3.1-0.3.3 used Python's `round`, i.e. banker's rounding
  for half-integers; 0.3.4 switches to half-up and records the rule.)
- **Weighted verdict beside unweighted**: `comparison.json` verdict line and
  `consequence.weighted` report each arm's weighted pass rate
  (`sum(weight * pass_rate) / sum(weight)`) beside the unweighted rate, plus
  the weighted delta. One-page Markdown/HTML reports render a Consequence
  section with allocation rule, weighted pass rates, deltas, and verdict.
- **Calibration weighted FPR**: A/A calibration (`harnesslab calibrate`) now
  reports a `weighted` section (weighted average per-task delta rate vs the
  bar-as-rate, with weighted false-positive rate and task weights) beside the
  aggregate and per-task-flip FPR.
- **Docs**: DEV critique credited in this release notes (consequence weighting
  design reviewed per DEV feedback).

### Changed
- Bumped package version to `0.3.1`.
- Test suite: 191 -> 201 tests (+10 WO-018 guard tests).

## [0.3.0] - 2026-12-30

### Added
- **OpenAI-compatible provider (`openai_compatible`)**: any OpenAI-compatible
  chat-completions endpoint configured via `model.base_url`, `model.model_id`,
  and `model.api_key_env` (env var NAME only — the key value is read from the
  environment at request time and never written to config, traces, or
  provenance). Sends the built-in tool schemas and parses tool calls from
  `choices[0].message.tool_calls`, falling back to a plain-text final answer.
- **Provider preflight (openai_compatible)**: `GET {base_url}/models` confirms
  the endpoint is reachable and the named model exists before trial 1; failure
  is a plain refusal with zero trials attempted.
- **UI provider picker (plain English)**: variant builder lets you pick
  Scripted (local deterministic fake), OpenAI-compatible (API:
  `base_url` + `api_key_env`), or Ollama (local model, read-only in the
  builder) in plain English, with `base_url` and `api_key_env` fields shown for
  API providers.
- **Example harness**: `examples/openai-compatible.json` (OpenAI-compatible).
- **Guard tests**: `tests/test_openai_provider.py` with a local fake HTTP
  server covering preflight success/failure, tool calling, final answers, and
  that the API key value never leaks into traces/provenance.

### Changed
- Bumped package version to `0.3.0`.
- `PROVIDERS` now includes `openai_compatible` alongside `scripted` and `ollama`.

## [0.2.1] - 2026-12-30

### Security / audit fixes (WO-016, F01-F11)
- **F01**: `run_command python3` host-FS confinement fail-closed: scripts run in a wrapper whose `open()`/`os.open()` reject anything outside the sandbox root (plus the Python install needed for imports).
- **F02**: `--amend-in-place` is non-destructive by default: amended configs go to `study_root/amended-configs`; the original is touched only with the explicit flag, after a `.source.bak` backup.
- **F03**: model digest verification uses exact equality, not a `startswith` prefix match.
- **F04**: scripted provider mixes `temperature`/`seed` into a deterministic per-trial suffix so `--trials` is honest.
- **F05**: task `setup_files` are mediated through the `write_file`/permission gate.
- **F06**: UI bearer token no longer emitted in fetch query strings (`X-HarnessLab-Token` header only).
- **F07**: compare verdicts carry an explicit no-statistical-significance note and surface the A/A calibration FPR.
- **F08**: `dist/` pruned to the current `harnesslab-workbench` release artifacts only.
- **F09**: report calibration requires an explicit `--calibration` flag (no silent auto-blend).
- **F10**: UI `project_root()` anchored to the source tree, not the launch cwd.
- **F11**: coverage fail-under gate (>=84%) plus targeted tests for unasserted branches.

### Changed
- Bumped package version to `0.2.1`.

## [0.2.0] - 2026-12-29

### Added
- **Calibration (`harnesslab calibrate`)**: A/A calibration command (`src/harnesslab/calibrate.py`) to measure false-positive flip rates and baseline variance across identical harness configurations, with calibration report (`reports/WO-013-calibration-report.md`) and preregistration template (`reports/WO-013-preregistration-template.md`).
- **Import (`harnesslab import-tasks`)**: Nemesis battery import support (`src/harnesslab/importer.py`) and sample battery (`examples/nemesis-battery-sample.json`).
- **Report (`harnesslab report`)**: Integrated calibration and study limits into one-page Markdown/HTML reports (`src/harnesslab/report.py`).

### Changed
- Bumped package version to `0.2.0`.

## [0.1.0] - 2026-12-29

### Added
- Initial public PyPI release of `harnesslab-workbench` (`harnesslab` CLI and local web UI).
- Sandbox-confined tools (`read_file`, `write_file`, `list_dir`, `run_command`, `calculator`), `scripted` and `ollama` providers, `run`, `compare`, `scorecard`, `capture`, `import-tasks`, `study`, `report`, and `ui` commands.
