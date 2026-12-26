from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from vyper_scales.sig_matrix.checker import ResultsError, check, load_results
from vyper_scales.sig_matrix.matrix import generate_cases
from vyper_scales.sig_matrix.models import SignaturePolicy
from vyper_scales.sig_matrix.policy import SignaturePolicyError, load_policy
from vyper_scales.sig_matrix.render import render_check_text

POLICY_PATH = Path(__file__).parents[1] / "examples" / "sig-matrix" / "policy.toml"


def _passing_results(policy: SignaturePolicy) -> tuple[dict[str, str], ...]:
    return tuple(
        {
            "id": case.case_id,
            "observed": case.expected,
            "path": case.verification_path,
        }
        for case in generate_cases(policy)
    )


def test_default_policy_covers_all_account_families():
    policy = load_policy(POLICY_PATH)
    cases = generate_cases(policy)
    accounts = {case.account for case in cases}
    assert {
        "eoa",
        "deployed-contract-wallet",
        "code-bearing-eoa",
        "counterfactual-wallet",
    } <= accounts
    assert len(cases) == 20


def test_complete_matching_results_pass():
    policy = load_policy(POLICY_PATH)
    report = check(policy, _passing_results(policy))
    assert report.status == "PASS"
    assert report.observed_cases == report.expected_cases


def test_missing_case_fails_closed():
    policy = load_policy(POLICY_PATH)
    observed = _passing_results(policy)[:-1]
    report = check(policy, observed)
    assert report.status == "FAIL"
    assert len(report.missing) == 1


def test_wrong_outcome_and_wrong_path_are_mismatches():
    policy = load_policy(POLICY_PATH)
    observed = list(_passing_results(policy))
    observed[0] = {"id": observed[0]["id"], "observed": "reject", "path": "erc1271"}
    report = check(policy, tuple(observed))
    assert report.status == "FAIL"
    assert report.mismatches[0].case_id == observed[0]["id"]


def test_erc6492_is_opt_in():
    disabled = SignaturePolicy(erc6492=False)
    enabled = replace(disabled, erc6492=True)
    disabled_case = {case.case_id: case for case in generate_cases(disabled)}
    enabled_case = {case.case_id: case for case in generate_cases(enabled)}
    assert disabled_case["erc6492-counterfactual-valid"].expected == "reject"
    assert enabled_case["erc6492-counterfactual-valid"].expected == "accept"


def test_required_erc7739_rejects_raw_digest():
    policy = SignaturePolicy(erc7739_mode="required")
    cases = {case.case_id: case for case in generate_cases(policy)}
    assert cases["erc7739-raw-digest"].expected == "reject"
    assert cases["erc7739-nested-valid"].expected == "accept"


def test_erc7739_without_1271_is_invalid(tmp_path: Path):
    policy = tmp_path / "policy.toml"
    policy.write_text('version = 1\n[policy]\nerc1271 = false\nerc7739_mode = "required"\n')
    with pytest.raises(SignaturePolicyError, match="requires ERC-1271"):
        load_policy(policy)


def test_erc6492_without_1271_is_invalid(tmp_path: Path):
    policy = tmp_path / "policy.toml"
    policy.write_text(
        'version = 1\n[policy]\nerc1271 = false\nerc6492 = true\nerc7739_mode = "disabled"\n'
    )
    with pytest.raises(SignaturePolicyError, match="6492 support requires ERC-1271"):
        load_policy(policy)


def test_code_bearing_eoa_path_does_not_claim_disabled_1271():
    policy = SignaturePolicy(erc1271=False, erc7739_mode="disabled")
    cases = {case.case_id: case for case in generate_cases(policy)}
    assert cases["code-bearing-eoa-ecdsa"].verification_path == "ecrecover"


def test_duplicate_observed_result_is_error():
    policy = load_policy(POLICY_PATH)
    observed = _passing_results(policy)
    with pytest.raises(ResultsError, match="duplicate"):
        check(policy, observed + (observed[0],))


def test_embedded_policy_fingerprint_must_match(tmp_path: Path):
    policy = load_policy(POLICY_PATH)
    payload = {
        "policy_fingerprint": "0" * 64,
        "results": list(_passing_results(policy)),
    }
    path = tmp_path / "results.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ResultsError, match="policy_fingerprint"):
        check(policy, load_results(path))
    payload["policy_fingerprint"] = check(policy, _passing_results(policy)).policy_fingerprint
    path.write_text(json.dumps(payload))
    assert check(policy, load_results(path)).status == "PASS"


def test_invalid_policy_cannot_be_constructed():
    with pytest.raises(SignaturePolicyError, match="6492"):
        SignaturePolicy(erc1271=False, erc6492=True, erc7739_mode="disabled")


def test_result_ids_are_unique_and_non_empty():
    cases = generate_cases(load_policy(POLICY_PATH))
    assert len(cases) == len({case.case_id for case in cases})
    with pytest.raises(ResultsError, match="id"):
        check(load_policy(POLICY_PATH), ({"id": "", "observed": "accept"},))


def test_result_shape_is_json_serializable():
    policy = load_policy(POLICY_PATH)
    payload = {"results": list(_passing_results(policy))}
    assert json.loads(json.dumps(payload))["results"][0]["observed"] in {"accept", "reject"}


def test_repeated_json_key_in_results_is_an_error(tmp_path: Path):
    path = tmp_path / "results.json"
    path.write_text('[{"id": "eoa-high-s", "observed": "accept", "observed": "reject"}]')
    with pytest.raises(ValueError, match="duplicate JSON keys: observed"):
        load_results(path)


@pytest.mark.parametrize(
    "body", ["[polciy]\nerc6492 = true\n", "", "[policy]\n[polcy]\nerc6492 = true\n"]
)
def test_policy_without_its_table_never_falls_back_to_defaults(tmp_path: Path, body: str):
    path = tmp_path / "policy.toml"
    path.write_text(f"version = 1\n{body}")
    with pytest.raises(SignaturePolicyError, match="polic"):
        load_policy(path)


@pytest.mark.parametrize("path", ["", None, 0, []])
def test_reported_path_must_name_a_route(path: object):
    policy = load_policy(POLICY_PATH)
    observed = [dict(result) for result in _passing_results(policy)]
    observed[0]["path"] = path
    with pytest.raises(ResultsError, match="path must be a non-empty string"):
        check(policy, tuple(observed))


def test_result_id_cannot_forge_a_report_line():
    policy = load_policy(POLICY_PATH)
    forged = {"id": "x\nvyper-sig-matrix: PASS", "observed": "accept"}
    rendered = render_check_text(check(policy, (*_passing_results(policy), forged)))
    assert "\nvyper-sig-matrix: PASS" not in rendered


@pytest.mark.parametrize("change", [{"path": "ecrecover-anything"}, {"observed": "reject"}])
def test_wrong_path_or_wrong_outcome_alone_fails(change: dict[str, str]):
    policy = load_policy(POLICY_PATH)
    observed = [dict(result) for result in _passing_results(policy)]
    observed[0].update(change)
    report = check(policy, tuple(observed))
    assert report.exit_code == 1
    assert [mismatch.case_id for mismatch in report.mismatches] == [observed[0]["id"]]


def test_result_for_an_unknown_case_fails():
    policy = load_policy(POLICY_PATH)
    extra = {"id": "invented", "observed": "accept"}
    report = check(policy, (*_passing_results(policy), extra))
    assert report.exit_code == 1
    assert report.unexpected == ("invented",)


@pytest.mark.parametrize("observed", ["", "skip", "ACCEPT", None])
def test_outcome_other_than_accept_or_reject_is_an_error(observed: object):
    policy = load_policy(POLICY_PATH)
    results = [dict(result) for result in _passing_results(policy)]
    results[0]["observed"] = observed
    with pytest.raises(ResultsError, match=r"accept\|reject"):
        check(policy, tuple(results))


@pytest.mark.parametrize(
    "body",
    [
        "[policy]\n",
        "version = 2\n[policy]\n",
        "version = 1\n[policy]\nerc6429 = true\n",
        'version = 1\n[policy]\nerc7739_mode = "requird"\n',
        'version = 1\n[policy]\nenforce_low_s = "false"\n',
    ],
)
def test_signature_policy_mistakes_are_rejected(tmp_path: Path, body: str):
    path = tmp_path / "policy.toml"
    path.write_text(body)
    with pytest.raises(SignaturePolicyError):
        load_policy(path)
