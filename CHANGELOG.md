# Changelog

All notable changes to `harnesslab-workbench` are documented in this file.

## [0.3.1] - 2026-12-30 (WO-018)

### Added
- **Consequence-weighted task schema**: tasks carry an optional `consequence_weight`
  (default `1.0`, must be > 0), validated in `config.py` and exposed through
  `harnesslab import-tasks` (CSV/JSON/Markdown) and the UI import preview.
- **Preregistered proportional trial allocation**: each task gets
  `max(1, round(base_trials * consequence_weight))` trials per arm, recorded in
  the comparison report (`consequence.task_trials`, `consequence.task_weights`,
  `consequence.allocation_rule`). Uniform when all weights are `1.0`.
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
