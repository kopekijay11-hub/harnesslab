"""HarnessLab CLI: `harnesslab run` and `harnesslab compare`.

Prints the plain-English verdict line to stdout in addition to the output
path, so a user sees the answer without opening a file.
"""

from __future__ import annotations

import json
import os
import secrets
import sys

from . import __version__
from .capture import CaptureError
from .compare import compare
from .config import ValidationError
from .importer import TaskImportError, import_tasks_file
from .providers import PreflightError
from .report import ReportError, generate_report
from .runner import run
from .study import StudyError, run_study
from .ui_server import make_server


def _run_verdict_line(run_dir: str) -> str:
    with open(os.path.join(run_dir, "summary.json"), "r", encoding="utf-8") as fh:
        summary = json.load(fh)
    harness = summary["harness"]["name"]
    version = summary["harness"]["version"]
    model = summary["harness"]["model"]
    taskset = summary["taskset"]
    return (f"{harness} v{version} ({model}) over task set {taskset}: "
            f"passed {summary['passed']}/{summary['measured']} measured "
            f"({summary['unmeasured']} unmeasured), "
            f"failed {summary['failed']}/{summary['measured']} measured.")


def _compare_verdict_line(report_dir: str) -> str:
    with open(os.path.join(report_dir, "comparison.json"), "r", encoding="utf-8") as fh:
        report = json.load(fh)
    return report["verdict_line"]


def _print_usage(stream=None) -> None:
    if stream is None:
        stream = sys.stdout
    print("usage: harnesslab run <harness.json> <taskset_dir>", file=stream)
    print("       harnesslab compare <harnessA.json> <harnessB.json> <taskset_dir>", file=stream)
    print("       harnesslab scorecard <harness.json> [--taskset <dir>]", file=stream)
    print("       harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id <id>]", file=stream)
    print("       harnesslab import-tasks <file> --out <taskset_dir> [--format csv|json|markdown] [--dry-run]", file=stream)
    print("       harnesslab study <harnessA.json> <harnessB.json> <taskset_dir> [options]", file=stream)
    print("       harnesslab report <run_dir> [--bar N] [--flip-bar N]", file=stream)
    print("       harnesslab ui [--port 8765] [--host 127.0.0.1] [--allow-remote] [--allow-ollama]", file=stream)
    print("       harnesslab --help | -h | --version | -V", file=stream)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        _print_usage(sys.stderr)
        return 2
    command = argv[0]
    if command in ("--help", "-h"):
        _print_usage(sys.stdout)
        return 0
    if command in ("--version", "-V"):
        print(f"harnesslab {__version__}")
        return 0
    try:
        if command == "run":
            if len(argv) != 3:
                print("usage: harnesslab run <harness.json> <taskset_dir>", file=sys.stderr)
                return 2
            run_dir = run(argv[1], argv[2])
            print(_run_verdict_line(run_dir))
            print(f"run complete: {run_dir}")
            return 0
        if command == "compare":
            if len(argv) < 4:
                print("usage: harnesslab compare <harnessA.json> <harnessB.json> <taskset_dir>", file=sys.stderr)
                print("       [--trials K] [--temperature T] [--seed-base N] [--fail-fast N] [--timeout T] [--resume DIR] [--venue NAME] [--session-id ID] [--num-ctx N] [--run-label LABEL]", file=sys.stderr)
                return 2
            harness_a = argv[1]
            harness_b = argv[2]
            taskset = argv[3]
            rest = argv[4:]
            trials = 1
            temperature = None
            seed_base = 20261227
            fail_fast = 3
            timeout = None
            resume_dir = None
            venue = os.environ.get("HARNESSLAB_VENUE", "local")
            session_id = os.environ.get("HARNESSLAB_SESSION_ID")
            num_ctx = 8192
            run_label = None
            i = 0
            while i < len(rest):
                if rest[i] == "--trials" and i + 1 < len(rest):
                    trials = int(rest[i + 1]); i += 2
                elif rest[i] == "--temperature" and i + 1 < len(rest):
                    temperature = float(rest[i + 1]); i += 2
                elif rest[i] == "--seed-base" and i + 1 < len(rest):
                    seed_base = int(rest[i + 1]); i += 2
                elif rest[i] == "--timeout" and i + 1 < len(rest):
                    timeout = float(rest[i + 1]); i += 2
                elif rest[i] == "--fail-fast" and i + 1 < len(rest):
                    fail_fast = int(rest[i + 1]); i += 2
                elif rest[i] == "--resume" and i + 1 < len(rest):
                    resume_dir = rest[i + 1]; i += 2
                elif rest[i] == "--venue" and i + 1 < len(rest):
                    venue = rest[i + 1]; i += 2
                elif rest[i] == "--session-id" and i + 1 < len(rest):
                    session_id = rest[i + 1]; i += 2
                elif rest[i] == "--num-ctx" and i + 1 < len(rest):
                    num_ctx = int(rest[i + 1]); i += 2
                elif rest[i] == "--run-label" and i + 1 < len(rest):
                    run_label = rest[i + 1]; i += 2
                else:
                    print(f"unknown argument: {rest[i]}", file=sys.stderr)
                    return 2
            report_dir = compare(harness_a, harness_b, taskset,
                                 trials=trials, temperature=temperature,
                                 seed_base=seed_base,
                                 fail_fast_consecutive_unmeasured=fail_fast,
                                 timeout=timeout,
                                 resume_dir=resume_dir, venue=venue,
                                 session_id=session_id, num_ctx=num_ctx,
                                 run_label=run_label)
            print(_compare_verdict_line(report_dir))
            print(f"comparison complete: {report_dir}")
            return 0
        if command == "scorecard":
            return _scorecard_main(argv[1:])
        if command == "capture":
            return _capture_main(argv[1:])
        if command == "import-tasks":
            return _import_tasks_main(argv[1:])
        if command == "ui":
            return _ui_main(argv[1:])
        if command == "study":
            return _study_main(argv[1:])
        if command == "report":
            return _report_main(argv[1:])
        print(f"unknown command: {command}", file=sys.stderr)
        return 2
    except PreflightError as exc:
        print(f"preflight refused: {exc}", file=sys.stderr)
        return 2
    except (CaptureError, ReportError, StudyError, TaskImportError, ValidationError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _study_main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="harnesslab study")
    parser.add_argument("harness_a")
    parser.add_argument("harness_b")
    parser.add_argument("taskset_dir")
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--seed-base", type=int, default=20261229)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--fail-fast", type=int, default=3)
    parser.add_argument("--venue", default=os.environ.get("HARNESSLAB_VENUE", "local"))
    parser.add_argument("--session-id", default=os.environ.get("HARNESSLAB_SESSION_ID"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--probe-task", default=None)
    parser.add_argument("--allow-no-gpu", action="store_true")
    parser.add_argument("--amend-in-place", action="store_true")
    args = parser.parse_args(argv)

    study_root = run_study(
        args.harness_a,
        args.harness_b,
        args.taskset_dir,
        trials=args.trials,
        temperature=args.temperature,
        seed_base=args.seed_base,
        fail_fast_consecutive_unmeasured=args.fail_fast,
        timeout=args.timeout,
        num_ctx=args.num_ctx,
        venue=args.venue,
        session_id=args.session_id,
        output_dir=args.output_dir,
        probe_task_id=args.probe_task,
        allow_no_gpu=args.allow_no_gpu,
        amend_in_place=args.amend_in_place,
    )
    print(_compare_verdict_line(os.path.join(study_root, "study")))
    print(f"study complete: {study_root}")
    return 0


def _report_main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="harnesslab report")
    parser.add_argument("run_dir")
    parser.add_argument("--bar", type=int, default=6)
    parser.add_argument("--flip-bar", type=int, default=3)
    args = parser.parse_args(argv)

    result = generate_report(args.run_dir, bar=args.bar, flip_bar=args.flip_bar)
    print(result["verdict_line"])
    print(f"report markdown: {result['md_path']}")
    print(f"report html: {result['html_path']}")
    return 0


def _ui_main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="harnesslab ui")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--allow-remote", action="store_true",
                        help="allow binding to a non-localhost host")
    parser.add_argument("--allow-ollama", action="store_true",
                        help="allow running ollama (real-model) harnesses from the UI")
    args = parser.parse_args(argv)

    if args.host != "127.0.0.1" and not args.allow_remote:
        print("refusing to bind to non-localhost host without --allow-remote: "
              "anyone who can reach the port can run tasks", file=sys.stderr)
        return 2
    if args.host != "127.0.0.1" and args.allow_remote:
        print("warning: binding to non-localhost host "
              + args.host + "; anyone who can reach the port can run tasks")

    token = secrets.token_urlsafe(32)
    httpd = make_server(args.host, args.port, token, args.allow_ollama)
    url = "http://" + args.host + ":" + str(args.port) + "/?token=" + token
    print("HarnessLab UI: " + url)
    print("open the URL above; every API request carries this token")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.server_close()
    return 0


def _scorecard_main(argv: list[str]) -> int:
    from .scorecard import scorecard
    taskset_dir = None
    if "--taskset" in argv:
        i = argv.index("--taskset")
        if i + 1 >= len(argv):
            print("usage: harnesslab scorecard <harness.json> [--taskset <dir>]", file=sys.stderr)
            return 2
        taskset_dir = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    if len(argv) != 1:
        print("usage: harnesslab scorecard <harness.json> [--taskset <dir>]", file=sys.stderr)
        return 2
    try:
        summary = scorecard(argv[0], taskset_dir)
    except (ValidationError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(summary["plain_english"])
    print(f"scorecard report: {summary['report_dir']}")
    return 0


def _capture_main(argv: list[str]) -> int:
    from .capture import capture
    out_dir = None
    capture_id = None
    i = 0
    while i < len(argv):
        if argv[i] == "--out":
            if i + 1 >= len(argv):
                print("usage: harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id <id>]", file=sys.stderr)
                return 2
            out_dir = argv[i + 1]
            i += 2
        elif argv[i] == "--id":
            if i + 1 >= len(argv):
                print("usage: harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id <id>]", file=sys.stderr)
                return 2
            capture_id = argv[i + 1]
            i += 2
        else:
            i += 1
    positionals = [a for a in argv if not a.startswith("--")]
    # remove the flag values we already consumed
    positionals = [a for a in positionals if a != out_dir and a != capture_id]
    if len(positionals) < 2 or not out_dir:
        print("usage: harnesslab capture <run_dir> <task_id> --out <taskset_dir> [--id <id>]", file=sys.stderr)
        return 2
    try:
        result = capture(positionals[0], positionals[1], out_dir, capture_id)
    except (CaptureError, ValidationError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(result["plain_english"])
    print(f"captured: {result['task_path']}")
    return 0


def _import_tasks_main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="harnesslab import-tasks")
    parser.add_argument("file")
    parser.add_argument("--out", required=True, dest="out_dir")
    parser.add_argument("--format", default="auto", dest="fmt")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    result = import_tasks_file(args.file, args.out_dir, fmt=args.fmt, dry_run=args.dry_run)
    print(result["preview"])
    if args.dry_run:
        print(f"dry-run: {result['count']} task(s) validated (nothing written)")
    else:
        print(f"imported {result['count']} task(s) into {result['out_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
