"""Server-side group-based authorization for the API (issue 118).

Cognito authenticates every request (User Pool authorizer in front of API
Gateway) but does *not* authorize. Group membership is carried in the id
token's ``cognito:groups`` claim, which API Gateway passes through into
``event["requestContext"]["authorizer"]["claims"]``. Each Lambda handler calls
:func:`require_role` for its route's required role and gets back either ``None``
(continue) or a ready-to-return 403 response (bail immediately).

Permission matrix (see ``docs/architecture/api-and-web.md``):

===========================  ===========  ===========  ===========  ==========
Route                        GameCreators GameViewers  neither group
===========================  ===========  ===========  ===========  ==========
``GET /config``              read         read         403
``GET /games``               read         read         403
``GET /games/{id}``          read         read         403
``GET /games/{id}/frames``   read         read         403
``POST /games``              create       403          403
``POST /games/{id}/abort``   create       403          403
``DELETE /games/{id}``       create       403          403
===========================  ===========  ===========  ===========  ==========

A user in both groups is treated as a creator. A user authenticated but
assigned to neither supported group is denied application access entirely —
no route is reachable for them.
"""

from __future__ import annotations

import json
from typing import Any

from api.cors import cors_headers

GAME_CREATORS = "GameCreators"
GAME_VIEWERS = "GameViewers"

# A creator is anyone who holds the creator group (regardless of whether they
# also hold the viewer group).
CREATOR = "creator"
# A viewer is anyone who holds only the viewer group (no creator group).
VIEWER = "viewer"
# Authenticated but assigned to neither supported group.
NONE = "none"


def _groups(event: dict[str, Any]) -> list[str]:
    raw = (event.get("requestContext", {}).get("authorizer", {}) or {}).get("claims", {})
    raw = raw.get("cognito:groups") if isinstance(raw, dict) else None
    if isinstance(raw, list):
        return [str(g) for g in raw]
    if isinstance(raw, str):
        return [g.strip() for g in raw.split(",") if g.strip()]
    return []


def user_role(event: dict[str, Any]) -> str:
    """Derive the caller's role from the Cognito group claim on the event."""
    groups = _groups(event)
    if GAME_CREATORS in groups:
        return CREATOR
    if GAME_VIEWERS in groups:
        return VIEWER
    return NONE


def require_role(
    event: dict[str, Any],
    allowed: set[str],
) -> dict[str, Any] | None:
    """Return ``None`` if the caller's role is in ``allowed``, else a 403 response.

    Handlers invoke this at the top of ``lambda_handler`` and bail with the
    returned response when it is not ``None``:

        denied = require_role(event, {authz.CREATOR})
        if denied is not None:
            return denied
    """
    role = user_role(event)
    if role in allowed:
        return None
    return {
        "statusCode": 403,
        "headers": cors_headers(event),
        "body": json.dumps(
            {
                "message": (
                    "Access denied: your Cognito group assignment does not permit this operation."
                )
            }
        ),
    }
