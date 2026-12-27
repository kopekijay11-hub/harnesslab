"""HarnessLab CLI: `harnesslab run` and `harnesslab compare`."""

from __future__ import annotations

import sys

from .compare import compare
from .runner import run


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: harnesslab run <harness.json> <taskset_dir>", file=sys.stderr)
        print("       harnesslab compare <harnessA.json> <harnessB.json> <taskset_dir>", file=sys.stderr)
        return 2
    command = argv[0]
    if command == "run":
        if len(argv) != 3:
            print("usage: harnesslab run <harness.json> <taskset_dir>", file=sys.stderr)
            return 2
        run_dir = run(argv[1], argv[2])
        print(f"run complete: {run_dir}")
        return 0
    if command == "compare":
        if len(argv) != 4:
            print("usage: harnesslab compare <harnessA.json> <harnessB.json> <taskset_dir>", file=sys.stderr)
            return 2
        report_dir = compare(argv[1], argv[2], argv[3])
        print(f"comparison complete: {report_dir}")
        return 0
    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
