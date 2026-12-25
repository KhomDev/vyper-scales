from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


def discard_previous_output(output: str | None, inputs: Iterable[str | None]) -> None:
    if not output:
        return
    destination = Path(output)
    if not destination.is_file():
        return
    resolved = destination.resolve()
    if any(value and Path(value).resolve() == resolved for value in inputs):
        raise ValueError(f"--output would overwrite an input: {output}")
    destination.unlink()


def write_or_print(rendered: str, output: str | None) -> None:
    if output:
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered, encoding="utf-8", newline="\n")
    else:
        print(rendered, end="")


def single_line(value: str) -> str:
    return "".join(char if char.isprintable() else f"\\u{ord(char):04x}" for char in value)


def markdown_cell(value: str) -> str:
    return single_line(value).replace("`", "'").replace("|", "\\|")
