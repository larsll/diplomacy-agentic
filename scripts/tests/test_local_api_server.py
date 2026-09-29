"""Route-table tests for the local (no-Cognito) dev API server."""

from __future__ import annotations

from api.abort_game import lambda_handler as abort_game
from api.create_game import lambda_handler as create_game
from api.delete_game import lambda_handler as delete_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from scripts.local_api_server import _ROUTES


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
