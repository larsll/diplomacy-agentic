"""Opaque pagination cursors that wrap a DynamoDB ``LastEvaluatedKey``."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any, cast


class InvalidCursorError(ValueError):
    """Raised when a client-supplied cursor is not a key this endpoint issued."""


def encode_cursor(key: Mapping[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def decode_cursor(cursor: str, *, key_attributes: frozenset[str]) -> dict[str, str]:
    """Decode a cursor, requiring exactly the key attributes of the queried table or index."""
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (binascii.Error, UnicodeError, ValueError) as error:
        raise InvalidCursorError("Invalid cursor") from error
    if (
        not isinstance(key, dict)
        or set(key) != key_attributes
        or not all(isinstance(value, str) for value in key.values())
    ):
        raise InvalidCursorError("Invalid cursor")
    return cast(dict[str, str], key)
