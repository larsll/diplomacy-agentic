"""Fixtures that give each test a fresh AWS Emulator with the application created in it."""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import boto3
import pytest

from tests.emulator.app import REGION, Deploy, EmulatedApp
from tests.emulator.assembly import ACCOUNT_ID, CloudAssembly
from tests.emulator.emulator import EmulatorProcess, find_emulator_binary

_REPO_ROOT = Path(__file__).resolve().parents[2]
_NAMESPACE = "emulator"
_SETUP_HINT = "Run `make test.emulator`, which installs the emulator and synthesizes the app."


def _unavailable(reason: str) -> None:
    # `make test.emulator` sets AWS_EMULATOR_REQUIRED so a missing prerequisite fails loudly there
    # instead of reporting a green, fully skipped run.
    if os.environ.get("AWS_EMULATOR_REQUIRED") == "1":
        pytest.fail(f"{reason} {_SETUP_HINT}", pytrace=False)
    pytest.skip(f"{reason} {_SETUP_HINT}")


@pytest.fixture(scope="session")
def emulator_binary() -> Path:
    binary = find_emulator_binary()
    if binary is None:
        _unavailable("AWS Emulator not found (set AWS_EMULATOR_BIN or put it on PATH).")
    assert binary is not None
    return binary


@pytest.fixture(scope="session")
def assembly() -> CloudAssembly:
    cdk_out = Path(os.environ.get("AWS_EMULATOR_CDK_OUT") or _REPO_ROOT / ".emulator" / "cdk.out")
    try:
        return CloudAssembly(cdk_out, _NAMESPACE)
    except FileNotFoundError as error:
        _unavailable(f"{error}.")
        raise


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    report = yield
    setattr(item, f"report_{report.when}", report)
    return report


@pytest.fixture
def emulator(
    emulator_binary: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[EmulatorProcess]:
    """A fresh emulator, with this process's AWS SDK pointed at it and nowhere else."""
    with EmulatorProcess(emulator_binary) as process:
        assert process.endpoint is not None
        # Drop every real credential, profile and role source so nothing can reach AWS.
        for name in list(os.environ):
            if name.startswith("AWS_"):
                monkeypatch.delenv(name)
        for name, value in process.endpoint.sdk_environment(REGION).items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
        account = boto3.client("sts").get_caller_identity()["Account"]
        assert account == ACCOUNT_ID, f"SDK is not talking to the emulator (account {account})"
        yield process
        report = getattr(request.node, "report_call", None)
        if report is not None and report.failed:
            print(f"--- AWS Emulator log (tail) ---\n{process.recent_log()}")


@pytest.fixture
def deploy(emulator: EmulatorProcess, assembly: CloudAssembly) -> Deploy:
    """Create the application in this test's emulator, with scripted agent turns."""

    def _deploy(scenario: Mapping[str, Any] | None = None) -> EmulatedApp:
        return EmulatedApp(assembly, scenario).deploy()

    return _deploy
