import pytest


@pytest.fixture(autouse=True)
def deployed_default_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "global.anthropic.claude-sonnet-5")
