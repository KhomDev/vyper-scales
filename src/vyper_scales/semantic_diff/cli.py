from __future__ import annotations

import argparse
import json
import sys

from ..report_output import discard_previous_output, write_or_print
from .artifact import load_artifact
from .compare import compare
from .compiler import compile_artifact
from .policy import load_policy
from .render import render_json, render_markdown, render_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vyper-semantic-diff",
        description="Compare Vyper compiler artifacts and execution traces.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    compare_parser = subparsers.add_parser("compare", help="compare two JSON artifacts")
    compare_parser.add_argument("baseline")
    compare_parser.add_argument("candidate")
    compare_parser.add_argument("--policy")
    compare_parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    compare_parser.add_argument("--output")

    compile_parser = subparsers.add_parser("compile", help="capture one compiler artifact")
    compile_parser.add_argument("source")
    compile_parser.add_argument("--compiler", default="vyper")
    compile_parser.add_argument("--evm-version", default="prague")
    compile_parser.add_argument("--optimize", choices=("gas", "codesize", "none"), default="gas")
    compile_parser.add_argument("--project-root")
    compile_parser.add_argument("--traces")
    compile_parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "compile":
            discard_previous_output(args.output, [args.source, args.traces, args.compiler])
            artifact = compile_artifact(
                args.compiler,
                args.source,
                evm_version=args.evm_version,
                optimize=args.optimize,
                project_root=args.project_root,
                traces=args.traces,
            )
            write_or_print(json.dumps(artifact, indent=2, sort_keys=True) + "\n", args.output)
            return 0

        discard_previous_output(args.output, [args.baseline, args.candidate, args.policy])
        report = compare(
            load_artifact(args.baseline),
            load_artifact(args.candidate),
            load_policy(args.policy),
        )
        renderers = {"text": render_text, "json": render_json, "markdown": render_markdown}
        write_or_print(renderers[args.format](report), args.output)
        return report.exit_code
    except Exception as exc:
        print(f"vyper-semantic-diff: ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
