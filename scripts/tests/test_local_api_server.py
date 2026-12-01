"""Tests for the local (no-Cognito) dev API server, driven over real HTTP through ``_make_handler``."""

from __future__ import annotations

import http.client
import json
import os
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from api import authz
from api.abort_game import lambda_handler as abort_game
from api.create_game import lambda_handler as create_game
from api.delete_game import lambda_handler as delete_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from scripts import local_api_server
from scripts.local_api_server import _ROUTES, _make_handler

_ENVIRONMENT = {"GAMES_TABLE_NAME": "local-games", "STATE_MACHINE_ARN": "local-arn"}
_FRAMES_ROUTE = r"GET ^/games/(?P<gameId>[^/]+)/frames$"


def _match(method: str, path: str) -> tuple[dict[str, str], object] | None:
    for route_method, pattern, handler in _ROUTES:
        match = pattern.match(path)
        if route_method == method and match:
            return match.groupdict(), handler
    return None


def test_routes_dispatch_to_the_expected_handlers() -> None:
    assert _match("GET", "/config") == ({}, get_config)
    assert _match("POST", "/games") == ({}, create_game)
    assert _match("GET", "/games") == ({}, list_games)
    assert _match("GET", "/games/abc") == ({"gameId": "abc"}, get_game)
    assert _match("GET", "/games/abc/frames") == ({"gameId": "abc"}, get_frames)
    assert _match("POST", "/games/abc/abort") == ({"gameId": "abc"}, abort_game)
    assert _match("DELETE", "/games/abc") == ({"gameId": "abc"}, delete_game)


def test_unmatched_route_returns_none() -> None:
    assert _match("PATCH", "/games/abc") is None
    assert _match("GET", "/unknown") is None


class _Recorder:
    """Stands in for every Lambda handler: records the events it receives and answers 201."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def handler(self, name: str) -> Any:
        def handle(event: dict[str, Any], _context: Any) -> dict[str, Any]:
            self.calls.append((name, event))
            return {
                "statusCode": 201,
                "headers": {"content-type": "application/json", "x-handler": name},
                "body": json.dumps({"handled": name}),
            }

        return handle


Server = tuple[http.client.HTTPConnection, _Recorder]


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    recorder = _Recorder()
    # Keep the real route table (methods and path patterns); only the handlers are replaced.
    monkeypatch.setattr(
        local_api_server,
        "_ROUTES",
        [
            (method, pattern, recorder.handler(f"{method} {pattern.pattern}"))
            for method, pattern, _ in _ROUTES
        ],
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(_ENVIRONMENT))
    thread = threading.Thread(
        target=lambda: httpd.serve_forever(poll_interval=0.01), daemon=True
    )
    thread.start()
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
    saved = {name: os.environ.get(name) for name in _ENVIRONMENT}
    try:
        yield connection, recorder
    finally:
        connection.close()
        httpd.shutdown()
        httpd.server_close()
        thread.join()
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _request(
    connection: http.client.HTTPConnection,
    method: str,
    path: str,
    body: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    text = response.read().decode()
    return response.status, {k.lower(): v for k, v in response.getheaders()}, text


def test_a_request_reaches_the_handler_as_an_api_gateway_event(server: Server) -> None:
    connection, recorder = server

    status, headers, body = _request(
        connection, "GET", "/games/abc/frames?limit=5&cursor=xyz&limit=9"
    )

    assert status == 201
    assert json.loads(body) == {"handled": _FRAMES_ROUTE}
    assert headers["x-handler"] == _FRAMES_ROUTE
    ((_, event),) = recorder.calls
    assert event["httpMethod"] == "GET"
    assert event["pathParameters"] == {"gameId": "abc"}
    # The first value wins for a repeated key.
    assert event["queryStringParameters"] == {"limit": "5", "cursor": "xyz"}
    assert event["body"] is None


def test_requests_without_path_parameters_or_query_send_none(server: Server) -> None:
    connection, recorder = server

    _request(connection, "GET", "/games")

    ((_, event),) = recorder.calls
    assert event["pathParameters"] is None
    assert event["queryStringParameters"] is None


def test_the_local_user_is_injected_as_a_creator(server: Server) -> None:
    connection, recorder = server

    _request(connection, "DELETE", "/games/abc", headers={"Authorization": "Bearer ignored"})

    ((_, event),) = recorder.calls
    claims = event["requestContext"]["authorizer"]["claims"]
    assert claims == {"sub": "local-dev-user", "cognito:groups": ["GameCreators"]}
    assert authz.user_role(event) == authz.CREATOR


def test_the_request_body_is_decoded_by_content_length(server: Server) -> None:
    connection, recorder = server
    payload = json.dumps({"budget": {"maxSpendUsd": 2}, "note": "café"})

    _request(connection, "POST", "/games", body=payload.encode(), headers={"Content-Type": "application/json"})

    ((name, event),) = recorder.calls
    assert name.startswith("POST")
    assert event["body"] == payload


def test_the_environment_is_applied_before_the_handler_runs(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, _ = server
    for name in _ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    seen: dict[str, str | None] = {}

    def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
        seen.update({name: os.environ.get(name) for name in _ENVIRONMENT})
        return {"statusCode": 200, "body": "{}"}

    monkeypatch.setattr(local_api_server, "_ROUTES", [("GET", _ROUTES[2][1], handler)])

    _request(connection, "GET", "/games")

    assert seen == _ENVIRONMENT


def test_an_unknown_route_is_404_with_cors_headers_and_calls_no_handler(server: Server) -> None:
    connection, recorder = server

    status, headers, _ = _request(connection, "GET", "/unknown", headers={"Origin": "http://dev"})

    assert status == 404
    assert headers["access-control-allow-origin"] == "http://dev"
    assert recorder.calls == []


def test_a_dispatched_response_carries_cors_headers_and_the_handler_headers(
    server: Server,
) -> None:
    connection, _ = server

    _, headers, _ = _request(
        connection, "GET", "/config", headers={"Origin": "http://localhost:5173"}
    )

    assert headers["access-control-allow-origin"] == "http://localhost:5173"
    assert headers["access-control-allow-headers"] == "content-type,authorization"
    assert "DELETE" in headers["access-control-allow-methods"]
    assert headers["content-type"] == "application/json"


def test_without_an_origin_header_any_origin_is_allowed(server: Server) -> None:
    connection, _ = server

    _, headers, _ = _request(connection, "GET", "/config")

    assert headers["access-control-allow-origin"] == "*"


def test_preflight_requests_are_answered_without_calling_a_handler(server: Server) -> None:
    connection, recorder = server

    status, headers, body = _request(
        connection, "OPTIONS", "/games", headers={"Origin": "http://dev"}
    )

    assert status == 204
    assert body == ""
    assert headers["access-control-allow-origin"] == "http://dev"
    assert recorder.calls == []
