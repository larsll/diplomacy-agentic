"""Power/unit name lookup tables shared across the adjudicator package."""

from pydip.player.unit import UnitTypes

STANDARD_POWERS = (
    "AUSTRIA",
    "ENGLAND",
    "FRANCE",
    "GERMANY",
    "ITALY",
    "RUSSIA",
    "TURKEY",
)

_POWER_TO_PYDIP = {power: power.title() for power in STANDARD_POWERS}
_POWER_FROM_PYDIP = {name: power for power, name in _POWER_TO_PYDIP.items()}
_UNIT_TO_PYDIP = {"ARMY": UnitTypes.TROOP, "FLEET": UnitTypes.FLEET}
_UNIT_FROM_PYDIP = {unit_type: name for name, unit_type in _UNIT_TO_PYDIP.items()}


class InvalidGameStateError(ValueError):
    """Raised when serialized game state cannot be reconstructed."""


class IllegalOrderError(ValueError):
    """Raised when an order is malformed or illegal in the current state."""
