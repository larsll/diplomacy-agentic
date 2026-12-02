import json
from typing import Any

import boto3
from moto import mock_aws

from orchestration.frame_writer import _with_infra_failure_usage, lambda_handler


@mock_aws
def test_frame_writer_persists_structured_board_state(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = dynamodb.create_table(
        TableName="frames",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    games_table = dynamodb.create_table(
        TableName="games",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    lambda_handler(
        {
            "gameId": "game-123",
            "frame": {
                "type": "BOARD_STATE",
                "phase": "1901-SPRING-MOVEMENT",
                "timestamp": "2026-08-26T00:00:00Z",
                "payload": {"units": [{"power": "FRANCE", "location": "Paris"}]},
            },
        },
        None,
    )

    item = frames_table.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00001"})["Item"]
    counter = games_table.get_item(Key={"PK": "GAME#game-123", "SK": "SEQ"})["Item"]
    assert item["type"] == "BOARD_STATE"
    assert item["payload"]["units"][0]["power"] == "FRANCE"
    assert counter["nextFrameSequence"] == 1


@mock_aws
def test_frame_writer_persists_multiple_frames_in_sequence(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = dynamodb.create_table(
        TableName="frames",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    games_table = dynamodb.create_table(
        TableName="games",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    lambda_handler(
        {
            "gameId": "game-123",
            "frames": [
                {
                    "type": "RESOLUTION",
                    "phase": "1901-SPRING-MOVEMENT",
                    "timestamp": "2026-08-26T00:00:00Z",
                    "payload": {"dislodged": []},
                },
                {
                    "type": "BOARD_STATE",
                    "phase": "1901-FALL-MOVEMENT",
                    "timestamp": "2026-08-26T00:00:01Z",
                    "payload": {"units": [{"power": "FRANCE", "location": "Paris"}]},
                },
            ],
        },
        None,
    )

    resolution = frames_table.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00001"})["Item"]
    board_state = frames_table.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00002"})["Item"]
    counter = games_table.get_item(Key={"PK": "GAME#game-123", "SK": "SEQ"})["Item"]
    assert resolution["type"] == "RESOLUTION"
    assert board_state["type"] == "BOARD_STATE"
    assert counter["nextFrameSequence"] == 2


def _catch_frame() -> dict[str, Any]:
    return {
        "type": "DEGRADED_EVENT",
        "phase": "1902-SPRING-MOVEMENT",
        "timestamp": "2026-08-26T00:00:00Z",
        "payload": {"power": "GERMANY", "reason": "TIMEOUT", "fallback": "HOLD"},
    }


def test_infra_failure_after_exhausted_throttling_retries_counts_every_attempt() -> None:
    frame = _with_infra_failure_usage(
        _catch_frame(),
        {
            "infraFailure": {
                "errorType": "BedrockThrottlingError",
                "modelId": "model-a",
                "retryAttempts": 4,
            }
        },
    )

    assert frame["payload"]["tokenUsage"] == {
        "modelCallCount": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "failedCallCount": 5,
        "modelId": "model-a",
    }
    assert frame["payload"]["reason"] == "TIMEOUT"


def test_infra_failure_usage_carries_the_provider_with_the_model() -> None:
    frame = _with_infra_failure_usage(
        _catch_frame(),
        {
            "infraFailure": {
                "errorType": "BedrockThrottlingError",
                "modelId": "shared-model",
                "provider": "ollama-cloud",
                "retryAttempts": 0,
            }
        },
    )

    usage = frame["payload"]["tokenUsage"]
    assert (usage["provider"], usage["modelId"]) == ("ollama-cloud", "shared-model")


def test_infra_failure_of_another_kind_counts_one_failed_attempt_without_model() -> None:
    frame = _with_infra_failure_usage(
        _catch_frame(),
        {"infraFailure": {"errorType": "States.Timeout", "retryAttempts": 4}},
    )

    assert frame["payload"]["tokenUsage"]["failedCallCount"] == 1
    assert "modelId" not in frame["payload"]["tokenUsage"]


def test_infra_failure_detail_explains_the_error_and_keeps_the_raw_cause() -> None:
    def detail(error_type: str, cause: str | None) -> str:
        frame = _catch_frame()
        if cause is not None:
            frame["payload"]["detail"] = cause
        return str(
            _with_infra_failure_usage(
                frame, {"infraFailure": {"errorType": error_type, "retryAttempts": 4}}
            )["payload"]["detail"]
        )

    assert (
        detail("BedrockThrottlingError", "slow") == "Model stayed throttled after 4 retries: slow"
    )
    assert detail("States.Timeout", None) == "Turn exceeded the Step Functions task timeout"
    assert detail("Sandbox.Timedout", "x") == "Turn exceeded the Lambda timeout: x"
    assert detail("KeyError", "boom") == (
        "Turn failed before it could record a result (KeyError): boom"
    )
    assert detail("ModelDeadlineError", "The model did not answer within the 15s call limit.") == (
        "Model call limit was reached on all 5 attempts: "
        "The model did not answer within the 15s call limit."
    )


def test_catch_frame_is_a_timeout_only_for_a_deadline_or_throttling_error() -> None:
    def reason(error_type: str) -> str:
        frame = _catch_frame()
        frame["payload"]["reason"] = "TIMEOUT"
        out = _with_infra_failure_usage(frame, {"infraFailure": {"errorType": error_type}})
        return str(out["payload"]["reason"])

    for timeout in ("BedrockThrottlingError", "ModelDeadlineError", "States.Timeout"):
        assert reason(timeout) == "TIMEOUT"
    assert reason("Sandbox.Timedout") == "TIMEOUT"
    assert reason("Lambda.TooManyRequestsException") == "UNEXPECTED_ERROR"
    assert reason("KeyError") == "UNEXPECTED_ERROR"


def test_infra_failure_detail_names_a_lambda_429() -> None:
    out = _with_infra_failure_usage(
        _catch_frame(), {"infraFailure": {"errorType": "Lambda.TooManyRequestsException"}}
    )

    assert str(out["payload"]["detail"]).startswith("Lambda was out of concurrent capacity (429)")


def test_infra_failure_detail_drops_the_lambda_stack_trace() -> None:
    blob = json.dumps(
        {
            "errorMessage": "Model was temporarily unavailable inside the Runtime",
            "errorType": "BedrockThrottlingError",
            "requestId": "da710a45",
            "stackTrace": [' File "client.py", line 189, in _invoke_attempt\n raise ...'],
        }
    )
    frame = _catch_frame()
    frame["payload"]["detail"] = blob

    result = _with_infra_failure_usage(
        frame, {"infraFailure": {"errorType": "BedrockThrottlingError", "retryAttempts": 4}}
    )

    assert result["payload"]["detail"] == (
        "Model stayed throttled after 4 retries: "
        "Model was temporarily unavailable inside the Runtime"
    )


def test_infra_failure_after_exhausted_deadline_retries_counts_every_attempt() -> None:
    frame = _with_infra_failure_usage(
        _catch_frame(),
        {"infraFailure": {"errorType": "ModelDeadlineError", "retryAttempts": 4}},
    )

    assert frame["payload"]["tokenUsage"]["failedCallCount"] == 5


def test_frames_without_infra_failure_or_with_usage_are_unchanged() -> None:
    plain = _catch_frame()
    assert _with_infra_failure_usage(plain, {}) is plain

    measured = _catch_frame()
    measured["payload"]["tokenUsage"] = {"modelCallCount": 1}
    assert _with_infra_failure_usage(measured, {"infraFailure": {"errorType": "x"}}) is measured


@mock_aws
def test_frame_writer_persists_catch_frame_token_usage(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    key_schema = [
        {"AttributeName": "PK", "KeyType": "HASH"},
        {"AttributeName": "SK", "KeyType": "RANGE"},
    ]
    attributes = [
        {"AttributeName": "PK", "AttributeType": "S"},
        {"AttributeName": "SK", "AttributeType": "S"},
    ]
    frames_table = dynamodb.create_table(
        TableName="frames",
        KeySchema=key_schema,
        AttributeDefinitions=attributes,
        BillingMode="PAY_PER_REQUEST",
    )
    dynamodb.create_table(
        TableName="games",
        KeySchema=key_schema,
        AttributeDefinitions=attributes,
        BillingMode="PAY_PER_REQUEST",
    )
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    lambda_handler(
        {
            "gameId": "game-123",
            "frame": _catch_frame(),
            "infraFailure": {
                "errorType": "BedrockThrottlingError",
                "modelId": "model-a",
                "retryAttempts": 4,
            },
        },
        None,
    )

    item = frames_table.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00001"})["Item"]
    assert item["payload"]["tokenUsage"]["failedCallCount"] == 5
    assert item["payload"]["tokenUsage"]["modelId"] == "model-a"
