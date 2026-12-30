# Changelog

All notable changes to `harnesslab-workbench` are documented in this file.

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
