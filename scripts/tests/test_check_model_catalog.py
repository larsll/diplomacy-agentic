from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from agents.runtime_bridge.client import RuntimeInvocation, RuntimeModelInvocation
from scripts import check_model_catalog
from scripts.check_model_catalog import check_model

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
