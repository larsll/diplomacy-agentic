from unittest.mock import Mock

import pytest


@pytest.fixture(autouse=True)
def throttling_sleep(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Skip the in-process throttling backoff; the mock records each requested delay."""
    sleep = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.time.sleep", sleep)
    return sleep


@pytest.fixture(autouse=True)
def no_recorded_diary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep negotiation and builds tests off DynamoDB; tests that need a diary override this."""
    monkeypatch.setattr(
        "agents.harness_bridge.negotiation.diary_recorded", Mock(return_value=False)
    )
    monkeypatch.setattr("agents.harness_bridge.builds.diary_recorded", Mock(return_value=False))
