"""Shared CORS response headers for Lambda-proxy API handlers.

API Gateway only adds CORS headers itself to the auto-generated OPTIONS preflight response and to
Gateway Responses (auth failures); a Lambda-proxy integration passes each handler's own response
straight through, so every handler must add `Access-Control-Allow-Origin` itself or successful
(and handler-raised error) responses get silently blocked by the browser.
"""

from __future__ import annotations

import os
from typing import Any


def cors_headers(event: dict[str, Any]) -> dict[str, str]:
    """Echo the request's Origin header back if it's on the deployment's allowed-origins list."""
    allowed_origins = os.environ.get("ALLOWED_ORIGINS", "").split(",")
    request_headers = event.get("headers") or {}
    origin = request_headers.get("origin") or request_headers.get("Origin")
    headers = {"content-type": "application/json"}
    if origin and origin in allowed_origins:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
    return headers
