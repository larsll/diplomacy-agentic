from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from agents.runtime_bridge.client import RuntimeInvocation, RuntimeModelInvocation
from scripts import check_model_catalog
from scripts.check_model_catalog import check_model
from config.catalog import load_catalog

_ENTRY = {
    "provider": "bedrock-runtime",
    "modelId": "global.openai.gpt-5.6-terra",
    "apiFormat": "responses",
}


def _invocation(model_id: str, *, cache_read: int = 0, tool: bool = True) -> RuntimeInvocation:
    return RuntimeInvocation(
        tool_calls=[{"id": "t1", "name": "end_negotiation", "input": {}}] if tool else [],
        text_output="" if tool else "I would rather chat.",
        model_invocations=[
            RuntimeModelInvocation("i1", model_id, 1500, 10, cache_read, 0, 300),
        ],
    )


def _check(monkeypatch: pytest.MonkeyPatch, *results: object) -> check_model_catalog.ModelCheck:
    invoke = Mock(side_effect=list(results))
    monkeypatch.setattr(check_model_catalog, "invoke_runtime_once", invoke)
    return check_model(
        _ENTRY,
        runtime_arn="arn:runtime/DiplomacyDevFRANCE-abc",
        power="FRANCE",
        run_id="run",
        region="eu-central-1",
        timeout_s=60,
    )


def test_model_passes_with_tool_calls_on_both_calls_and_reports_cache_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_id = _ENTRY["modelId"]

    check = _check(monkeypatch, _invocation(model_id), _invocation(model_id, cache_read=1400))

    assert check.ok and check.error is None
    assert check.api_format == "responses"
    assert check.calls[1]["cacheReadInputTokens"] == 1400


def test_reasoning_check_sends_the_selected_snapshot_on_both_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = next(entry for entry in load_catalog() if entry["modelId"] == _ENTRY["modelId"])
    invoke = Mock(side_effect=[_invocation(entry["modelId"]), _invocation(entry["modelId"])])
    monkeypatch.setattr(check_model_catalog, "invoke_runtime_once", invoke)
    check = check_model(
        entry,
        runtime_arn="arn",
        power="FRANCE",
        run_id="run",
        region="r",
        timeout_s=90,
        reasoning_level="high",
    )
    assert check.ok
    assert check.reasoning_level == "high"
    assert all(
        call.kwargs["reasoning_config"]
        == {"level": "high", "params": {"reasoning": {"effort": "high"}}}
        for call in invoke.call_args_list
    )


def test_explicit_models_missing_a_requested_level_fail_before_aws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "sys.argv",
        [
            "check_model_catalog",
            "--models",
            "global.openai.gpt-6-sol",
            "eu.amazon.nova-pro-v1:0",
            "--reasoning-level",
            "high",
        ],
    )
    runtime_arn = Mock()
    monkeypatch.setattr(check_model_catalog, "_runtime_arn", runtime_arn)
    with pytest.raises(SystemExit) as error:
        check_model_catalog.main()
    assert error.value.code == 2
    runtime_arn.assert_not_called()


def test_model_fails_without_a_tool_call(monkeypatch: pytest.MonkeyPatch) -> None:
    check = _check(monkeypatch, _invocation(_ENTRY["modelId"], tool=False))

    assert not check.ok
    assert "no tool call" in (check.error or "")


def test_model_fails_when_runtime_serves_a_different_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    check = _check(monkeypatch, _invocation("eu.anthropic.claude-sonnet-5"))

    assert not check.ok
    assert "other model" in (check.error or "")


def test_runtime_500_reports_the_container_error(monkeypatch: pytest.MonkeyPatch) -> None:
    error = ClientError(
        {"Error": {"Code": "RuntimeClientError", "Message": "Received error (500)"}},
        "InvokeAgentRuntime",
    )
    monkeypatch.setattr(
        check_model_catalog,
        "_runtime_error_detail",
        lambda *_: "NotFoundError: The model does not exist",
    )

    check = _check(monkeypatch, error)

    assert not check.ok
    assert check.error == "NotFoundError: The model does not exist"


_COLLIDING = [
    {"provider": "bedrock-mantle", "modelId": "shared"},
    {"provider": "ollama-cloud", "modelId": "shared"},
    {"provider": "huggingface", "modelId": "org/model:together"},
]


@pytest.mark.parametrize(
    ("selectors", "expected"),
    [
        (None, 3),
        (["shared"], 2),
        (["ollama-cloud/shared"], 1),
        (["huggingface/org/model:together"], 1),
        (["org/model:together"], 1),
        (["ollama-cloud/missing"], 0),
    ],
)
def test_models_are_selected_by_pair_or_bare_id(selectors: list[str] | None, expected: int) -> None:
    assert len(check_model_catalog.select_entries(_COLLIDING, selectors)) == expected


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (None, []),
        (["a/b", "c"], ["a/b", "c"]),
        (["a/b,c", "d"], ["a/b", "c", "d"]),
        (["a/b, c,"], ["a/b", "c"]),
    ],
)
def test_model_selectors_accept_spaces_or_commas(
    arguments: list[str] | None, expected: list[str]
) -> None:
    assert check_model_catalog.split_selectors(arguments) == expected


def test_provider_is_sent_and_usage_is_checked_against_the_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = {"provider": "ollama-cloud", "modelId": "shared", "apiFormat": "responses"}
    invoke = Mock(
        side_effect=[
            RuntimeInvocation(
                [{"id": "t1", "name": "end_negotiation", "input": {}}],
                "",
                [RuntimeModelInvocation("i1", "shared", 10, 1, 0, 0, 5, provider="bedrock-mantle")],
            )
        ]
    )
    monkeypatch.setattr(check_model_catalog, "invoke_runtime_once", invoke)

    check = check_model(
        entry, runtime_arn="arn", power="FRANCE", run_id="run", region="r", timeout_s=60
    )

    assert invoke.call_args.kwargs["provider"] == "ollama-cloud"
    assert not check.ok and "other model" in (check.error or "")


@pytest.mark.parametrize(
    "stop_reason",
    ["provider_not_configured", "provider_auth_failed", "provider_policy_violation"],
)
def test_provider_failures_fail_the_check_with_the_stop_reason(
    monkeypatch: pytest.MonkeyPatch, stop_reason: str
) -> None:
    result = RuntimeInvocation([], "", [], stop_reason=stop_reason)

    check = _check(monkeypatch, result)

    assert not check.ok and stop_reason in (check.error or "")
