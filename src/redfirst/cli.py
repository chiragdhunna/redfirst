from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .review import review


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="redfirst")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="compare two revisions of a repository")
    check.add_argument("--repo", type=Path, default=Path("."))
    check.add_argument("--base", default="main")
    check.add_argument("--head", default="HEAD")
    check.add_argument("--description", default=os.environ.get("REDFIRST_DESCRIPTION", ""))
    check.add_argument("--tests", type=Path, help="write the failing tests to this file")
    check.add_argument("--summary", type=Path, help="append a Markdown report to this file")
    check.add_argument("--inputs", type=int, default=150, help="inputs tried per function")
    check.add_argument("--timeout", type=float, default=10)
    check.add_argument("--model", help="a local Ollama model that suggests extra inputs")
    bench = commands.add_parser("bench", help="review the bundled pull requests")
    bench.add_argument("--model", help="compare with this local Ollama model as a reviewer")
    bench.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.command == "check":
        try:
            result = review(
                args.repo, args.base, args.head, args.description,
                count=args.inputs, timeout=args.timeout, model=args.model,
            )  # fmt: skip
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 2
        report = result.markdown()
        print(report)
        if args.summary:
            with args.summary.open("a", encoding="utf-8") as file:
                file.write(report)
        if args.tests and result.blocking:
            args.tests.write_text(result.tests(), encoding="utf-8")
        return 1 if result.blocking else 0

    from . import bench as benchmark

    outcome = benchmark.run(args.model, lambda text: print(text, flush=True))
    print(json.dumps(outcome["summary"], indent=1))
    if args.out:
        args.out.write_text(json.dumps(outcome, indent=1) + "\n", encoding="utf-8")
    return 0
