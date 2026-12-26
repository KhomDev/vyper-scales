from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from vyper_scales.seamcheck.cli import main as seamcheck
from vyper_scales.semantic_diff.cli import main as semantic_diff
from vyper_scales.sig_matrix.cli import main as sig_matrix

EXAMPLES = Path(__file__).parents[1] / "examples"
SEAMS = str(EXAMPLES / "seamcheck" / "seams.toml")
BASELINE = str(EXAMPLES / "semantic-diff" / "baseline.json")
SIG_POLICY = str(EXAMPLES / "sig-matrix" / "policy.toml")

COMMANDS = [
    pytest.param(seamcheck, ["--manifest", "{bad}"], id="seamcheck"),
    pytest.param(semantic_diff, ["compare", BASELINE, "{bad}"], id="semantic-compare"),
    pytest.param(
        semantic_diff, ["compile", "{bad}", "--compiler", "/no/such/vyper"], id="semantic-compile"
    ),
    pytest.param(sig_matrix, ["generate", "--policy", "{bad}"], id="sig-generate"),
    pytest.param(sig_matrix, ["check", "{bad}", "--policy", SIG_POLICY], id="sig-check"),
]


@pytest.mark.parametrize(("command", "arguments"), COMMANDS)
def test_failed_run_leaves_no_earlier_report(
    tmp_path: Path, command: Callable[[list[str]], int], arguments: list[str]
):
    bad = tmp_path / "bad"
    bad.write_text("not valid [")
    output = tmp_path / "report"
    output.write_text("PASS")
    filled = [argument.format(bad=bad) for argument in arguments]
    assert command([*filled, "--output", str(output)]) == 2
    assert not output.exists()


@pytest.mark.parametrize(("command", "arguments"), COMMANDS)
def test_output_never_overwrites_an_input(
    tmp_path: Path, command: Callable[[list[str]], int], arguments: list[str]
):
    bad = tmp_path / "bad"
    bad.write_text("not valid [")
    filled = [argument.format(bad=bad) for argument in arguments]
    assert command([*filled, "--output", str(bad)]) == 2
    assert bad.read_text() == "not valid ["


def test_successful_reports_are_utf_8_with_stable_line_endings(tmp_path: Path):
    output = tmp_path / "report.md"
    arguments = ["compare", BASELINE, BASELINE, "--format", "markdown", "--output", str(output)]
    assert semantic_diff(arguments) == 0
    written = output.read_bytes()
    assert "\u2014" in written.decode("utf-8")
    assert b"\r" not in written


@pytest.mark.parametrize(
    ("command", "arguments", "content"),
    [
        (semantic_diff, ["compare", "{bad}", BASELINE], "[" * 200_000),
        (sig_matrix, ["check", "{bad}", "--policy", SIG_POLICY], "[" * 200_000),
        (sig_matrix, ["check", "{bad}", "--policy", SIG_POLICY], '[{"id": "a", "observed": []}]'),
    ],
    ids=["deep-artifact", "deep-results", "non-text-outcome"],
)
def test_hostile_json_exits_two_without_a_traceback(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: Callable[[list[str]], int],
    arguments: list[str],
    content: str,
):
    bad = tmp_path / "bad.json"
    bad.write_text(content)
    assert command([argument.format(bad=bad) for argument in arguments]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_unexpected_exception_is_an_error_not_a_coverage_gap(monkeypatch: pytest.MonkeyPatch):
    def fail(manifest: object) -> None:
        raise RecursionError("too deep")

    monkeypatch.setattr("vyper_scales.seamcheck.cli.analyze", fail)
    assert seamcheck(["--manifest", SEAMS]) == 2
