# Changelog

All notable changes to `harnesslab-workbench` are documented in this file.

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
