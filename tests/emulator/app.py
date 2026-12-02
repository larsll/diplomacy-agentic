"""Create the AI Diplomacy application in AWS Emulator from the synthesized cloud assembly.

What runs is what CDK synthesized: the Data stack's tables and default-config parameter, one IAM
role per Lambda and for the state machine carrying the template's own policies, every
Orchestration Lambda with its template handler, runtime, timeout and environment, and the game
state machine's definition. Two substitutions are unavoidable:

- the Engine Lambda is a container image, which the emulator cannot run, so its build context is
  repackaged as the equivalent ``python3.14`` zip (``engine/`` plus the vendored ``pydip``);
- the agent turn Lambdas (``agents.harness_bridge.*``) need AgentCore Runtime, which the emulator
  does not implement, so they run ``tests/emulator/turn_stub.py`` under the same handler names.

A scenario's ``startingBoard`` additionally swaps the Engine's ``initialize`` result (see
``engine_seed.py``) so tests can start from a position next to a game-ending state.

API handlers run in this process with the environment the Api stack gives them.
"""

from __future__ import annotations

import functools
import importlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest import mock

import boto3
from boto3.dynamodb.conditions import Key

from api.create_game import start_game
from tests.emulator.assembly import ACCOUNT_ID, CloudAssembly, PhysicalResource, Resolver, Stack

REGION = "eu-central-1"
STUB_HANDLER_MODULE = "agents.harness_bridge"
_TURN_STUB_SOURCE = Path(__file__).with_name("turn_stub.py")
_ENGINE_SEED_SOURCE = Path(__file__).with_name("engine_seed.py")
# Scenario keys the turn stub never sees: the board travels inside the engine's zip instead.
_ENGINE_SCENARIO_KEYS = ("startingBoard",)
_POLL_SECONDS = 0.1
_READY_TIMEOUT_SECONDS = 60
_EXECUTION_TIMEOUT_SECONDS = 180


@dataclass
class GameRun:
    """One game started through the API and run to the end of its execution."""

    game_id: str
    create_response: dict[str, Any]
    execution: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    frames: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return str(self.execution["status"])

    def states_entered(self) -> list[str]:
        return [
            event["stateEnteredEventDetails"]["name"]
            for event in self.history
            if event["type"].endswith("StateEntered")
        ]

    def frames_of(self, frame_type: str) -> list[dict[str, Any]]:
        return [frame for frame in self.frames if frame["type"] == frame_type]


# What the `deploy` fixture returns: create the application with an optional turn scenario.
Deploy = Callable[..., "EmulatedApp"]


class EmulatedApp:
    """The application's resources in one emulator, plus helpers to play a game on them."""

    def __init__(self, assembly: CloudAssembly, scenario: Mapping[str, Any] | None = None) -> None:
        self.assembly = assembly
        self.resolver = Resolver(assembly, REGION)
        self.scenario = dict(scenario or {})
        self.state_machine_arn = ""
        self.tables: dict[str, str] = {}

    # ---- creation -------------------------------------------------------------------------

    def deploy(self) -> EmulatedApp:
        data = self.assembly.stack("Data")
        self._create_tables(data)
        self._create_parameters(data)
        self._register_agent_runtimes(self.assembly.stack("Agent"))
        self._register_web_distributions(self.assembly.stack("Web"))
        compute = [self.assembly.stack("Engine"), self.assembly.stack("Orchestration")]
        for stack in compute:
            self._register_names(stack)
        for stack in compute:
            self._create_roles(stack)
        for stack in compute:
            self._create_functions(stack)
        self._create_state_machine(self.assembly.stack("Orchestration"))
        return self

    def _create_tables(self, stack: Stack) -> None:
        client = boto3.client("dynamodb")
        for logical_id, resource in stack.resources_of_type("AWS::DynamoDB::Table"):
            properties = self.resolver.resolve(stack, resource["Properties"])
            request: dict[str, Any] = {
                "TableName": logical_id,
                "KeySchema": properties["KeySchema"],
                "AttributeDefinitions": properties["AttributeDefinitions"],
                "BillingMode": properties.get("BillingMode", "PAY_PER_REQUEST"),
            }
            if properties.get("GlobalSecondaryIndexes"):
                request["GlobalSecondaryIndexes"] = properties["GlobalSecondaryIndexes"]
            arn = client.create_table(**request)["TableDescription"]["TableArn"]
            self.resolver.register(stack, logical_id, PhysicalResource(logical_id, {"Arn": arn}))
            # Keyed by the construct id (`Games`, `Frames`) without CDK's hash suffix.
            self.tables[resource["Metadata"]["aws:cdk:path"].split("/")[-2]] = logical_id
        for logical_id, _ in stack.resources_of_type("AWS::DynamoDB::Table"):
            _wait_until(
                functools.partial(_table_active, client, logical_id),
                f"table {logical_id} to become ACTIVE",
            )

    def _create_parameters(self, stack: Stack) -> None:
        client = boto3.client("ssm")
        for logical_id, resource in stack.resources_of_type("AWS::SSM::Parameter"):
            properties = self.resolver.resolve(stack, resource["Properties"])
            name = properties.get("Name") or f"/{stack.name}/{logical_id}"
            client.put_parameter(Name=name, Type=properties["Type"], Value=properties["Value"])
            self.resolver.register(stack, logical_id, PhysicalResource(name))

    def _register_agent_runtimes(self, stack: Stack) -> None:
        # Only their ARNs are referenced (as state machine payload values and IAM resources); the
        # stubbed turn Lambdas never invoke them.
        for logical_id, _ in stack.resources_of_type("AWS::BedrockAgentCore::Runtime"):
            arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT_ID}:runtime/{logical_id}"
            self.resolver.register(
                stack, logical_id, PhysicalResource(arn, {"AgentRuntimeArn": arn})
            )

    def _register_web_distributions(self, stack: Stack) -> None:
        # The SPA's CloudFront domain only feeds the API's CORS origins (ALLOWED_ORIGINS).
        for logical_id, _ in stack.resources_of_type("AWS::CloudFront::Distribution"):
            domain = f"{logical_id.lower()}.cloudfront.invalid"
            self.resolver.register(
                stack, logical_id, PhysicalResource(logical_id, {"DomainName": domain})
            )

    def _register_names(self, stack: Stack) -> None:
        # Names and ARNs are deterministic, so registering them first lets role policies refer to
        # functions and functions to roles without a creation-order cycle.
        for logical_id, _ in stack.resources_of_type("AWS::IAM::Role"):
            arn = f"arn:aws:iam::{ACCOUNT_ID}:role/{logical_id}"
            self.resolver.register(stack, logical_id, PhysicalResource(logical_id, {"Arn": arn}))
        for logical_id, _ in stack.resources_of_type("AWS::Lambda::Function"):
            arn = f"arn:aws:lambda:{REGION}:{ACCOUNT_ID}:function:{logical_id}"
            self.resolver.register(stack, logical_id, PhysicalResource(logical_id, {"Arn": arn}))

    def _create_roles(self, stack: Stack) -> None:
        # ManagedPolicyArns are not attached: the only one in use, AWSLambdaBasicExecutionRole,
        # grants CloudWatch Logs access, which nothing here exercises.
        iam = boto3.client("iam")
        for logical_id, resource in stack.resources_of_type("AWS::IAM::Role"):
            trust = self.resolver.resolve(stack, resource["Properties"]["AssumeRolePolicyDocument"])
            iam.create_role(RoleName=logical_id, AssumeRolePolicyDocument=json.dumps(trust))
        for logical_id, resource in stack.resources_of_type("AWS::IAM::Policy"):
            properties = resource["Properties"]
            document = self.resolver.resolve(stack, properties["PolicyDocument"])
            for role in self.resolver.resolve(stack, properties.get("Roles", [])):
                iam.put_role_policy(
                    RoleName=role, PolicyName=logical_id, PolicyDocument=json.dumps(document)
                )

    def _create_functions(self, stack: Stack) -> None:
        client = boto3.client("lambda")
        created: list[str] = []
        for logical_id, resource in stack.resources_of_type("AWS::Lambda::Function"):
            properties = resource["Properties"]
            runtime, handler, code = self._function_code(stack, properties)
            environment = dict(
                self.resolver.resolve(stack, properties.get("Environment", {})).get("Variables", {})
            )
            if handler.startswith(f"{STUB_HANDLER_MODULE}."):
                turn_scenario = {
                    key: value
                    for key, value in self.scenario.items()
                    if key not in _ENGINE_SCENARIO_KEYS
                }
                environment["EMULATOR_TURN_SCENARIO"] = json.dumps(turn_scenario)
            client.create_function(
                FunctionName=logical_id,
                Runtime=runtime,
                Handler=handler,
                Role=self.resolver.resolve(stack, properties["Role"]),
                Code={"ZipFile": code},
                Timeout=int(properties.get("Timeout", 3)),
                MemorySize=int(properties.get("MemorySize", 128)),
                Environment={"Variables": environment},
            )
            created.append(logical_id)
        for name in created:
            _wait_until(
                functools.partial(_function_active, client, name),
                f"function {name} to become Active",
            )

    def _function_code(self, stack: Stack, properties: Mapping[str, Any]) -> tuple[str, str, bytes]:
        if properties.get("PackageType") == "Image":
            return _engine_zip(stack.image_asset(properties["Code"]), self.scenario)
        handler = str(properties["Handler"])
        asset = stack.file_asset(properties["Code"])
        if handler.startswith(f"{STUB_HANDLER_MODULE}."):
            code = _zip(
                [(asset / "orchestration", "orchestration")],
                {
                    "agents/__init__.py": "",
                    "agents/harness_bridge.py": _TURN_STUB_SOURCE.read_text(),
                },
            )
        else:
            code = _zip([(asset, "")])
        return str(properties["Runtime"]), handler, code

    def _create_state_machine(self, stack: Stack) -> None:
        ((logical_id, resource),) = stack.resources_of_type("AWS::StepFunctions::StateMachine")
        properties = resource["Properties"]
        definition = self.resolver.resolve(stack, properties["DefinitionString"])
        client = boto3.client("stepfunctions")
        validation = client.validate_state_machine_definition(
            definition=definition, type="STANDARD"
        )
        if validation["result"] != "OK":
            raise AssertionError(f"Invalid state machine definition: {validation['diagnostics']}")
        self.state_machine_arn = client.create_state_machine(
            name=properties.get("StateMachineName", logical_id),
            definition=definition,
            roleArn=self.resolver.resolve(stack, properties["RoleArn"]),
        )["stateMachineArn"]
        self.resolver.register(stack, logical_id, PhysicalResource(self.state_machine_arn))

    # ---- playing --------------------------------------------------------------------------

    def call_api(self, handler: str, event: Mapping[str, Any]) -> dict[str, Any]:
        """Invoke an Api stack handler in-process with the environment that stack gives it."""
        api = self.assembly.stack("Api")
        functions = {
            resource["Properties"].get("Handler"): resource["Properties"]
            for _, resource in api.resources_of_type("AWS::Lambda::Function")
        }
        variables = self.resolver.resolve(api, functions[handler].get("Environment", {}))
        module_name, function_name = handler.rsplit(".", 1)
        function: Callable[[Mapping[str, Any], Any], dict[str, Any]] = getattr(
            importlib.import_module(module_name), function_name
        )
        with mock.patch.dict(os.environ, variables.get("Variables", {})):
            return function(event, None)

    def play(self, config: Mapping[str, Any] | None = None) -> GameRun:
        """Create a game through ``POST /games`` and wait for its execution to stop."""
        return self.finish(self.start(config))

    def start(self, config: Mapping[str, Any] | None = None) -> GameRun:
        """Create a game through ``POST /games`` and return while its execution runs."""
        response = self.call_api(
            "api.create_game.lambda_handler",
            api_event(body=dict(config or {}), groups="GameCreators"),
        )
        if response["statusCode"] != 201:
            raise AssertionError(f"create_game failed: {response}")
        game_id = json.loads(response["body"])["gameId"]
        return GameRun(game_id=game_id, create_response=response)

    def wait_for_frame(self, run: GameRun, frame_type: str) -> None:
        """Block until the running game has written a frame of this type."""

        def written() -> bool:
            self.refresh(run)
            return bool(run.frames_of(frame_type))

        _wait_until(written, f"a {frame_type} frame of game {run.game_id}")

    def play_without_api(self, resolved_config: Mapping[str, Any]) -> GameRun:
        """Start a game the way ``scripts/run_smoke_game.py`` does (no HTTP API) and wait for it."""
        game_id = str(uuid.uuid4())
        start_game(
            games_table=boto3.resource("dynamodb").Table(self.tables["Games"]),
            stepfunctions=boto3.client("stepfunctions"),
            state_machine_arn=self.state_machine_arn,
            game_id=game_id,
            resolved_config=resolved_config,
            created_by="smoke-script",
        )
        return self.finish(GameRun(game_id=game_id, create_response={}))

    def finish(self, run: GameRun) -> GameRun:
        """Wait for the game's execution to stop and load its history, frames and META item."""
        execution_arn = self.state_machine_arn.replace(":stateMachine:", ":execution:")
        execution_arn = f"{execution_arn}:{run.game_id}"
        client = boto3.client("stepfunctions")
        _wait_until(
            lambda: client.describe_execution(executionArn=execution_arn)["status"] != "RUNNING",
            f"execution {run.game_id} to stop",
            timeout=_EXECUTION_TIMEOUT_SECONDS,
        )
        run.execution = client.describe_execution(executionArn=execution_arn)
        run.history = list(_history(client, execution_arn))
        self.refresh(run)
        return run

    def refresh(self, run: GameRun) -> None:
        """Reload a game's frames and META item from DynamoDB."""
        dynamodb = boto3.resource("dynamodb")
        key = f"GAME#{run.game_id}"
        run.frames = list(_query(dynamodb.Table(self.tables["Frames"]), Key("PK").eq(key)))
        run.meta = (
            dynamodb.Table(self.tables["Games"]).get_item(Key={"PK": key, "SK": "META"}).get("Item")
            or {}
        )


def api_event(
    *,
    groups: str,
    body: Mapping[str, Any] | None = None,
    path_parameters: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """An API Gateway proxy event as the Cognito authorizer passes it to the handlers."""
    return {
        "body": json.dumps(body) if body is not None else None,
        "headers": {},
        "pathParameters": dict(path_parameters or {}),
        "requestContext": {
            "authorizer": {"claims": {"sub": "emulator-test-user", "cognito:groups": groups}}
        },
    }


def _engine_zip(context: Path, scenario: Mapping[str, Any]) -> tuple[str, str, bytes]:
    """The engine's container image as a zip: the same files its Dockerfile installs."""
    dockerfile = (context / "Dockerfile").read_text()
    base = re.search(r"^FROM public\.ecr\.aws/lambda/python:(\d+\.\d+)", dockerfile, re.M)
    command = re.search(r'^CMD \["([^"]+)"\]', dockerfile, re.M)
    if base is None or command is None:
        raise AssertionError("engine/Dockerfile no longer matches the emulator's repackaging")
    files = {
        "engine/__init__.py": (context / "__init__.py").read_text(),
        "engine/map_render.py": (context / "map_render.py").read_text(),
    }
    handler = command.group(1)
    if "startingBoard" in scenario:
        files["emulator_engine_seed.py"] = _ENGINE_SEED_SOURCE.read_text()
        files["emulator_start_board.json"] = json.dumps(scenario["startingBoard"])
        handler = "emulator_engine_seed.lambda_handler"
    code = _zip(
        [
            (context / "adjudicator", "engine/adjudicator"),
            (context / "vendor/pydip/pydip", "pydip"),
        ],
        files,
    )
    return f"python{base.group(1)}", handler, code


def _zip(trees: list[tuple[Path, str]], files: Mapping[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for source, prefix in trees:
            for path in sorted(source.rglob("*")):
                relative = path.relative_to(source)
                if path.is_dir() or "__pycache__" in relative.parts or path.suffix == ".pyc":
                    continue
                if {"tests", "test"} & set(relative.parts[:-1]):
                    continue
                archive.write(path, f"{prefix}/{relative}" if prefix else str(relative))
        for name, content in (files or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _history(client: Any, execution_arn: str) -> Iterator[dict[str, Any]]:
    request: dict[str, Any] = {"executionArn": execution_arn, "maxResults": 1000}
    while True:
        page = client.get_execution_history(**request)
        yield from page["events"]
        if "nextToken" not in page:
            return
        request["nextToken"] = page["nextToken"]


def _query(table: Any, condition: Any) -> Iterator[dict[str, Any]]:
    request: dict[str, Any] = {"KeyConditionExpression": condition, "ConsistentRead": True}
    while True:
        page = table.query(**request)
        yield from page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return
        request["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _table_active(client: Any, name: str) -> bool:
    return bool(client.describe_table(TableName=name)["Table"]["TableStatus"] == "ACTIVE")


def _function_active(client: Any, name: str) -> bool:
    return bool(client.get_function_configuration(FunctionName=name)["State"] == "Active")


def _wait_until(
    predicate: Callable[[], bool], what: str, timeout: float = _READY_TIMEOUT_SECONDS
) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError(f"Timed out waiting for {what}")
        time.sleep(_POLL_SECONDS)
