"""Tests for group-based authorization across API handlers (issue 118).

The matrix under test:

* ``GameCreators`` may call every route.
* ``GameViewers`` may call read-only routes but not create/abort/delete.
* A user in both groups behaves as a creator.
* A user in neither group is denied every route.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import boto3
import pytest
from moto import mock_aws

from api import authz
from api.abort_game import lambda_handler as abort_game
from api.create_game import lambda_handler as create_game
from api.delete_game import lambda_handler as delete_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from config.game_config import merge_game_config

_CLAIMS: dict[str, dict[str, Any]] = {
    "creator": {"sub": "user-1", "cognito:groups": ["GameCreators"]},
    "viewer": {"sub": "user-1", "cognito:groups": ["GameViewers"]},
    "both": {"sub": "user-1", "cognito:groups": ["GameCreators", "GameViewers"]},
    "none": {"sub": "user-1", "cognito:groups": ["unrelated-group"]},
    "no_groups": {"sub": "user-1"},
}


def _event(role: str, path: dict[str, Any] | None = None) -> dict[str, Any]:
    base: dict[str, Any] = {"requestContext": {"authorizer": {"claims": _CLAIMS[role]}}}
    if path is not None:
        base["pathParameters"] = path
    return base


@mock_aws
def test_read_routes_are_open_to_creator_and_viewer_but_not_unaffiliated(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    dynamodb.create_table(
        TableName="games",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "recordType", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "ByCreatedAt",
                "KeySchema": [
                    {"AttributeName": "recordType", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    dynamodb.create_table(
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
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", "arn:aws:states:eu-central-1:1111:stateMachine:stub")
    monkeypatch.setenv(
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME", "/ai-diplomacy/dev/default-game-config"
    )
    boto3.client("ssm", region_name="eu-central-1").put_parameter(
        Name="/ai-diplomacy/dev/default-game-config",
        Value=json.dumps(merge_game_config()),
        Type="String",
    )

    for role in ("creator", "viewer", "both"):
        assert get_config(_event(role), None)["statusCode"] == 200
        assert list_games(_event(role), None)["statusCode"] == 200
        # get_game/get_frames need a real game id but the authz check fires first;
        # a 403 is a sign the guard rejected, any other status means we got past it.
        assert get_game(_event(role, {"gameId": "x"}), None)["statusCode"] in (200, 404)
        assert get_frames(_event(role, {"gameId": "x"}), None)["statusCode"] in (200, 404)

    for role in ("none", "no_groups"):
        assert get_config(_event(role), None)["statusCode"] == 403
        assert list_games(_event(role), None)["statusCode"] == 403
        assert get_game(_event(role, {"gameId": "x"}), None)["statusCode"] == 403
        assert get_frames(_event(role, {"gameId": "x"}), None)["statusCode"] == 403


@mock_aws
def test_create_abort_delete_are_restricted_to_creators(monkeypatch: Any) -> None:
    # Seed a stopped, owner-deletable game so the 403/403/403 paths hit *before*
    # the ownership/status checks fire.
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    dynamodb.create_table(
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
    dynamodb.create_table(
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
    dynamodb.Table("games").put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "recordType": "GAME",
            "status": "COMPLETED",
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv(
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME", "/ai-diplomacy/dev/default-game-config"
    )
    monkeypatch.setenv(
        "STATE_MACHINE_ARN", "arn:aws:states:eu-central-1:111111111111:stateMachine:stub"
    )

    for role in ("viewer", "none", "no_groups"):
        # create_game should 403 before it ever touches the games table.
        assert create_game(_event(role), None)["statusCode"] == 403
        # abort/delete should 403 before status/ownership checks run.
        assert abort_game(_event(role, {"gameId": "abc"}), None)["statusCode"] == 403
        assert delete_game(_event(role, {"gameId": "abc"}), None)["statusCode"] == 403

    # A creator's abort is *not* denied (409 because the game is already COMPLETED);
    # a creator's delete succeeds (their own stopped game).
    assert abort_game(_event("creator", {"gameId": "abc"}), None)["statusCode"] == 409
    assert delete_game(_event("creator", {"gameId": "abc"}), None)["statusCode"] == 200


def _claims_event(claims: object) -> dict[str, Any]:
    return {"requestContext": {"authorizer": {"claims": claims}}}


@pytest.mark.parametrize(
    ("event", "role"),
    [
        (_claims_event({"cognito:groups": ["GameCreators"]}), authz.CREATOR),
        (_claims_event({"cognito:groups": ["GameViewers"]}), authz.VIEWER),
        (_claims_event({"cognito:groups": ["GameViewers", "GameCreators"]}), authz.CREATOR),
        # API Gateway can flatten a multi-group claim into one string.
        (_claims_event({"cognito:groups": "GameCreators"}), authz.CREATOR),
        (_claims_event({"cognito:groups": "GameViewers,GameCreators"}), authz.CREATOR),
        (_claims_event({"cognito:groups": "GameViewers, GameCreators"}), authz.CREATOR),
        (_claims_event({"cognito:groups": "GameViewers, other"}), authz.VIEWER),
        (_claims_event({"cognito:groups": ["gamecreators"]}), authz.NONE),
        (_claims_event({"cognito:groups": "NotGameCreators"}), authz.NONE),
        (_claims_event({"cognito:groups": []}), authz.NONE),
        (_claims_event({"cognito:groups": ""}), authz.NONE),
        (_claims_event({"cognito:groups": None}), authz.NONE),
        (_claims_event({}), authz.NONE),
        (_claims_event("not-a-mapping"), authz.NONE),
        ({"requestContext": {"authorizer": None}}, authz.NONE),
        ({"requestContext": {}}, authz.NONE),
        ({}, authz.NONE),
    ],
)
def test_role_is_derived_from_the_cognito_group_claim(event: dict[str, Any], role: str) -> None:
    assert authz.user_role(event) == role


@pytest.mark.parametrize(
    ("role", "allowed", "permitted"),
    [
        (authz.CREATOR, {authz.CREATOR}, True),
        (authz.VIEWER, {authz.CREATOR}, False),
        (authz.NONE, {authz.CREATOR}, False),
        (authz.CREATOR, {authz.CREATOR, authz.VIEWER}, True),
        (authz.VIEWER, {authz.CREATOR, authz.VIEWER}, True),
        (authz.NONE, {authz.CREATOR, authz.VIEWER}, False),
    ],
)
def test_require_role_permits_only_the_allowed_roles(
    role: str, allowed: set[str], permitted: bool
) -> None:
    groups = {
        authz.CREATOR: ["GameCreators"],
        authz.VIEWER: ["GameViewers"],
        authz.NONE: [],
    }[role]

    denied = authz.require_role(_claims_event({"cognito:groups": groups}), allowed)

    assert (denied is None) is permitted
    if denied is not None:
        assert denied["statusCode"] == 403
