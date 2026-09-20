import json

import pytest
from protocol import SCHEMA_VERSION, parse_request, response_json


def test_parse_request_requires_plain_string_prompt() -> None:
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "turn-1",
            "prompt": "Submit orders.",
            "role": "FRANCE",
            "stage": "ORDERS",
        }
    )

    assert request.prompt == "Submit orders."

    with pytest.raises(ValueError, match="non-empty strings"):
        parse_request({"schemaVersion": SCHEMA_VERSION, "prompt": [{"toolUse": {}}]})


def test_response_json_uses_the_runtime_contract() -> None:
    response = json.loads(
        response_json(
            tool_calls=[{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
            text_output="",
            model_invocations=[],
        )
    )

    assert response == {
        "schemaVersion": SCHEMA_VERSION,
        "toolCalls": [{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
        "textOutput": "",
        "modelInvocations": [],
    }
