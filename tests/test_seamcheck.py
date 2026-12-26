from __future__ import annotations

from pathlib import Path

import pytest

from vyper_scales.seamcheck.analyzer import analyze
from vyper_scales.seamcheck.cli import main
from vyper_scales.seamcheck.manifest import ManifestError, load_manifest
from vyper_scales.seamcheck.render import render_json, render_markdown, render_text
from vyper_scales.seamcheck.scanner import _calls_in_source


def _project(tmp_path: Path, *, required: str = 'required = ["lossy-output"]') -> Path:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "contracts" / "Router.vy").write_text(
        "def run(pool: address):\n    extcall IPool(\n        pool\n    ).exchange(0, 1, 1, 0)\n"
    )
    (tmp_path / "contracts" / "Pool.vy").write_text("# neighbor\n")
    (tmp_path / "tests" / "test_seam.py").write_text("def test_loss(): pass\n")
    manifest = tmp_path / "seams.toml"
    manifest.write_text(
        f"""version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "router.pool"
caller = "contracts/Router.vy"
target = "IPool(pool).exchange"
{required}
[[seams.evidence]]
test = "tests/test_seam.py::test_loss"
neighbor = "contracts/Pool.vy"
covers = ["lossy-output"]
"""
    )
    return manifest


def test_pass_when_required_evidence_and_call_exist(tmp_path: Path):
    report = analyze(load_manifest(_project(tmp_path)))
    assert report.status == "PASS"
    assert report.exit_code == 0
    assert '"status": "PASS"' in render_json(report)


def test_gap_when_required_dimension_is_missing(tmp_path: Path):
    report = analyze(
        load_manifest(_project(tmp_path, required='required = ["lossy-output", "revert-path"]'))
    )
    assert report.status == "GAP"
    assert report.seams[0].missing == ("revert-path",)
    assert report.exit_code == 1


def test_unregistered_external_call_fails_strict_policy(tmp_path: Path):
    manifest = _project(tmp_path)
    with (tmp_path / "contracts" / "Router.vy").open("a") as handle:
        handle.write("def read(feed: address):\n    staticcall IFeed(feed).price()\n")
    report = analyze(load_manifest(manifest))
    assert report.status == "GAP"
    assert len(report.unregistered) == 1


def test_missing_declared_call_is_error(tmp_path: Path):
    manifest = _project(tmp_path)
    text = manifest.read_text().replace("IPool(pool).exchange", "IPool(pool).remove_liquidity")
    manifest.write_text(text)
    report = analyze(load_manifest(manifest))
    assert report.status == "ERROR"
    assert report.exit_code == 2


def test_manifest_rejects_path_escape(tmp_path: Path):
    manifest = _project(tmp_path)
    manifest.write_text(manifest.read_text().replace("contracts/Router.vy", "../Router.vy"))
    with pytest.raises(ManifestError, match="escapes"):
        load_manifest(manifest)


def _manifest(tmp_path: Path, source: str, body: str) -> Path:
    (tmp_path / "contracts").mkdir(exist_ok=True)
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "contracts" / "Router.vy").write_text(source)
    (tmp_path / "tests" / "test_seam.py").write_text(
        "class TestSeam:\n    def test_loss(self):\n        pass\n"
    )
    manifest = tmp_path / "seams.toml"
    manifest.write_text(body)
    return manifest


def test_subscript_targets_and_literal_brackets_match(tmp_path: Path):
    manifest = _manifest(
        tmp_path,
        "def run():\n"
        "    extcall IERC20(tokens[i]).transfer(to, amount)\n"
        '    raw_call(empty(address), b"")\n'
        '    raw_call(targets[i], method_id("foo()"))\n',
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "transfer"
caller = "contracts/Router.vy"
target = "IERC20(tokens[i]).transfer"
required = []
[[seams]]
id = "empty"
caller = "contracts/Router.vy"
target = "empty(address).raw_call"
call_kind = "raw_call"
required = []
[[seams]]
id = "indexed"
caller = "contracts/Router.vy"
target = "targets[i].raw_call"
call_kind = "raw_call"
required = []
""",
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "PASS"
    assert report.unassessed == ()
    assert {site.target for site in report.seams[0].sites} == {"IERC20(tokens[i])"}


def test_method_name_does_not_cover_a_different_target(tmp_path: Path):
    manifest = _manifest(
        tmp_path,
        "def run():\n"
        "    extcall IERC20(self.a).transfer(self.b, 1)\n"
        "    extcall IERC20(self.b).transfer(self.a, 1)\n",
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "one"
caller = "contracts/Router.vy"
target = "IERC20(self.a).transfer"
required = []
""",
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "GAP"
    assert len(report.unregistered) == 1
    assert report.unregistered[0].target == "IERC20(self.b)"


def test_strings_comments_and_docstrings_are_not_calls(tmp_path: Path):
    manifest = _manifest(
        tmp_path,
        '"""\nextcall IERC20(self.hidden).transfer(to, 1)\n"""\n'
        "def run():\n"
        '    note: String[80] = "extcall IERC20(self.token).transfer("\n'
        "    # extcall IERC20(self.comment).approve(self.spender, 1)\n"
        "    extcall IERC20(self.token).approve(self.spender, 1)\n",
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "approve"
caller = "contracts/Router.vy"
target = "IERC20(self.token).approve"
required = []
""",
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "PASS"
    assert report.unregistered == ()


def test_unclassified_call_is_unassessed_and_not_ignorable(tmp_path: Path):
    manifest = _manifest(
        tmp_path,
        "def run():\n    extcall IERC20(self.token).approve(self.spender, 1)\n    extcall\n",
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
ignore_calls = ["*"]
[[seams]]
id = "approve"
caller = "contracts/Router.vy"
target = "IERC20(self.token).approve"
required = []
""",
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "UNASSESSED"
    assert report.exit_code == 3
    assert report.unassessed[0].kind == "extcall"
    assert "UNASSESSED" in render_json(report)


def test_missing_test_function_is_an_error(tmp_path: Path):
    manifest = _project(tmp_path)
    manifest.write_text(
        manifest.read_text().replace("test_seam.py::test_loss", "test_seam.py::test_missing")
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "ERROR"
    assert report.exit_code == 2
    assert any("test_missing" in error for error in report.seams[0].errors)


def test_class_and_parametrized_selectors_resolve(tmp_path: Path):
    manifest = _manifest(
        tmp_path,
        "def run():\n    extcall IPool(pool).exchange(0, 1, 1, 0)\n",
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "pool"
caller = "contracts/Router.vy"
target = "IPool(pool).exchange"
required = ["lossy-output"]
[[seams.evidence]]
test = "tests/test_seam.py::TestSeam::test_loss[1]"
covers = ["lossy-output"]
""",
    )
    report = analyze(load_manifest(manifest))
    assert report.status == "PASS"


def test_symlink_outside_manifest_root_is_rejected(tmp_path: Path):
    project = tmp_path / "proj"
    (project / "contracts").mkdir(parents=True)
    outside = tmp_path / "Outside.vy"
    outside.write_text("def x():\n    extcall IPool(self.pool).exchange()\n")
    (project / "contracts" / "Local.vy").write_text("def y():\n    pass\n")
    (project / "contracts" / "Linked.vy").symlink_to(outside)
    manifest = project / "seams.toml"
    manifest.write_text(
        """
version = 1
[project]
sources = ["contracts"]
[[seams]]
id = "local"
caller = "contracts/Local.vy"
target = "missing.call"
required = []
"""
    )
    with pytest.raises(ManifestError, match="escapes"):
        analyze(load_manifest(manifest))


def test_invalid_toml_and_output_errors_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    manifest = tmp_path / "seams.toml"
    manifest.write_bytes(b"version = [\n")
    assert main(["--manifest", str(manifest)]) == 2
    assert "Traceback" not in capsys.readouterr().err
    manifest.write_bytes(b"\xff")
    with pytest.raises(ManifestError, match="UTF-8"):
        load_manifest(manifest)

    good = _project(tmp_path)
    output = tmp_path / "report-dir"
    output.mkdir()
    assert main(["--manifest", str(good), "--output", str(output)]) == 2


def test_shipped_example_and_reference_router_are_classified(tmp_path: Path):
    root = Path(__file__).parents[1]
    report = analyze(load_manifest(root / "examples" / "seamcheck" / "seams.toml"))
    assert report.status == "PASS"
    assert report.exit_code == 0
    assert main(["--manifest", str(root / "examples" / "seamcheck" / "seams.toml")]) == 0

    router = (root / "examples" / "sig-matrix" / "contracts" / "SignatureRouter.vy").read_text()
    manifest = _manifest(
        tmp_path,
        router,
        """
version = 1
[project]
sources = ["contracts"]
strict_unregistered = true
[[seams]]
id = "erc1271"
caller = "contracts/Router.vy"
target = "signer.raw_call"
call_kind = "raw_call"
required = []
""",
    )
    scanned = analyze(load_manifest(manifest))
    assert scanned.status == "PASS"
    assert scanned.seams[0].sites[0].target == "signer"
    assert scanned.unassessed == ()


def test_article_quotes_the_shipped_seamcheck_report(capsys: pytest.CaptureFixture[str]):
    root = Path(__file__).parents[1]
    assert main(["--manifest", str(root / "examples" / "seamcheck" / "seams.toml")]) == 0
    output = capsys.readouterr().out.strip()
    article = (root / "articles" / "01-the-seam-is-the-security-boundary.md").read_text()
    assert output in article


def _scan(source: str) -> tuple[list[str], list[str]]:
    sites, unassessed = _calls_in_source("Router.vy", source)
    return [f"{site.target}.{site.method}" for site in sites], [call.kind for call in unassessed]


@pytest.mark.parametrize(
    "text_before_the_call",
    ["'#'", "'\"'", "'''a \" b'''", '"\'"', "'''\n# \"\"\"\n'''"],
)
def test_call_after_any_string_literal_is_found(text_before_the_call: str):
    source = f"def run():\n    return g({text_before_the_call}) + extcall IPool(pool).exchange()\n"
    assert _scan(source) == (["IPool(pool).exchange"], [])


def test_escaped_quotes_in_a_docstring_do_not_hide_the_next_call():
    source = 'def run():\n    """a \\""" b"""\n    extcall IPool(pool).exchange()\n    x = "c"\n'
    assert _scan(source) == (["IPool(pool).exchange"], [])


def test_targets_with_different_string_keys_are_different_seams():
    source = (
        "def run():\n"
        '    extcall self.pools["a b"].exchange()  # note\n'
        '    extcall self.pools["ab"].exchange()\n'
        '    raw_call(self.pools["ab"].address, b"")\n'
    )
    assert _scan(source)[0] == [
        'self.pools["a b"].exchange',
        'self.pools["ab"].exchange',
        'self.pools["ab"].address.raw_call',
    ]


def test_source_that_cannot_be_tokenized_is_an_error():
    with pytest.raises(ManifestError, match="tokenized"):
        _scan('def run():\n    x = "unterminated\n    extcall IPool(pool).exchange()\n')


@pytest.mark.parametrize(
    "call",
    [
        "IPool(self.pool).exchange(1)",
        "self.pool.exchange(1)",
        "self.pools[i].exchange(1)",
        "pool.exchange(1)",
        "IStack(self.pool).pop()",
        "IPool(\n        self.pool\n    ).exchange(1)",
        "(IPool(self.pool)\n        .exchange(1))",
        "(IPool(self.pool).\n        exchange(1))",
        "self.pool .exchange(1)",
    ],
)
def test_vyper_0_3_call_without_a_keyword_is_unassessed(call: str):
    source = f"# @version 0.3.10\ndef run(pool: IPool, i: uint256):\n    x: uint256 = {call}\n"
    assert _scan(source) == ([], ["keywordless_call"])


def test_internal_attribute_calls_are_not_external_calls():
    source = (
        "import lib\n"
        "import a.b as nested\n"
        "from . import sibling as near, other\n"
        "from pkg import (\n    grouped,\n    renamed as inner,  # lib2\n)\n"
        "def run():\n"
        "    self.step()\n    self .step()\n    (lib\n        .go())\n"
        "    self.items.append(1)\n"
        "    lib.go(self.items.pop())\n"
        "    nested.go()\n    near.deep.go()\n    other.go()\n    grouped.go()\n    inner.go()\n"
        "    extcall lib.POOL.exchange(lib.quote(self.x.address))\n"
        "    y: uint256 = staticcall (IPool(lib.pool())).quote()\n"
    )
    assert _scan(source) == (["lib.POOL.exchange", "(IPool(lib.pool())).quote"], [])


@pytest.mark.parametrize(
    "builtin",
    ["send", "raw_create", "create_from_blueprint", "create_minimal_proxy_to", "create_copy_of"],
)
def test_builtin_that_sends_or_creates_is_a_call_site(tmp_path: Path, builtin: str):
    manifest = _project(tmp_path)
    with (tmp_path / "contracts" / "Router.vy").open("a") as handle:
        handle.write(f"def pay(to: address):\n    {builtin}(\n        to, 1)\n")
    report = analyze(load_manifest(manifest))
    assert report.status == "GAP"
    assert [f"{site.target}.{site.method}" for site in report.unregistered] == [f"to.{builtin}"]


def test_interface_methods_named_like_a_builtin_are_not_builtin_calls():
    source = (
        "interface IToken:\n    def send(to: address): nonpayable\n"
        "    def raw_call(to: address): nonpayable\n"
        "def run(token: IToken):\n    extcall token.send(self)\n    extcall token.raw_call(self)\n"
    )
    assert _scan(source) == (["token.send", "token.raw_call"], [])
    assert _scan("def run():\n    raw_call\n") == ([], ["raw_call"])
    assert _scan("def run():\n    send()\n") == ([], ["send"])


@pytest.mark.parametrize(
    "typo", ["contract", "contracts/Valut.vy", "contracts/*.vyy", "seams.toml"]
)
def test_source_entry_that_matches_nothing_is_an_error(tmp_path: Path, typo: str):
    manifest = _project(tmp_path)
    manifest.write_text(manifest.read_text().replace('["contracts"]', f'["contracts", "{typo}"]'))
    assert main(["--manifest", str(manifest)]) == 2


def test_symlinked_source_directory_is_scanned_and_a_cycle_ends(tmp_path: Path):
    manifest = _project(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "Hidden.vy").write_text("def run():\n    extcall IPool(self.pool).exchange()\n")
    (shared / "loop").symlink_to(shared, target_is_directory=True)
    (tmp_path / "contracts" / "linked").symlink_to(shared, target_is_directory=True)
    report = analyze(load_manifest(manifest))
    assert report.status == "GAP"
    assert [site.path for site in report.unregistered] == ["contracts/linked/Hidden.vy"]


def test_dangling_source_symlink_is_an_error(tmp_path: Path):
    manifest = _project(tmp_path)
    (tmp_path / "contracts" / "Gone.vy").symlink_to(tmp_path / "missing.vy")
    with pytest.raises(ManifestError, match="not a readable file"):
        analyze(load_manifest(manifest))


@pytest.mark.parametrize(
    ("correct", "misspelled"),
    [
        ("required =", "requried ="),
        ("required =", "# required ="),
        ("covers =", "cover ="),
        ("[project]", "[project]\nignore_call = []"),
        ("version = 1", "version = 1\nseam = []"),
    ],
)
def test_misspelled_or_missing_manifest_field_is_an_error(
    tmp_path: Path, correct: str, misspelled: str
):
    manifest = _project(tmp_path)
    manifest.write_text(manifest.read_text().replace(correct, misspelled))
    assert main(["--manifest", str(manifest)]) == 2


def test_target_and_ignore_patterns_are_case_sensitive_on_every_system(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("os.path.normcase", str.lower)
    manifest = _project(tmp_path)
    original = manifest.read_text()
    manifest.write_text(original.replace("IPool(pool).exchange", "ipool(*.exchange"))
    assert analyze(load_manifest(manifest)).status == "ERROR"
    manifest.write_text(
        original.replace("[project]", '[project]\nignore_calls = ["contracts/router.vy:*"]')
    )
    with (tmp_path / "contracts" / "Router.vy").open("a") as handle:
        handle.write("def read(feed: address):\n    staticcall IFeed(feed).price()\n")
    assert analyze(load_manifest(manifest)).status == "GAP"


def test_markdown_report_gives_the_reason_for_an_error(tmp_path: Path):
    manifest = _project(tmp_path)
    manifest.write_text(manifest.read_text().replace("::test_loss", "::test_gone"))
    rendered = render_markdown(analyze(load_manifest(manifest)))
    assert "Overall status: **ERROR**" in rendered
    assert "evidence test function not found: test_gone" in rendered


def test_seam_id_cannot_forge_a_report_line(tmp_path: Path):
    manifest = _project(tmp_path)
    forged = 'id = "x\\nOverall status: **PASS**\\n  PASS  y"'
    manifest.write_text(manifest.read_text().replace('id = "router.pool"', forged))
    report = analyze(load_manifest(manifest))
    assert "\nOverall status: **PASS**\n  PASS" not in render_markdown(report)
    assert "\nOverall status" not in render_text(report)


@pytest.mark.parametrize(
    ("before", "after", "error"),
    [
        (
            'caller = "contracts/Router.vy"',
            'caller = "contracts/Gone.vy"',
            "caller does not exist: contracts/Gone.vy",
        ),
        (
            'caller = "contracts/Router.vy"',
            'caller = "contracts/Pool.vy"',
            "declared call site not found: IPool(pool).exchange",
        ),
        (
            'id = "router.pool"',
            'id = "router.pool"\ncall_kind = "staticcall"',
            "declared call site not found: IPool(pool).exchange",
        ),
        (
            'neighbor = "contracts/Pool.vy"',
            'neighbor = "contracts/Gone.vy"',
            "neighbor source does not exist: contracts/Gone.vy",
        ),
        (
            "tests/test_seam.py::test_loss",
            "tests/test_gone.py::test_loss",
            "evidence test does not exist: tests/test_gone.py",
        ),
        (
            "tests/test_seam.py::test_loss",
            "tests/test_seam.py::test loss",
            "evidence test selector is invalid: test loss",
        ),
        (
            "tests/test_seam.py::test_loss",
            "tests/test_broken.py::test_loss",
            "evidence test cannot be parsed: tests/test_broken.py:1",
        ),
        (
            "tests/test_seam.py::test_loss",
            "tests/test_commented.py::test_loss",
            "evidence test function not found: test_loss",
        ),
    ],
)
def test_stale_manifest_reference_is_an_error(tmp_path: Path, before: str, after: str, error: str):
    manifest = _project(tmp_path)
    (tmp_path / "tests" / "test_broken.py").write_text("def test_loss(:\n")
    (tmp_path / "tests" / "test_commented.py").write_text("# def test_loss(): pass\n")
    assert before in manifest.read_text()
    manifest.write_text(manifest.read_text().replace(before, after))
    report = analyze(load_manifest(manifest))
    assert report.exit_code == 2
    assert error in report.seams[0].errors


@pytest.mark.parametrize(
    "body",
    [
        "",
        "version = 1\n",
        "version = 1\nseams = []\n",
        'version = 2\n[[seams]]\nid = "a"\ncaller = "a.vy"\ntarget = "a.b"\nrequired = []\n',
        "version = 1\n"
        + '[[seams]]\nid = "a"\ncaller = "a.vy"\ntarget = "a.b"\nrequired = []\n' * 2,
    ],
)
def test_empty_or_duplicated_manifest_is_rejected(tmp_path: Path, body: str):
    manifest = tmp_path / "seams.toml"
    manifest.write_text(body)
    with pytest.raises(ManifestError):
        load_manifest(manifest)


def test_text_markdown_and_json_name_the_same_problems(tmp_path: Path):
    manifest = _project(tmp_path)
    with (tmp_path / "contracts" / "Router.vy").open("a") as handle:
        handle.write("def more(feed: IFeed):\n    staticcall IFeed(feed).price()\n    raw_call\n")
    report = analyze(load_manifest(manifest))
    assert report.exit_code == 3
    for render in (render_json, render_text, render_markdown):
        rendered = render(report)
        for fact in ("UNASSESSED", "router.pool", "IFeed(feed)", "price", "raw_call"):
            assert fact in rendered, (render.__name__, fact)
