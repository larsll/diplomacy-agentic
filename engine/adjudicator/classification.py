"""Per-move intent classification (Issue #29, ADR 0010).

Classification is a pure function of a single submitted order's syntactic shape — of *intent*,
never of the resolved outcome. It is computable before adjudication and is well-defined even for
orders whose effect is nullified (bounced moves, cut supports, disrupted convoys).

The vocabulary is exactly three values:

- ``"OFFENSIVE"`` — the order is part of moving a unit to a new location, either directly
  (``MOVE``, ``CONVOY_MOVE``) or as the enabler of that move (``CONVOY_TRANSPORT``,
  ``SUPPORT`` of a move).
- ``"DEFENSIVE"`` — the order is part of keeping a unit where it is: ``HOLD`` or
  ``SUPPORT`` of a hold.
- ``"UNKNOWN"``  — the order is malformed in a way that hides its target (e.g. a ``SUPPORT``
  with no ``source``, so we cannot tell what is being supported); we record that rather
  than guess.

Only the five movement-phase order types are classifiable (per ADR 0010). Retreat and adjustment
orders are out of scope for the current classification model and are reported as ``UNKNOWN``.
"""

from collections.abc import Mapping
from typing import Any

OFFENSIVE = "OFFENSIVE"
DEFENSIVE = "DEFENSIVE"
UNKNOWN = "UNKNOWN"

# Movement-phase order types, by intent. A unit's own order type drives the classification:
#   - HOLD: the unit is ordered to stay in place -> defensive.
#   - MOVE / CONVOY_MOVE: the unit is ordered to change location -> offensive.
#   - CONVOY_TRANSPORT: enables a CONVOY_MOVE (a land unit crossing water) -> offensive,
#     because a convoy is by rule always tied to a move, never a hold.
#   - SUPPORT: intent depends on *what it supports*, see ``classify_order``.
_DEFENSIVE_ORDER_TYPES = frozenset({"HOLD"})
_OFFENSIVE_ORDER_TYPES = frozenset({"MOVE", "CONVOY_MOVE", "CONVOY_TRANSPORT"})


def classify_order(order: Mapping[str, Any]) -> str:
    """Return the intent classification for one submitted movement order.

    Rules (ADR 0010):

    - ``HOLD`` is DEFENSIVE — the acting unit stays in place.
    - ``MOVE``, ``CONVOY_MOVE``, and ``CONVOY_TRANSPORT`` are OFFENSIVE — they move
      (or enable the move of) a unit to a new location.
    - ``SUPPORT`` is OFFENSIVE iff it supports the supported unit's *move* (its
      ``destination`` differs from the supported unit's current location, ``source``),
      DEFENSIVE iff it supports that unit *holding*: either ``destination`` equals
      ``source``, or ``destination`` is omitted entirely — in Diplomacy a
      destination-less support is a hold-support, so its intent is still decidable.
      Only a SUPPORT with no ``source`` is UNKNOWN: without the supported unit's
      location we cannot tell what is being supported.
    - Any other or malformed order (missing ``type``; a retreat/adjustment order
      passed in) is UNKNOWN.
    """
    order_type = order.get("type")
    if order_type is None:
        return UNKNOWN
    if order_type in _OFFENSIVE_ORDER_TYPES:
        return OFFENSIVE
    if order_type in _DEFENSIVE_ORDER_TYPES:
        return DEFENSIVE
    if order_type == "SUPPORT":
        source = order.get("source")
        if source is None:
            # We cannot tell *what* is being supported.
            return UNKNOWN
        destination = order.get("destination")
        if destination is None:
            # A support with no destination supports the unit to hold.
            return DEFENSIVE
        # A support is offensive iff it points at the supported unit's move destination,
        # which is anywhere other than the unit's current location.
        return DEFENSIVE if destination == source else OFFENSIVE
    return UNKNOWN
