import json
from typing import Any

import pytest

from api.authz import require_role
from api.cors import cors_headers

_SPA = "https://spa.example.test"
_ALLOWED_HEADER = "Access-Control-Allow-Origin"


@pytest.fixture(autouse=True)
def _allowed_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", f"{_SPA},http://localhost:5173")


def _event(origin_header: dict[str, str] | None) -> dict[str, Any]:
    return {"headers": origin_header}


@pytest.mark.parametrize("header_name", ["origin", "Origin"])
def test_an_allowed_origin_is_echoed_with_credentials(header_name: str) -> None:
    headers = cors_headers(_event({header_name: _SPA}))

    assert headers[_ALLOWED_HEADER] == _SPA
    assert headers["Access-Control-Allow-Credentials"] == "true"
    assert headers["content-type"] == "application/json"


def test_every_configured_origin_is_allowed() -> None:
    assert cors_headers(_event({"origin": "http://localhost:5173"}))[_ALLOWED_HEADER] == (
        "http://localhost:5173"
    )


@pytest.mark.parametrize(
    "event",
    [
        _event({"origin": "https://evil.example.test"}),
        # A prefix or suffix of an allowed origin is not that origin.
        _event({"origin": f"{_SPA}.evil.example.test"}),
        _event({"origin": "https://spa.example"}),
        _event({"origin": ""}),
        _event({}),
        _event(None),
        {},
    ],
)
def test_other_or_missing_origins_get_no_cors_grant(event: dict[str, Any]) -> None:
    headers = cors_headers(event)

    assert headers == {"content-type": "application/json"}


def test_nothing_is_allowed_when_no_origins_are_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOWED_ORIGINS")

    # An empty allow-list must not match a request that sends an empty Origin either.
    assert _ALLOWED_HEADER not in cors_headers(_event({"origin": _SPA}))
    assert _ALLOWED_HEADER not in cors_headers(_event({"origin": ""}))


def test_error_responses_carry_the_same_cors_grant() -> None:
    event = {
        "headers": {"Origin": _SPA},
        "requestContext": {"authorizer": {"claims": {"cognito:groups": []}}},
    }

    denied = require_role(event, {"creator"})

    assert denied is not None
    assert denied["statusCode"] == 403
    assert denied["headers"][_ALLOWED_HEADER] == _SPA
    assert "Access denied" in json.loads(denied["body"])["message"]
