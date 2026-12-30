# WO-013 report — A/A calibration & Nemesis battery import

**Date (UTC):** 2026-12-30
**Operator:** Joshua (Kopek)
**Agent:** Kilo (tower implementation + trace resampling only; no model run)
**Work order:** WO-013 (A/A calibration + Nemesis battery import)

---

## Summary

1. **`harnesslab calibrate` (`src/harnesslab/calibrate.py`):**
   - Paired permutation (`--method permutation`) and within-task bootstrap (`--method bootstrap`) resampling on existing compare/study traces.
   - Live A/A mode (`--aa <harness.json> <taskset_dir>`) running the exact same harness config on both arms, tagging `comparison.json` (`aa_mode: true`, `aa_harness_sha256`), and computing empirical null false-positive rates (FPR).
   - Report Limits integration (`src/harnesslab/report.py`): `harnesslab report` auto-loads `calibration.json` (or `--calibration <path>`) and appends measured FPR and recommended `<= 5%` FPR bars to the `## Limits` section in `report.md` and `report.html`.
   - Next-study preregistration template generator (`--prereg-out <path>`) populating calibrated aggregate and per-task flip bars (`reports/WO-013-preregistration-template.md`).
2. **Nemesis battery import (`src/harnesslab/importer.py`):**
   - `harnesslab import-nemesis <file.json> --out <taskset_dir>` (and `harnesslab import-tasks --format nemesis` / auto-detection) converts Nemesis battery JSON (`cases` + `assertions`/`sensors` + `files`/`fixtures`) into HarnessLab tasksets with deterministic sensors (`output_contains`, `output_not_contains`, `file_exists`, `file_contains`, `command_exit_zero`, `min_tool_calls`) and per-task `provenance`.
   - Sample fixture added at `examples/nemesis-battery-sample.json` (4 cases, verified end-to-end under scripted `compare`).

---

## Measured calibration on existing WO-004 & WO-005 traces (2000 paired permutations, seed `20261229`)

| Study | Run dir | Model | Observed A / B (delta) | Aggregate bar `+/-6` FPR | `<= 5%` agg bar | Per-task flip `>= 3` FWER | `<= 5%` flip bar |
|---|---|---|---|---:|---:|---:|---:|
| WO-004 (session 3) | `runs/20261229-061531-950934-compare` | `ollama:llama3.1:8b` | 14/60 vs 12/60 (`-2`) | **3.40%** (68/2000) | `+/-5` | **12.60%** | `>= 5` |
| WO-005 | `runs/20261229-191143-627174-study` | `ollama:qwen3:14b` | 36/60 vs 33/60 (`-3`) | **0.00%** (0/2000) | `+/-6` | **25.35%** (507/2000) | `>= 4` |

**Key takeaway:** The pre-registered aggregate bar (`+/-6` of 60) is well-calibrated (`0.0%–3.4%` two-sided FPR across both studies), whereas the uncalibrated per-task flip bar (`>= 3` of 5 across 12 tasks) carries a **12.6%–25.4% family-wise false-positive rate** under the A/A null. Raising the per-task flip bar to `>= 4` (or `>= 5`) in future studies keeps family-wise FPR `<= 5%` (captured in `reports/WO-013-preregistration-template.md`).

---

## Machine-readable summary (JSON)

```json
{
  "work_order": "WO-013",
  "model_runs_performed": 0,
  "calibration": {
    "iterations": 2000,
    "seed": 20261229,
    "method": "permutation",
    "wo004": {
      "bar_6_fpr": 0.034,
      "flip_3_fwer": 0.126,
      "recommended_bar_5pct": 5,
      "recommended_flip_bar_5pct": 5
    },
    "wo005": {
      "bar_6_fpr": 0.0,
      "flip_3_fwer": 0.2535,
      "recommended_bar_5pct": 6,
      "recommended_flip_bar_5pct": 4
    }
  },
  "nemesis_sample_fixture": "examples/nemesis-battery-sample.json",
  "preregistration_template": "reports/WO-013-preregistration-template.md"
}
```
