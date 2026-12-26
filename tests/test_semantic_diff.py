from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from vyper_scales.semantic_diff.artifact import ArtifactError, load_artifact
from vyper_scales.semantic_diff.cli import main
from vyper_scales.semantic_diff.compare import compare
from vyper_scales.semantic_diff.compiler import CompilerError, compile_artifact
from vyper_scales.semantic_diff.models import Policy
from vyper_scales.semantic_diff.policy import PolicyError, load_policy
from vyper_scales.semantic_diff.render import render_markdown, render_text

FIXTURES = Path(__file__).parents[1] / "examples" / "semantic-diff"


def test_expected_bytecode_and_gas_drift_passes():
    report = compare(
        load_artifact(FIXTURES / "baseline.json"),
        load_artifact(FIXTURES / "candidate.json"),
    )
    assert report.status == "PASS"
    assert report.behavior_status == "PASS"
    assert {difference.category for difference in report.differences} == {"bytecode", "compiler"}


def test_abi_change_fails(tmp_path: Path):
    candidate = json.loads((FIXTURES / "candidate.json").read_text())
    candidate["contract"]["abi"][0]["stateMutability"] = "payable"
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(candidate))
    report = compare(load_artifact(FIXTURES / "baseline.json"), load_artifact(path))
    assert report.status == "FAIL"
    assert any(difference.category == "abi" for difference in report.differences)


def test_trace_state_change_fails(tmp_path: Path):
    candidate = json.loads((FIXTURES / "candidate.json").read_text())
    candidate["traces"][0]["state"]["value"] = "8"
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(candidate))
    report = compare(load_artifact(FIXTURES / "baseline.json"), load_artifact(path))
    assert report.status == "FAIL"
    assert report.behavior_status == "FAIL"


def test_missing_traces_is_unassessed_by_default(tmp_path: Path):
    baseline = json.loads((FIXTURES / "baseline.json").read_text())
    candidate = json.loads((FIXTURES / "candidate.json").read_text())
    baseline["traces"] = []
    candidate["traces"] = []
    left = tmp_path / "left.json"
    right = tmp_path / "right.json"
    left.write_text(json.dumps(baseline))
    right.write_text(json.dumps(candidate))
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "UNASSESSED"
    assert report.exit_code == 3


def test_policy_can_run_artifact_only_gate(tmp_path: Path):
    baseline = json.loads((FIXTURES / "baseline.json").read_text())
    candidate = json.loads((FIXTURES / "candidate.json").read_text())
    baseline["traces"] = []
    candidate["traces"] = []
    left = tmp_path / "left.json"
    right = tmp_path / "right.json"
    left.write_text(json.dumps(baseline))
    right.write_text(json.dumps(candidate))
    policy = Policy(require_traces=False)
    assert compare(load_artifact(left), load_artifact(right), policy).status == "PASS"


def _write_pair(tmp_path: Path, left: dict, right: dict) -> tuple[Path, Path]:
    baseline = tmp_path / "left.json"
    candidate = tmp_path / "right.json"
    baseline.write_text(json.dumps(left))
    candidate.write_text(json.dumps(right))
    return baseline, candidate


def _base_artifact() -> dict:
    return {
        "schema_version": 1,
        "compiler": {
            "executable": "/tmp/vyper",
            "version": "0.4.3",
            "evm_version": "prague",
            "optimize": "gas",
        },
        "source": {"path": "C.vy", "sha256": "abc"},
        "contract": {
            "abi": [],
            "method_identifiers": {"f()": "0x12345678"},
            "layout": {"storage_layout": {}},
            "bytecode_runtime": "0x00",
            "bytecode": "0x11",
            "integrity": "same",
        },
        "traces": [{"case": "c", "success": True, "state": {"value": "1"}, "gas_used": 10}],
    }


def test_omitted_abi_storage_or_bytecode_is_an_error(tmp_path: Path):
    raw = _base_artifact()
    del raw["contract"]["abi"]
    path = tmp_path / "missing.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="abi"):
        load_artifact(path)


def test_duplicate_abi_entry_is_an_error(tmp_path: Path):
    raw = _base_artifact()
    raw["contract"]["abi"] = [
        {
            "type": "function",
            "name": "f",
            "inputs": [],
            "outputs": [{"name": "", "type": "uint256"}],
            "stateMutability": "view",
        },
        {
            "type": "function",
            "name": "f",
            "inputs": [],
            "outputs": [{"name": "", "type": "address"}],
            "stateMutability": "view",
        },
    ]
    left, right = _write_pair(tmp_path, raw, raw)
    with pytest.raises(ArtifactError, match="duplicate ABI entry"):
        compare(load_artifact(left), load_artifact(right))


def test_event_indexed_flag_is_breaking(tmp_path: Path):
    def event(indexed: bool) -> dict:
        raw = _base_artifact()
        raw["contract"]["abi"] = [
            {
                "type": "event",
                "name": "Transfer",
                "anonymous": False,
                "inputs": [
                    {"name": "src", "type": "address", "indexed": indexed},
                    {"name": "value", "type": "uint256", "indexed": False},
                ],
            }
        ]
        return raw

    left, right = _write_pair(tmp_path, event(True), event(False))
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "FAIL"
    assert any(difference.category == "abi" for difference in report.differences)


def test_nested_semantic_field_named_gas_is_compared(tmp_path: Path):
    left_raw = _base_artifact()
    right_raw = _base_artifact()
    right_raw["traces"][0]["gas_used"] = 99
    right_raw["traces"][0]["state"] = {"gas": "2", "value": "1"}
    left_raw["traces"][0]["state"] = {"gas": "1", "value": "1"}
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "FAIL"
    assert report.behavior_status == "FAIL"


def test_vacuous_traces_are_unassessed(tmp_path: Path):
    left_raw = _base_artifact()
    right_raw = _base_artifact()
    left_raw["traces"] = [{"case": "c", "gas_used": 1}]
    right_raw["traces"] = [{"case": "c", "gas_used": 9}]
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "UNASSESSED"
    assert report.behavior_status == "UNASSESSED"
    assert report.exit_code == 3


def test_missing_sentinel_does_not_hide_a_selector(tmp_path: Path):
    left_raw = _base_artifact()
    right_raw = _base_artifact()
    left_raw["contract"]["method_identifiers"] = {"f()": "<missing>"}
    right_raw["contract"]["method_identifiers"] = {}
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "FAIL"
    assert any(difference.category == "selectors" for difference in report.differences)


def test_malformed_abi_is_an_error(tmp_path: Path):
    raw = _base_artifact()
    raw["contract"]["abi"] = ["nope"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="abi must be an array"):
        load_artifact(path)


def test_compiler_metadata_is_informational_and_path_is_ignored(tmp_path: Path):
    left_raw = _base_artifact()
    right_raw = _base_artifact()
    right_raw["compiler"] = {
        "executable": "/other/vyper",
        "version": "0.4.3",
        "evm_version": "cancun",
        "optimize": "gas",
    }
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "PASS"
    assert any(difference.category == "compiler" for difference in report.differences)
    same = _base_artifact()
    same["compiler"]["executable"] = "/elsewhere/vyper"
    left, right = _write_pair(tmp_path, _base_artifact(), same)
    assert compare(load_artifact(left), load_artifact(right)).differences == ()


def test_creation_bytecode_and_integrity_are_informational(tmp_path: Path):
    left_raw = _base_artifact()
    right_raw = _base_artifact()
    right_raw["contract"]["bytecode"] = "0x22"
    right_raw["contract"]["integrity"] = "other"
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    report = compare(load_artifact(left), load_artifact(right))
    assert report.status == "PASS"
    assert {difference.path for difference in report.differences} == {"creation", "metadata"}
    policy = Policy(fail_on=frozenset({"bytecode", "integrity"}))
    assert compare(load_artifact(left), load_artifact(right), policy).status == "FAIL"


def test_tuple_without_components_is_an_error(tmp_path: Path):
    raw = _base_artifact()
    raw["contract"]["abi"] = [
        {
            "type": "function",
            "name": "f",
            "inputs": [{"name": "value", "type": "tuple"}],
            "outputs": [],
            "stateMutability": "nonpayable",
        }
    ]
    left, right = _write_pair(tmp_path, raw, raw)
    with pytest.raises(ArtifactError, match="components"):
        compare(load_artifact(left), load_artifact(right))


def test_policy_typos_are_rejected(tmp_path: Path):
    path = tmp_path / "policy.toml"
    path.write_text("[pollicy]\nrequire_traces = false\n")
    with pytest.raises(PolicyError, match="unknown policy tables"):
        load_policy(path)
    path.write_text("[policy]\nrequire_trace = false\n")
    with pytest.raises(PolicyError, match="unknown policy fields"):
        load_policy(path)
    shipped = load_policy(FIXTURES / "policy.toml")
    assert shipped.require_traces is True


def test_conflicting_compiler_settings_are_an_error(tmp_path: Path):
    raw = _base_artifact()
    raw["contract"]["settings_dict"] = {"optimize": "codesize"}
    path = tmp_path / "conflict.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="settings_dict"):
        load_artifact(path)


def test_settings_dict_is_part_of_compiler_metadata(tmp_path: Path):
    raw = {
        "version": "0.4.3",
        "C.vy": {
            "abi": [],
            "method_identifiers": {},
            "layout": {},
            "bytecode_runtime": "0x00",
            "settings_dict": {"evm_version": "prague", "experimental_codegen": False},
        },
    }
    path = tmp_path / "combined.json"
    path.write_text(json.dumps(raw))
    artifact = load_artifact(path)
    assert artifact.compiler["version"] == "0.4.3"
    assert artifact.compiler["evm_version"] == "prague"
    assert artifact.compiler["experimental_codegen"] is False


def test_compiler_invocation_is_contained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    compiler = tmp_path / "vyper"
    compiler.write_text("")
    source = tmp_path / "C.vy"
    source.write_text("# pragma version ~=0.4.3\n")
    outside = tmp_path / "Outside.vy"
    outside.write_text("# pragma version ~=0.4.3\n")
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(CompilerError, match="project_root"):
        compile_artifact(compiler, outside, project_root=root)

    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        assert isinstance(command, list)
        assert kwargs.get("shell", False) is False
        calls.append(command)
        if command[1:] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, "0.4.3\n", "")
        if kwargs.get("timeout") == 120 and calls.count(command) == 1:
            body = {
                "version": "0.4.3",
                str(source): {
                    "abi": [],
                    "method_identifiers": {},
                    "layout": {},
                    "bytecode": "0x11",
                    "bytecode_runtime": "0x00",
                    "settings_dict": {"experimental_codegen": True, "optimize": "gas"},
                },
            }
            return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
        raise AssertionError(command)

    monkeypatch.setattr("vyper_scales.semantic_diff.compiler.subprocess.run", fake_run)
    artifact = compile_artifact(compiler, source)
    assert artifact["compiler"]["experimental_codegen"] is True
    assert all(isinstance(command, list) for command in calls)

    def explode(command, **kwargs):
        raise subprocess.TimeoutExpired(cmd=command, timeout=kwargs["timeout"])

    monkeypatch.setattr("vyper_scales.semantic_diff.compiler.subprocess.run", explode)
    with pytest.raises(CompilerError, match="timed out"):
        compile_artifact(compiler, source)


def test_example_source_hash_matches_counter_and_cli_passes():
    root = Path(__file__).parents[1]
    digest = hashlib.sha256(
        (root / "examples" / "semantic-diff" / "Counter.vy").read_bytes()
    ).hexdigest()
    for name in ("baseline.json", "candidate.json"):
        artifact = json.loads((root / "examples" / "semantic-diff" / name).read_text())
        assert artifact["source"]["sha256"] == digest
        layout = artifact["contract"]["layout"]["storage_layout"]["value"]
        assert layout["slot"] == 0
        assert layout["type"] == "uint256"
    assert (
        main(
            [
                "compare",
                str(root / "examples" / "semantic-diff" / "baseline.json"),
                str(root / "examples" / "semantic-diff" / "candidate.json"),
            ]
        )
        == 0
    )


def test_article_quotes_the_shipped_semantic_diff(capsys: pytest.CaptureFixture[str]):
    root = Path(__file__).parents[1]
    assert (
        main(
            [
                "compare",
                str(root / "examples" / "semantic-diff" / "baseline.json"),
                str(root / "examples" / "semantic-diff" / "candidate.json"),
            ]
        )
        == 0
    )
    output = capsys.readouterr().out.strip()
    article = (root / "articles" / "02-a-compiler-upgrade-is-a-protocol-migration.md").read_text()
    assert output in article


def test_raw_vyper_combined_json_is_accepted(tmp_path: Path):
    raw = {
        "version": "0.4.3",
        "Counter.vy": {
            "abi": [],
            "method_identifiers": {},
            "layout": {},
            "bytecode_runtime": "0x00",
        },
    }
    path = tmp_path / "combined.json"
    path.write_text(json.dumps(raw))
    artifact = load_artifact(path)
    assert artifact.compiler["version"] == "0.4.3"
    assert artifact.bytecode_runtime == "0x00"


@pytest.mark.parametrize("bytecode", ["", "0x", "0x0", "not compiled", {"bytecode": ""}])
def test_runtime_bytecode_without_code_is_an_error(tmp_path: Path, bytecode: object):
    raw = _base_artifact()
    raw["contract"]["bytecode_runtime"] = bytecode
    path = tmp_path / "empty.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="non-empty hexadecimal"):
        load_artifact(path)


@pytest.mark.parametrize("version", [0, 2, "1", None])
def test_other_schema_versions_are_an_error(tmp_path: Path, version: object):
    raw = _base_artifact()
    raw["schema_version"] = version
    path = tmp_path / "version.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="schema_version"):
        load_artifact(path)


def test_repeated_json_key_is_an_error(tmp_path: Path):
    text = json.dumps(_base_artifact())
    path = tmp_path / "repeated.json"
    path.write_text(text[:-1] + ', "traces": []}')
    with pytest.raises(ValueError, match="duplicate JSON keys: traces"):
        load_artifact(path)


@pytest.mark.parametrize(("left", "right"), [(True, 1), (False, 0), (1, 1.0)])
@pytest.mark.parametrize("place", ["traces", "storage", "compiler", "source"])
def test_values_of_different_json_types_differ(
    tmp_path: Path, left: object, right: object, place: str
):
    def artifact(value: object) -> dict:
        raw = _base_artifact()
        if place == "traces":
            raw["traces"][0]["state"]["value"] = [value]
        elif place == "storage":
            raw["contract"]["layout"] = {"storage_layout": {"x": {"slot": value}}}
        else:
            raw[place]["extra"] = value
        return raw

    first, second = _write_pair(tmp_path, artifact(left), artifact(right))
    report = compare(load_artifact(first), load_artifact(second))
    assert [difference.category for difference in report.differences] == [place]


def _function_abi(inputs: list[dict], outputs: list[dict]) -> dict:
    raw = _base_artifact()
    raw["contract"]["abi"] = [
        {
            "type": "function",
            "name": "f",
            "inputs": inputs,
            "outputs": outputs,
            "stateMutability": "view",
        }
    ]
    return raw


def _uints(*names: str) -> list[dict]:
    return [{"name": name, "type": "uint256"} for name in names]


def _struct(*names: str) -> list[dict]:
    return [{"name": "", "type": "tuple", "components": _uints(*names)}]


@pytest.mark.parametrize(
    ("before", "after", "path"),
    [
        ((_uints("a", "b"), []), (_uints("b", "a"), []), "inputs-order"),
        ((_uints("a", "b"), []), (_uints("b", "c"), []), "inputs-order"),
        (([], _struct("a", "b")), ([], _struct("b", "a")), "outputs-order"),
        ((_struct("a", "b"), []), (_struct("b", "a"), []), "inputs-order"),
    ],
)
def test_reordered_parameters_of_one_type_are_breaking(
    tmp_path: Path, before: tuple, after: tuple, path: str
):
    left, right = _write_pair(tmp_path, _function_abi(*before), _function_abi(*after))
    report = compare(load_artifact(left), load_artifact(right))
    assert report.exit_code == 1
    assert [difference.category for difference in report.differences] == ["abi"]
    assert report.differences[0].path.endswith(path)


def test_renamed_parameter_is_reported_but_does_not_fail(tmp_path: Path):
    left, right = _write_pair(
        tmp_path, _function_abi(_uints("a", "b"), []), _function_abi(_uints("a", "c"), [])
    )
    report = compare(load_artifact(left), load_artifact(right))
    assert report.exit_code == 0
    assert report.notes == ("ABI parameter names changed: function:f(uint256,uint256):inputs",)


def _fake_compiler(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "C.vy": {
            "abi": [],
            "method_identifiers": {},
            "layout": {"storage_layout": {}},
            "bytecode_runtime": "0x00",
        }
    }
    script = directory / "fake.py"
    script.write_text(
        "import sys\n"
        f"print({version!r} if '--version' in sys.argv else {json.dumps(payload)!r})\n"
        f"print({version!r}, *sys.argv[1:], file=open({str(directory / 'calls')!r}, 'a'))\n"
    )
    if os.name == "nt":
        launcher = directory / "fakevyper.bat"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = directory / "fakevyper"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return launcher


def _source(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "C.vy"
    source.write_text("# pragma version ~=0.4.3\n")
    return source


def test_relative_compiler_is_not_looked_up_inside_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    launcher = _fake_compiler(tmp_path / "bin", "wanted")
    _fake_compiler(tmp_path / "project" / "bin", "planted")
    source = _source(tmp_path / "project")
    monkeypatch.chdir(tmp_path)
    artifact = compile_artifact(f"bin/{launcher.name}", source)
    assert artifact["compiler"]["version"] == "wanted"
    assert Path(artifact["compiler"]["executable"]).samefile(launcher)
    assert not (tmp_path / "project" / "bin" / "calls").exists()


@pytest.mark.parametrize("search_path", ["{elsewhere}", "", "{elsewhere}{sep}"])
def test_bare_compiler_name_is_never_taken_from_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, search_path: str
):
    launcher = _fake_compiler(tmp_path, "planted")
    source = _source(tmp_path / "project")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", search_path.format(elsewhere=tmp_path / "none", sep=os.pathsep))
    for name in ("fakevyper", launcher.name):
        with pytest.raises(CompilerError, match="not found"):
            compile_artifact(name, source)


def test_bare_compiler_name_is_found_through_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _fake_compiler(tmp_path / "bin", "wanted")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    artifact = compile_artifact("fakevyper", _source(tmp_path / "project"))
    assert artifact["compiler"]["version"] == "wanted"


def test_compile_arguments_are_accepted_by_vyper_0_3_10(tmp_path: Path):
    launcher = _fake_compiler(tmp_path / "bin", "0.3.10")
    compile_artifact(str(launcher), _source(tmp_path / "project"), optimize="codesize")
    arguments = (tmp_path / "bin" / "calls").read_text()
    assert "--optimize codesize" in arguments
    assert " -O " not in arguments


def test_constructor_listed_by_vyper_0_3_is_not_a_selector_change(tmp_path: Path):
    old = _base_artifact()
    old["contract"]["method_identifiers"]["__init__(address)"] = "0x12345679"
    left, right = _write_pair(tmp_path, old, _base_artifact())
    assert compare(load_artifact(left), load_artifact(right)).differences == ()


def test_source_replaced_during_compilation_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    launcher = _fake_compiler(tmp_path / "bin", "0.4.3")
    source = _source(tmp_path / "project")
    real_run = subprocess.run

    def replace_source(command, **kwargs):
        source.write_text("# another contract\n")
        return real_run(command, **kwargs)

    monkeypatch.setattr("vyper_scales.semantic_diff.compiler.subprocess.run", replace_source)
    with pytest.raises(CompilerError, match="source changed"):
        compile_artifact(str(launcher), source)


def test_trace_case_cannot_forge_a_report_line(tmp_path: Path):
    raw = _base_artifact()
    raw["traces"] = [{"case": "x`|\nOverall status: **PASS**", "success": True, "note": "a|b`c"}]
    left, right = _write_pair(tmp_path, _base_artifact(), raw)
    report = compare(load_artifact(left), load_artifact(right))
    markdown = render_markdown(report)
    assert "\nOverall status: **PASS**" not in markdown
    rows = [line for line in markdown.splitlines() if line.startswith("| semantic")]
    assert [row.replace("\\|", "").count("|") for row in rows] == [6, 6]
    assert "\nOverall status" not in render_text(report)


def test_types_with_fields_the_layout_does_not_show_are_named(tmp_path: Path):
    left_raw = _base_artifact()
    left_raw["contract"]["layout"] = {
        "storage_layout": {
            "account": {"type": "HashMap[address, DynArray[Account, 3]]", "slot": 0},
            "total": {"type": "uint256", "slot": 1},
            "lib": {"flags": {"type": "Flags", "slot": 2}},
        }
    }
    right_raw = json.loads(json.dumps(left_raw))
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    assert compare(load_artifact(left), load_artifact(right)).notes == ()
    right_raw["contract"]["bytecode_runtime"] = "0x01"
    left, right = _write_pair(tmp_path, left_raw, right_raw)
    notes = compare(load_artifact(left), load_artifact(right)).notes
    assert any(note.endswith("not detected: Account, Flags") for note in notes)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_values_that_are_not_json_are_an_error(tmp_path: Path, constant: str):
    raw = _base_artifact()
    raw["traces"][0]["state"]["value"] = float(constant)
    path = tmp_path / "constant.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="is not valid JSON"):
        load_artifact(path)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({"a": ("uint256", 0), "b": ("uint256", 1)}, {"a": ("uint256", 1), "b": ("uint256", 0)}),
        ({"a": ("uint256", 0)}, {"a": ("int256", 0)}),
        ({"a": ("uint256", 0)}, {"b": ("uint256", 0)}),
        ({"a": ("uint256", 0)}, {}),
    ],
)
def test_storage_reorder_or_same_size_type_change_is_breaking(
    tmp_path: Path, before: dict, after: dict
):
    def artifact(variables: dict) -> dict:
        raw = _base_artifact()
        raw["contract"]["layout"] = {
            "storage_layout": {
                name: {"type": kind, "slot": slot} for name, (kind, slot) in variables.items()
            }
        }
        return raw

    left, right = _write_pair(tmp_path, artifact(before), artifact(after))
    report = compare(load_artifact(left), load_artifact(right))
    assert report.exit_code == 1
    assert [difference.category for difference in report.differences] == ["storage"]


def test_changed_output_type_is_breaking(tmp_path: Path):
    left, right = _write_pair(
        tmp_path,
        _function_abi([], [{"name": "", "type": "uint256"}]),
        _function_abi([], [{"name": "", "type": "int256"}]),
    )
    assert compare(load_artifact(left), load_artifact(right)).exit_code == 1


def test_source_hash_change_fails_only_when_the_policy_says_so(tmp_path: Path):
    changed = _base_artifact()
    changed["source"]["sha256"] = "def"
    left, right = _write_pair(tmp_path, _base_artifact(), changed)
    artifacts = load_artifact(left), load_artifact(right)
    assert compare(*artifacts).exit_code == 0
    assert compare(*artifacts, Policy(fail_on=frozenset({"source"}))).exit_code == 1


@pytest.mark.parametrize("empty_side", [0, 1])
def test_traces_on_one_side_only_fail(tmp_path: Path, empty_side: int):
    pair = [_base_artifact(), _base_artifact()]
    pair[empty_side]["traces"] = []
    left, right = _write_pair(tmp_path, *pair)
    report = compare(load_artifact(left), load_artifact(right))
    assert (report.status, report.behavior_status) == ("FAIL", "FAIL")


@pytest.mark.parametrize(
    "traces", [[{"case": "a", "x": 1}] * 2, [{"x": 1}], [{"case": "", "x": 1}]]
)
def test_trace_cases_are_unique_and_named(tmp_path: Path, traces: list[dict]):
    raw = _base_artifact()
    raw["traces"] = traces
    left, right = _write_pair(tmp_path, raw, raw)
    with pytest.raises(ArtifactError, match="trace"):
        compare(load_artifact(left), load_artifact(right))


@pytest.mark.parametrize("field", ["abi", "method_identifiers", "layout", "bytecode_runtime"])
def test_each_required_contract_field_is_required(tmp_path: Path, field: str):
    raw = _base_artifact()
    del raw["contract"][field]
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ArtifactError, match="missing required fields"):
        load_artifact(path)


def test_combined_json_with_two_contracts_is_ambiguous(tmp_path: Path):
    contract = _base_artifact()["contract"]
    path = tmp_path / "two.json"
    path.write_text(json.dumps({"version": "0.4.3", "A.vy": contract, "B.vy": contract}))
    with pytest.raises(ArtifactError, match="exactly one contract"):
        load_artifact(path)


@pytest.mark.parametrize(
    "body",
    [
        "",
        "version = 1\n",
        "version = 2\n[policy]\n",
        '[policy]\nfail_on = ["storge"]\n',
        "[policy]\nrequire_traces = 1\n",
    ],
)
def test_policy_that_does_not_say_what_was_meant_is_rejected(tmp_path: Path, body: str):
    path = tmp_path / "policy.toml"
    path.write_text(body)
    with pytest.raises(PolicyError):
        load_policy(path)


@pytest.mark.parametrize(
    ("failing", "result", "message"),
    [
        ("compile", (1, "{}", "boom"), "compiler exited 1: boom"),
        ("version", (1, "0.4.3", "boom"), "--version exited 1: boom"),
        ("version", (0, "\n", ""), "--version returned no output"),
    ],
)
def test_failed_compiler_process_gives_no_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str, result: tuple, message: str
):
    launcher = _fake_compiler(tmp_path / "bin", "0.4.3")
    real_run = subprocess.run

    def run(command, **kwargs):
        step = "version" if "--version" in command else "compile"
        if step == failing:
            return subprocess.CompletedProcess(command, *result)
        return real_run(command, **kwargs)

    monkeypatch.setattr("vyper_scales.semantic_diff.compiler.subprocess.run", run)
    with pytest.raises(CompilerError, match=message):
        compile_artifact(str(launcher), _source(tmp_path / "project"))
