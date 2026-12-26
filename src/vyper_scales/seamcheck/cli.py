from __future__ import annotations

import argparse
import sys

from ..report_output import discard_previous_output, write_or_print
from .analyzer import analyze
from .manifest import load_manifest
from .render import render_json, render_markdown, render_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seamcheck",
        description="Check declared adversarial evidence at Vyper external-call seams.",
    )
    parser.add_argument("--manifest", default="seams.toml", help="path to seams.toml")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    parser.add_argument("--output", help="write rendered report to this path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        discard_previous_output(args.output, [args.manifest])
        report = analyze(load_manifest(args.manifest))
        renderers = {"text": render_text, "json": render_json, "markdown": render_markdown}
        output = renderers[args.format](report)
        write_or_print(output, args.output)
    except Exception as exc:
        print(f"seamcheck: ERROR: {exc}", file=sys.stderr)
        return 2
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
