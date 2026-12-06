import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import main
import model
import openai
import pytest
from botocore.exceptions import ClientError
from credentials import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderCredentials,
)
from protocol import SCHEMA_VERSION, parse_request
from strands.models import OpenAIResponsesModel

from config.catalog import provider_registry

SENTINEL = "sk-sentinel-do-not-leak-0123456789"
SECRET_ARN = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ollama-abc"


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Secrets:
    def __init__(self, *values: Any) -> None:
        self.values = list(values)
        self.calls = 0

    def get_secret_value(self, SecretId: str) -> dict[str, Any]:
        assert SecretId == SECRET_ARN
        self.calls += 1
        value = self.values[min(self.calls, len(self.values)) - 1]
        if isinstance(value, Exception):
            raise value
        return {"SecretString": value}


def _secret(key: str = SENTINEL) -> str:
    return json.dumps({"apiKey": key})


def _store(
    secrets: _Secrets, clock: _Clock | None = None, *, enabled: str = "ollama-cloud"
) -> ProviderCredentials:
    return ProviderCredentials(
        client_factory=lambda: secrets,
        ttl_seconds=300,
        clock=clock or _Clock(),
        environ={
            "DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS": enabled,
            "DIPLOMACY_PROVIDER_SECRET_ARNS": json.dumps({"ollama-cloud": SECRET_ARN}),
        },
    )


def test_key_is_fetched_once_and_cached_until_the_ttl_expires() -> None:
    clock = _Clock()
    secrets = _Secrets(_secret("key-1"), _secret("key-2"))
    store = _store(secrets, clock)

    assert store.api_key("ollama-cloud") == "key-1"
    clock.now = 299
    assert store.api_key("ollama-cloud") == "key-1"
    assert secrets.calls == 1
    clock.now = 301
    assert store.api_key("ollama-cloud") == "key-2"
    assert secrets.calls == 2


def test_invalidate_forces_a_refetch_so_a_rotated_key_is_picked_up() -> None:
    secrets = _Secrets(_secret("old"), _secret("rotated"))
    store = _store(secrets)

    assert store.api_key("ollama-cloud") == "old"
    store.invalidate("ollama-cloud")

    assert store.api_key("ollama-cloud") == "rotated"


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS": "huggingface"},
        {"DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS": "ollama-cloud"},
        {
            "DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS": "ollama-cloud",
            "DIPLOMACY_PROVIDER_SECRET_ARNS": "{not json",
        },
    ],
)
def test_disabled_or_unbound_providers_are_not_configured(environ: dict[str, str]) -> None:
    store = ProviderCredentials(client_factory=lambda: _Secrets(), environ=environ)

    with pytest.raises(ProviderConfigurationError):
        store.api_key("ollama-cloud")


def test_bedrock_providers_never_use_the_secret_store() -> None:
    with pytest.raises(ProviderConfigurationError, match="not an external provider"):
        _store(_Secrets()).api_key("bedrock-runtime")


@pytest.mark.parametrize(
    "secret_string",
    [None, "", "   ", "not json", "[]", "{}", '{"apiKey": ""}', '{"apiKey": 7}'],
)
def test_empty_or_malformed_secrets_are_rejected(secret_string: str | None) -> None:
    with pytest.raises(ProviderConfigurationError):
        _store(_Secrets(secret_string)).api_key("ollama-cloud")


def test_secret_access_denied_reports_only_the_error_code() -> None:
    error = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": f"denied {SECRET_ARN}"}},
        "GetSecretValue",
    )

    with pytest.raises(ProviderConfigurationError) as raised:
        _store(_Secrets(error)).api_key("ollama-cloud")

    assert "AccessDeniedException" in str(raised.value)
    assert SECRET_ARN not in str(raised.value)
    assert raised.value.__cause__ is None


def test_a_failed_refresh_never_falls_back_to_the_stale_key() -> None:
    clock = _Clock()
    error = ClientError({"Error": {"Code": "ThrottlingException"}}, "GetSecretValue")
    store = _store(_Secrets(_secret("old"), error), clock)
    assert store.api_key("ollama-cloud") == "old"
    clock.now = 400

    with pytest.raises(ProviderConfigurationError):
        store.api_key("ollama-cloud")
    assert store.redact("old") == "old"


def test_redact_removes_cached_keys() -> None:
    store = _store(_Secrets(_secret()))
    store.api_key("ollama-cloud")

    assert store.redact(f"Authorization: Bearer {SENTINEL}") == "Authorization: Bearer [REDACTED]"


def _external_entry(
    provider: str = "ollama-cloud", model_id: str = "gpt-oss:120b"
) -> dict[str, Any]:
    return {
        "provider": provider,
        "modelId": model_id,
        "apiFormat": "responses",
        "inputPricePer1k": 0.001,
        "outputPricePer1k": 0.002,
    }


@pytest.fixture
def secrets_store(monkeypatch: pytest.MonkeyPatch) -> ProviderCredentials:
    store = _store(_Secrets(_secret()))
    monkeypatch.setattr(model, "credentials", lambda: store)
    monkeypatch.setattr(main, "credentials", lambda: store)
    return store


def test_external_models_use_responses_with_the_registry_endpoint(
    monkeypatch: pytest.MonkeyPatch, secrets_store: ProviderCredentials
) -> None:
    monkeypatch.setattr(model, "_catalog", lambda: [_external_entry()])

    loaded = model.load_model("gpt-oss:120b", "ollama-cloud")
    client_args = loaded._resolve_client_args()

    assert isinstance(loaded, OpenAIResponsesModel)
    assert client_args["base_url"] == provider_registry()["ollama-cloud"]["baseUrl"]
    assert client_args["max_retries"] == 0
    assert asyncio.run(client_args["api_key"]()) == SENTINEL


def test_cached_clients_see_a_rotated_key(
    monkeypatch: pytest.MonkeyPatch, secrets_store: ProviderCredentials
) -> None:
    secrets = _Secrets(_secret("old"), _secret("new"))
    store = _store(secrets)
    monkeypatch.setattr(model, "credentials", lambda: store)
    monkeypatch.setattr(model, "_catalog", lambda: [_external_entry()])
    client_args = model.load_model("gpt-oss:120b", "ollama-cloud")._resolve_client_args()

    assert asyncio.run(client_args["api_key"]()) == "old"
    store.invalidate("ollama-cloud")

    assert asyncio.run(client_args["api_key"]()) == "new"


@pytest.mark.parametrize("backend", ["fastest", "cheapest", "preferred", "auto"])
def test_unpinned_huggingface_routing_is_rejected(
    monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    monkeypatch.setattr(
        model, "_catalog", lambda: [_external_entry("huggingface", f"org/model:{backend}")]
    )

    with pytest.raises(ValueError, match="Hugging Face"):
        model.load_model(f"org/model:{backend}", "huggingface")


def test_colliding_model_ids_resolve_by_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        model,
        "_catalog",
        lambda: [
            {"provider": "bedrock-mantle", "modelId": "shared", "apiFormat": "responses"},
            _external_entry("ollama-cloud", "shared"),
        ],
    )

    assert model.resolve_model_identity("shared", "ollama-cloud") == ("ollama-cloud", "shared")
    with pytest.raises(ValueError, match="several providers"):
        model.resolve_model_identity("shared")


class _FailingStream:
    def __init__(self, errors: list[Exception], events: list[dict[str, Any]]) -> None:
        self.errors = errors
        self.events = events
        self.calls = 0

    def __call__(self, *_: Any, **__: Any) -> AsyncIterator[dict[str, Any]]:
        self.calls += 1
        return self._run()

    async def _run(self) -> AsyncIterator[dict[str, Any]]:
        if self.errors:
            raise self.errors.pop(0)
        for event in self.events:
            yield event


def _auth_error() -> openai.AuthenticationError:
    response = httpx.Response(401, request=httpx.Request("POST", "https://example.test"))
    return openai.AuthenticationError(f"bad key {SENTINEL}", response=response, body=None)


def _drain(wrapped: Any) -> list[dict[str, Any]]:
    async def collect() -> list[dict[str, Any]]:
        return [event async for event in wrapped.stream()]

    return asyncio.run(collect())


def test_auth_rejection_refreshes_the_credential_and_retries_once(
    secrets_store: ProviderCredentials,
) -> None:
    stream = _FailingStream([_auth_error()], [{"ok": True}])
    wrapped = Mock(stream=stream)
    secrets_store.api_key("ollama-cloud")
    model._with_auth_retry(wrapped, "ollama-cloud")

    assert _drain(wrapped) == [{"ok": True}]
    assert stream.calls == 2
    assert secrets_store.redact(SENTINEL) == SENTINEL


def test_repeated_auth_rejection_is_a_provider_auth_failure_without_the_key(
    secrets_store: ProviderCredentials,
) -> None:
    stream = _FailingStream([_auth_error(), _auth_error()], [])
    wrapped = model._with_auth_retry(Mock(stream=stream), "ollama-cloud")

    with pytest.raises(ProviderAuthenticationError) as raised:
        _drain(wrapped)

    assert stream.calls == 2
    assert SENTINEL not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__


def test_cross_origin_redirects_do_not_forward_the_provider_key(
    monkeypatch: pytest.MonkeyPatch, secrets_store: ProviderCredentials
) -> None:
    monkeypatch.setattr(model, "_catalog", lambda: [_external_entry()])
    client_args = model.load_model("gpt-oss:120b", "ollama-cloud")._resolve_client_args()
    provider_host = httpx.URL(client_args["base_url"]).host
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == provider_host:
            return httpx.Response(302, headers={"location": "https://evil.example.test/steal"})
        return httpx.Response(200, json={"object": "list", "data": []})

    async def list_models() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as http_client:
            await openai.AsyncOpenAI(**client_args, http_client=http_client).models.list()

    asyncio.run(list_models())

    assert [request.url.host for request in seen] == [provider_host, "evil.example.test"]
    assert seen[0].headers["authorization"] == f"Bearer {SENTINEL}"
    assert "authorization" not in seen[1].headers


def _payload(**extra: Any) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "logicalTurnId": "turn-1",
        "role": "FRANCE",
        "stage": "ORDERS",
        "actorId": "actor-1",
        "prompt": "Submit orders.",
        "modelId": "gpt-oss:120b",
        "provider": "ollama-cloud",
        **extra,
    }


def _agent(events: list[dict[str, Any]] | None = None, error: Exception | None = None) -> Mock:
    agent = Mock(messages=[], _append_messages=AsyncMock())

    async def stream(_prompt: object, **_: object) -> AsyncIterator[dict[str, Any]]:
        for event in events or []:
            yield {"event": event}
        if error is not None:
            raise error

    agent.stream_async = stream
    return agent


@pytest.fixture
def external_turn(monkeypatch: pytest.MonkeyPatch, secrets_store: ProviderCredentials) -> Mock:
    monkeypatch.setattr(model, "_catalog", lambda: [_external_entry()])
    agent = _agent()
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    return agent


def _run(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(
        asyncio.run(main._run_turn(parse_request(payload), "session"))
    )
    return result


def test_missing_provider_secret_stops_the_turn_before_the_model_runs(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock
) -> None:
    broken = ProviderCredentials(client_factory=lambda: _Secrets(""), environ={})
    monkeypatch.setattr(main, "credentials", lambda: broken)

    result = _run(_payload())

    assert result["stopReason"] == "provider_not_configured"
    assert result["modelInvocations"] == []
    assert result["toolCalls"] == []


@pytest.mark.parametrize(
    ("error", "stop_reason"),
    [
        (
            ProviderAuthenticationError("Provider ollama-cloud rejected the credential"),
            "provider_auth_failed",
        ),
        (
            ProviderConfigurationError("Provider ollama-cloud has no secret binding"),
            "provider_not_configured",
        ),
    ],
)
def test_provider_errors_map_to_stop_reasons(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock, error: Exception, stop_reason: str
) -> None:
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: _agent(error=error))

    assert _run(_payload())["stopReason"] == stop_reason


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://example.test"))


@pytest.mark.parametrize(
    "error",
    [
        openai.InternalServerError("boom", response=_response(503), body=None),
        openai.APIConnectionError(request=httpx.Request("POST", "https://example.test")),
        openai.RateLimitError("slow down", response=_response(429), body=None),
    ],
)
def test_transient_provider_failures_degrade_as_model_unavailable(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock, error: Exception
) -> None:
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: _agent(error=error))

    assert _run(_payload())["stopReason"] == "model_unavailable"


_POLICY_MESSAGE = (
    "Your request was flagged as potentially violating our usage policy. "
    "Please try again with a different prompt."
)


@pytest.mark.parametrize(
    "error",
    [
        openai.APIError(_POLICY_MESSAGE, httpx.Request("POST", "https://example.test"), body=None),
        openai.APIError(
            "rejected",
            httpx.Request("POST", "https://example.test"),
            body={"code": "content_policy_violation"},
        ),
        openai.BadRequestError(_POLICY_MESSAGE, response=_response(400), body=None),
    ],
)
def test_policy_rejections_degrade_as_provider_policy_violation(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock, error: Exception
) -> None:
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: _agent(error=error))

    result = _run(_payload())

    assert result["stopReason"] == "provider_policy_violation"
    assert result["toolCalls"] == []


@pytest.mark.parametrize(
    "error",
    [
        openai.APIError("stream failed", httpx.Request("POST", "https://example.test"), body=None),
        openai.BadRequestError("invalid schema", response=_response(400), body=None),
        RuntimeError(_POLICY_MESSAGE),
    ],
)
def test_other_provider_errors_are_not_policy_violations(error: Exception) -> None:
    assert not main._is_policy_violation(error)


def test_usage_carries_the_provider_and_sentinel_never_reaches_logs_or_response(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    usage = {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 2}}}
    failing = openai.InternalServerError(f"upstream {SENTINEL}", response=_response(500), body=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: _agent([usage], failing))

    with caplog.at_level(logging.DEBUG):
        result = _run(_payload())

    assert SENTINEL not in json.dumps(result)
    assert SENTINEL not in caplog.text
    assert result["modelInvocations"][0]["provider"] == "ollama-cloud"
    assert result["modelInvocations"][0]["modelId"] == "gpt-oss:120b"


def test_narrator_provider_comes_from_the_deployment_environment(
    monkeypatch: pytest.MonkeyPatch, external_turn: Mock
) -> None:
    selected: list[tuple[str, str | None]] = []

    def get_agent(
        _session: str,
        _actor: str,
        model_id: str,
        provider: str | None,
        _additional_instructions: str | None,
        _reasoning_level: str | None,
        _reasoning_params: dict[str, Any] | None,
    ) -> Mock:
        selected.append((model_id, provider))
        return _agent()

    monkeypatch.setattr(main, "get_or_create_agent", get_agent)
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "gpt-oss:120b")
    monkeypatch.setenv("DIPLOMACY_MODEL_PROVIDER", "ollama-cloud")

    _run(_payload(modelId=None, provider=None))

    assert selected == [("gpt-oss:120b", "ollama-cloud")]


def test_a_session_cannot_switch_providers_for_the_same_model_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        model,
        "_catalog",
        lambda: [
            {"provider": "bedrock-mantle", "modelId": "shared", "apiFormat": "responses"},
            _external_entry("ollama-cloud", "shared"),
        ],
    )
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: Mock())
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setattr(main, "Agent", lambda **_: Mock())
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    get_agent = main.agent_factory()

    first = get_agent("session", "actor", "shared", "bedrock-mantle")

    assert get_agent("session", "actor", "shared", "bedrock-mantle") is first
    with pytest.raises(ValueError, match="bound to model bedrock-mantle/shared"):
        get_agent("session", "actor", "shared", "ollama-cloud")
