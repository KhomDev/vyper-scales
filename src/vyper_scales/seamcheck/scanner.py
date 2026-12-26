from __future__ import annotations

import io
import re
import tokenize
from collections.abc import Iterable
from pathlib import Path

from .manifest import ManifestError
from .models import CallSite, Manifest, UnassessedCall

CALL_BUILTINS = (
    "raw_call",
    "send",
    "raw_create",
    "create_from_blueprint",
    "create_minimal_proxy_to",
    "create_copy_of",
)
KEYWORD = re.compile(rf"\b(?P<kind>extcall|staticcall|{'|'.join(CALL_BUILTINS)})\b")
STRING_CHARACTER = "\0"
ATTRIBUTE_CALL = re.compile(r"\.\s*(?P<method>[^\W\d]\w*)\s*\(")
DOTTED_NAME = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")
IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+[.\w]+[ \t]+)?import[ \t]+(?:\((?P<group>[^)]*)\)|(?P<names>[^\n]+))",
    re.MULTILINE,
)
DYNAMIC_ARRAY_METHODS = frozenset({"append", "pop"})
KEYWORDLESS_CALL = "keywordless_call"
OPENING = {")": "(", "]": "[", "}": "{"}


def _mask_non_code(text: str, relative: str) -> str:
    chars = list(text)
    line_starts = [0]
    line_starts.extend(index + 1 for index, char in enumerate(text) if char == "\n")
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                fill = " "
            elif token.type == tokenize.STRING:
                fill = STRING_CHARACTER
            else:
                continue
            start = line_starts[token.start[0] - 1] + token.start[1]
            end = line_starts[token.end[0] - 1] + token.end[1]
            chars[start:end] = fill * (end - start)
    except (tokenize.TokenError, SyntaxError) as exc:
        raise ManifestError(f"source cannot be tokenized: {relative}: {exc}") from exc
    return "".join(chars)


def _skip_ws(code: str, index: int) -> int:
    while index < len(code) and code[index].isspace():
        index += 1
    return index


def _skip_inline_ws(code: str, index: int) -> int:
    while index < len(code) and code[index] in " \t":
        index += 1
    return index


def _identifier(code: str, index: int) -> tuple[str, int] | None:
    if index >= len(code) or not (code[index].isalpha() or code[index] == "_"):
        return None
    end = index + 1
    while end < len(code) and (code[end].isalnum() or code[end] == "_"):
        end += 1
    return code[index:end], end


def _normalize(text: str, code: str, start: int, end: int) -> str:
    return "".join(text[index] for index in range(start, end) if not code[index].isspace())


def _parse_attribute_call(text: str, code: str, index: int) -> tuple[str, str, int] | None:
    index = _skip_ws(code, index)
    start = index
    depth = 0
    while index < len(code):
        char = code[index]
        if char in "([{":
            depth += 1
            index += 1
            continue
        if char in ")]}":
            if depth == 0:
                return None
            depth -= 1
            index += 1
            continue
        if char == "\n" and depth == 0:
            return None
        if char == "." and depth == 0:
            name_index = _skip_inline_ws(code, index + 1)
            ident = _identifier(code, name_index)
            if ident is not None:
                name, after_name = ident
                paren = _skip_inline_ws(code, after_name)
                if paren < len(code) and code[paren] == "(":
                    target = _normalize(text, code, start, index)
                    if target:
                        return target, name, index
                    return None
        index += 1
    return None


def _is_builtin_call(code: str, start: int, end: int, kind: str) -> bool:
    before = code[:start].rstrip(" \t")
    if before.endswith(".") or re.search(r"\bdef$", before):
        return False
    after = _skip_ws(code, end)
    return kind == "raw_call" or code[after : after + 1] == "("


def _parse_raw_target(text: str, code: str, index: int) -> str | None:
    index = _skip_ws(code, index)
    if index >= len(code) or code[index] != "(":
        return None
    index += 1
    start = _skip_ws(code, index)
    depth = 0
    cursor = start
    while cursor < len(code):
        char = code[cursor]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif char == "," and depth == 0:
            break
        cursor += 1
    else:
        return None
    target = _normalize(text, code, start, cursor)
    return target or None


def _imported_names(code: str) -> frozenset[str]:
    names: set[str] = set()
    for match in IMPORT.finditer(code):
        for item in (match.group("group") or match.group("names")).split(","):
            words = item.split()
            if words:
                names.add(words[-1].split(".")[0])
    return frozenset(names)


def _receiver_start(code: str, dot: int) -> int:
    index = len(code[:dot].rstrip())
    while index > 0:
        char = code[index - 1]
        if char in OPENING:
            depth = 0
            while index > 0:
                index -= 1
                if code[index] in OPENING:
                    depth += 1
                elif code[index] in OPENING.values():
                    depth -= 1
                    if depth == 0:
                        break
        elif char.isalnum() or char in "_.":
            index -= 1
        else:
            break
    return index


def _is_internal_receiver(receiver: str, method: str, imported: frozenset[str]) -> bool:
    if receiver == "self":
        return True
    if method in DYNAMIC_ARRAY_METHODS and not receiver.endswith(")"):
        return True
    return bool(DOTTED_NAME.fullmatch(receiver)) and receiver.split(".")[0] in imported


def _line_number(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _calls_in_source(relative: str, text: str) -> tuple[list[CallSite], list[UnassessedCall]]:
    masked = _mask_non_code(text, relative)
    lines = text.split("\n")
    sites: list[CallSite] = []
    unassessed: list[UnassessedCall] = []
    classified_dots: set[int] = set()
    for match in KEYWORD.finditer(masked):
        kind = match.group("kind")
        line_number = _line_number(text, match.start())
        source = lines[line_number - 1].strip()
        if kind in CALL_BUILTINS:
            if not _is_builtin_call(masked, match.start(), match.end(), kind):
                continue
            target = _parse_raw_target(text, masked, match.end())
            if target is None:
                unassessed.append(UnassessedCall(relative, line_number, kind, source))
                continue
            sites.append(CallSite(relative, line_number, kind, target, kind, source))
            continue
        parsed = _parse_attribute_call(text, masked, match.end())
        if parsed is None:
            unassessed.append(UnassessedCall(relative, line_number, kind, source))
            continue
        target, method, dot = parsed
        classified_dots.add(dot)
        sites.append(CallSite(relative, line_number, kind, target, method, source))
    imported = _imported_names(masked)
    for match in ATTRIBUTE_CALL.finditer(masked):
        dot = match.start()
        receiver = masked[_receiver_start(masked, dot) : dot].rstrip()
        if dot in classified_dots:
            continue
        if not _is_internal_receiver(receiver, match.group("method"), imported):
            line_number = _line_number(text, dot)
            source = lines[line_number - 1].strip()
            unassessed.append(UnassessedCall(relative, line_number, KEYWORDLESS_CALL, source))
    unassessed.sort(key=lambda call: call.line)
    return sites, unassessed


def _vyper_files(directory: Path, ancestors: tuple[Path, ...] = ()) -> Iterable[Path]:
    resolved = directory.resolve()
    if resolved in ancestors:
        return
    for entry in sorted(directory.iterdir()):
        if entry.is_dir():
            yield from _vyper_files(entry, (*ancestors, resolved))
        elif entry.suffix == ".vy":
            yield entry


def _source_files(manifest: Manifest) -> Iterable[Path]:
    root = manifest.root.resolve()
    seen: set[Path] = set()
    for source in manifest.sources:
        candidate = manifest.root / source
        if candidate.is_dir():
            paths: Iterable[Path] = _vyper_files(candidate)
        elif candidate.exists():
            paths = (candidate,)
        else:
            paths = manifest.root.glob(source)
        matched = False
        for path in paths:
            if path.suffix != ".vy" or path.is_dir():
                continue
            matched = True
            if path in seen:
                continue
            try:
                displayed = path.relative_to(root).as_posix()
            except ValueError as exc:
                raise ManifestError(f"source escapes the manifest root: {path}") from exc
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                raise ManifestError(f"source escapes the manifest root: {displayed}")
            if not resolved.is_file():
                raise ManifestError(f"source is not a readable file: {displayed}")
            seen.add(path)
            yield path
        if not matched:
            raise ManifestError(f"project.sources entry matches no .vy file: {source}")


def scan(manifest: Manifest) -> tuple[tuple[CallSite, ...], tuple[UnassessedCall, ...]]:
    sites: list[CallSite] = []
    unassessed: list[UnassessedCall] = []
    root = manifest.root.resolve()
    for path in sorted(_source_files(manifest), key=lambda item: item.as_posix()):
        relative = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ManifestError(f"source is not valid UTF-8: {relative}") from exc
        found, unknown = _calls_in_source(relative, text)
        sites.extend(found)
        unassessed.extend(unknown)
    return tuple(sites), tuple(unassessed)
