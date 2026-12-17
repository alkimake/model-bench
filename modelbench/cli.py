"""Benchmark an existing model server, one request at a time."""

import argparse
import http.client
import os
import sys
from pathlib import Path


def prefill(value):
    if value == "0":
        return []
    sizes = [int(v) for v in value.split(",")]
    if len(set(sizes)) != len(sizes) or not all(0 < n <= 4194304 for n in sizes):
        raise argparse.ArgumentTypeError(
            "Give distinct token counts from 1 to 4194304 or 0 to skip."
        )
    return sizes


def output_flags(p):
    p.add_argument(
        "-o", "--out", type=Path, default=Path("runs"), help="Run directory (default: runs)"
    )
    p.add_argument(
        "-f",
        "--format",
        dest="formats",
        action="append",
        choices=["html", "csv", "json"],
        help="Repeat to select exports (default: all three)",
    )


def parser():
    from . import runner

    p = argparse.ArgumentParser(prog="modelbench", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list", help="Show task IDs, no server needed")
    check = sub.add_parser("check", help="Validate the sandbox and fixtures offline")
    start = sub.add_parser("run", help="Run or resume a suite and export results")
    for cmd in (ls, check, start):
        cmd.add_argument(
            "suite",
            choices=[*runner.SUITES, "all"],
            **({} if cmd == start else {"nargs": "?", "default": "all"}),
        )
    start.add_argument(
        "-m",
        "--model",
        action="append",
        required=True,
        help="Server model ID, repeat for multiple models",
    )
    start.add_argument(
        "--base-url",
        default=os.getenv("MODELBENCH_BASE_URL", "http://127.0.0.1:8080/v1"),
        help="API base including /v1 (default: MODELBENCH_BASE_URL or http://127.0.0.1:8080/v1)",
    )
    start.add_argument("--engine", default="", help="Optional engine name for reports")
    start.add_argument("--label", help="Unique display name for a single configuration")
    start.add_argument("--task", action="append", help="Only run this task ID (repeatable)")
    start.add_argument(
        "-r",
        "--rounds",
        type=int,
        default=5,
        help="Pi and throughput repetitions (default: 5). Quality runs once.",
    )
    start.add_argument(
        "--temperature", type=float, default=0.2, help="Pi sampling temperature (default: 0.2)"
    )
    start.add_argument("--seed", type=int, help="First Pi seed, incremented each round")
    start.add_argument(
        "--context", type=int, default=32768, help="Pi context window in tokens (default: 32768)"
    )
    start.add_argument(
        "--prefill",
        type=prefill,
        default=runner.throughput.DEFAULT_PREFILL,
        help="Comma-separated prefill lengths, or 0 for decode only",
    )
    start.add_argument(
        "--api",
        choices=["llama", "chat"],
        default="llama",
        help="Throughput method: llama.cpp native routes or calibrated chat",
    )
    output_flags(start)
    report = sub.add_parser("export", help="Rebuild offline reports from checkpoints")
    output_flags(report)
    return p


def main(argv=None):
    try:
        from . import pi, quality, runner
        from .report import export
    except ModuleNotFoundError as exc:
        if exc.name != "yaml":
            raise
        print("modelbench: Install PyYAML with python3 -m pip install -e .", file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError) as exc:
        print(f"modelbench: Invalid fixtures.yaml: {exc}", file=sys.stderr)
        return 1
    p = parser()
    a = p.parse_args(argv)
    try:
        if a.command == "list":
            for suite in runner.SUITES if a.suite == "all" else [a.suite]:
                for k, v in runner.workloads(suite, runner.throughput.DEFAULT_PREFILL).items():
                    print(
                        f"{suite:12} {k:20} {v.get('title', v.get('group')) if isinstance(v, dict) else str(v)[:62]}"
                    )
        elif a.command == "check":
            if a.suite in ("all", "pi"):
                print("Pi sandbox:", ", ".join(pi.versions(True)))
                pi.validate(runner.TASKS)
            if a.suite in ("all", "quality"):
                quality.checks()
            if a.suite in ("all", "throughput"):
                print(
                    "Throughput uses HTTP only. Server timings and cache counts are verified at run time."
                )
        else:
            if a.command == "run":
                if (
                    a.label
                    and len(a.model) != 1
                    or len(set(a.model)) != len(a.model)
                    or not all(a.model)
                ):
                    p.error("Give distinct model IDs and use --label with only one model")
                if a.task and a.suite == "all":
                    p.error("Select a single suite with --task")
                if a.rounds < 1 or not 0 <= a.temperature <= 2 or a.context < 4096:
                    p.error("Use positive rounds, temperature 0–2 and context >=4096")
                runner.run(a)
            export(a.out, a.formats or ["html", "csv", "json"])
    except KeyboardInterrupt:
        print("\nStopped. Repeat the command to resume.", file=sys.stderr)
        return 130
    except (
        AssertionError,
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        http.client.HTTPException,
    ) as exc:
        print(f"\nmodelbench: {exc}", file=sys.stderr)
        return 1
    return 0
