import pytest

from engine.adjudicator import initialize_standard_game
from engine.map_render import render_dynamic_state, render_static_map


def test_render_static_map_is_stable_and_complete() -> None:
    rendered = render_static_map()

    assert rendered.splitlines()[0] == (
        "Adriatic Sea: Albania Coast, Apulia Coast, Ionian Sea, Trieste Coast, Venice Coast"
    )
    assert "Burgundy: Belgium, Gascony, Marseilles, Munich, Paris, Picardy, Ruhr" in rendered
    assert "St. Petersburg South Coast: Finland Coast, Gulf of Bothnia, Livonia Coast" in rendered
    assert rendered is render_static_map()


def test_render_dynamic_state_snapshot() -> None:
    state = {
        "map": "standard",
        "phase": "1901-SPRING-RETREAT",
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Burgundy"},
            {"power": "GERMANY", "type": "ARMY", "location": "Ruhr"},
        ],
        "supplyCenters": {"FRANCE": ["Paris"], "GERMANY": ["Berlin", "Munich"]},
        "dislodged": [
            {
                "power": "FRANCE",
                "type": "ARMY",
                "location": "Burgundy",
                "retreatOptions": ["Paris", "Gascony"],
            }
        ],
    }

    assert (
        render_dynamic_state(state)
        == """Phase: 1901-SPRING-RETREAT
Units:
AUSTRIA: None
ENGLAND: None
FRANCE: None
GERMANY: A Burgundy, A Ruhr
ITALY: None
RUSSIA: None
TURKEY: None
Supply centers:
AUSTRIA: None
ENGLAND: None
FRANCE: Paris
GERMANY: Berlin, Munich
ITALY: None
RUSSIA: None
TURKEY: None
Dislodged:
FRANCE: A Burgundy -> Gascony, Paris"""
    )


def test_render_initial_state_has_no_dislodgements() -> None:
    rendered = render_dynamic_state(initialize_standard_game())

    assert "ENGLAND: A Liverpool, F Edinburgh Coast, F London Coast" in rendered
    assert rendered.endswith("Dislodged:\nNone")


def test_render_rejects_unknown_map() -> None:
    with pytest.raises(ValueError, match="standard"):
        render_static_map("variant")
