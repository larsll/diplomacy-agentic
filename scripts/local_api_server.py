"""Serve the api/ Lambda handlers locally over plain HTTP, bypassing Cognito and API Gateway.

Resolves the `Games`/`Frames` table names, the default-config SSM parameter, and the game state
machine ARN from the deployed `Data`/`Orchestration` stacks for `--stage`, then dispatches HTTP
requests directly to the same `lambda_handler` functions API Gateway would invoke, injecting a
fixed fake `sub` claim in place of a real Cognito authorizer. Talks to the real deployed DynamoDB
tables/state machine — only the Cognito/API Gateway/CloudFront layer is skipped, so `Data`,
`Engine`, `Agent`, and `Orchestration` must already be deployed for `--stage`.

Usage: PYTHONPATH=lib python -m scripts.local_api_server --stage dev

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)

Then point the SPA's `VITE_API_BASE_URL` at http://localhost:8000 and leave `VITE_COGNITO_CLIENT_ID`
unset (see `web/README.md`) so it skips the Hosted UI redirect entirely.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from api.abort_game import lambda_handler as abort_game
from api.create_game import lambda_handler as create_game
from api.delete_game import lambda_handler as delete_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from scripts.run_smoke_game import _physical_resource_id

_LOCAL_USER_SUB = "local-dev-user"

_ROUTES: list[tuple[str, re.Pattern[str], Any]] = [
    ("GET", re.compile(r"^/config$"), get_config),
    ("POST", re.compile(r"^/games$"), create_game),
    ("GET", re.compile(r"^/games$"), list_games),
    ("GET", re.compile(r"^/games/(?P<gameId>[^/]+)$"), get_game),
    ("GET", re.compile(r"^/games/(?P<gameId>[^/]+)/frames$"), get_frames),
    ("POST", re.compile(r"^/games/(?P<gameId>[^/]+)/abort$"), abort_game),
    ("DELETE", re.compile(r"^/games/(?P<gameId>[^/]+)$"), delete_game),
]


def _resolve_environment(stage: str, region: str) -> dict[str, str]:
    data_stack = f"AiDiplomacy-Data-{stage}"
    orchestration_stack = f"AiDiplomacy-Orchestration-{stage}"
    return {
        "GAMES_TABLE_NAME": _physical_resource_id(
            data_stack, "Games", "AWS::DynamoDB::Table", region
        ),
        "FRAMES_TABLE_NAME": _physical_resource_id(
            data_stack, "Frames", "AWS::DynamoDB::Table", region
        ),
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME": _physical_resource_id(
            data_stack, "DefaultGameConfig", "AWS::SSM::Parameter", region
        ),
        "STATE_MACHINE_ARN": _physical_resource_id(
            orchestration_stack, "GameStateMachine", "AWS::StepFunctions::StateMachine", region
        ),
    }


def _make_handler(environment: dict[str, str]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _dispatch(self, method: str) -> None:
            os.environ.update(environment)
            path = urlsplit(self.path).path
            query = parse_qs(urlsplit(self.path).query)
            for route_method, pattern, handler in _ROUTES:
                match = pattern.match(path)
                if route_method != method or not match:
                    continue
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode() if length else None
                event = {
                    "httpMethod": method,
                    "pathParameters": match.groupdict() or None,
                    "queryStringParameters": {key: values[0] for key, values in query.items()}
                    or None,
                    "body": body,
                    # The local dev user is treated as a creator so every route (including
                    # game creation, abort, and delete) is reachable without real Cognito.
                    "requestContext": {
                        "authorizer": {
                            "claims": {
                                "sub": _LOCAL_USER_SUB,
                                "cognito:groups": ["GameCreators"],
                            }
                        }
                    },
                }
                response = handler(event, None)
                self.send_response(response["statusCode"])
                self._write_cors_headers()
                for key, value in response.get("headers", {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write((response.get("body") or "").encode())
                return
            self.send_response(404)
            self._write_cors_headers()
            self.end_headers()

        def _write_cors_headers(self) -> None:
            origin = self.headers.get("Origin", "*")
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "content-type,authorization")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")

        def do_OPTIONS(self) -> None:  # noqa: N802 (http.server naming convention)
            self.send_response(204)
            self._write_cors_headers()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

        def log_message(self, format_str: str, *args: Any) -> None:
            print(f"{self.address_string()} - {format_str % args}", file=sys.stderr)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev", choices=["dev", "demo"])
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    environment = _resolve_environment(args.stage, args.region)
    server = ThreadingHTTPServer(("localhost", args.port), _make_handler(environment))
    print(f"Serving api/ handlers on http://localhost:{args.port} against stage '{args.stage}'.")
    print("No Cognito/API Gateway involved — requests are unauthenticated.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
