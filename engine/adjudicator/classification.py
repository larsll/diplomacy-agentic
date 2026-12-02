"""Per-move intent classification and complexity (Issue #29, ADR 0010).

Classification and complexity are pure functions of the submitted orders' syntactic
shape and the unit placement in state — of *intent* and *coordination*, never of the
resolved outcome. They are computable before adjudication and are well-defined even
for orders whose effect is nullified (bounced moves, cut supports, disrupted convoys).

The classification vocabulary is exactly three values:

- ``"OFFENSIVE"`` — the order is part of moving a unit to a new location, either directly
  (``MOVE``, ``CONVOY_MOVE``) or as the enabler of that move (``CONVOY_TRANSPORT``,
  ``SUPPORT`` of a move).
- ``"DEFENSIVE"`` — the order is part of keeping a unit where it is: ``HOLD`` or
  ``SUPPORT`` of a hold.
- ``"UNKNOWN"``  — the order is malformed in a way that hides its target (e.g. a ``SUPPORT``
  with no ``source``, so we cannot tell what is being supported); we record that rather
  than guess.

The complexity vocabulary is exactly three values:

- ``"LOW"``    — one piece, no cross-power coordination (a lone ``MOVE`` or ``HOLD``).
- ``"MEDIUM"`` — exactly two pieces coordinated within a single power (a ``MOVE`` with one
  ``SUPPORT``, or a ``CONVOY_MOVE`` with one ``CONVOY_TRANSPORT``).
- ``"HIGH"``   — three or more pieces coordinated, *or* any cross-power collaboration (a
  unit supporting or convoying a foreign unit, or being supported/convoyed by one).

Classification reads one order in isolation; complexity is *relational* — it needs the
per-power order list to find which orders reference each other. Only the five movement-
phase order types are classifiable (per ADR 0010). Retreat and adjustment orders are out
of scope for the current model and are reported as ``UNKNOWN``.
"""

from collections.abc import Mapping, Sequence
from typing import Any

# Classification values (ADR 0010 record format).
OFFENSIVE = "OFFENSIVE"
DEFENSIVE = "DEFENSIVE"
UNKNOWN = "UNKNOWN"

# Complexity values (ADR 0010 record format).
LOW = "LOW"
MEDIUM = "MEDIUM"
HIGH = "HIGH"

# Movement-phase order types, by intent. A unit's own order type drives the classification:
#   - HOLD: the unit is ordered to stay in place -> defensive.
#   - MOVE / CONVOY_MOVE: the unit is ordered to change location -> offensive.
#   - CONVOY_TRANSPORT: enables a CONVOY_MOVE (a land unit crossing water) -> offensive,
#     because a convoy is by rule always tied to a move, never a hold.
#   - SUPPORT: intent depends on *what it supports*, see ``classify_order``.
_DEFENSIVE_ORDER_TYPES = frozenset({"HOLD"})
_OFFENSIVE_ORDER_TYPES = frozenset({"MOVE", "CONVOY_MOVE", "CONVOY_TRANSPORT"})

# Order types that reference another unit via their ``source`` field (the
# supported/convoyed unit's territory). These form the edges of the coordination
# graph used by :func:`complexity_for_orders`.
_RELATIONAL_ORDER_TYPES = frozenset({"SUPPORT", "CONVOY_TRANSPORT"})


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


def _canonical_territory(name: str | None) -> str | None:
    """Fold a single-coast fleet node ("Brest Coast") onto its territory name ("Brest").

    The engine accepts either spelling for a fleet (#115), so the same legal pair must grade
    the same however it is written.
    """
    if name is None:
        return None
    return name[: -len(" Coast")] if name.endswith(" Coast") else name


def _territory_owner_map(state: Mapping[str, Any]) -> dict[str, str]:
    """Map each territory to the power of the unit currently stationed there.

    Used for cross-power detection in complexity: a ``SUPPORT``/``CONVOY_TRANSPORT``
    whose actor's power differs from the owner of its ``source`` territory is
    collaborating across powers. A territory with no unit maps to ``""`` so that
    an edge pointing at it never looks cross-power.
    """
    owner: dict[str, str] = {}
    for unit in state.get("units") or []:
        location = _canonical_territory(unit.get("location"))
        if location:
            owner[location] = unit.get("power", "")
    return owner


def complexity_for_orders(
    orders: Sequence[Mapping[str, Any]],
    powers: Sequence[str] | None = None,
    state: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return the complexity (LOW / MEDIUM / HIGH) of each order in ``orders``.

    Complexity is a relational property of the coordination group an order
    belongs to, so it needs the full list of orders that can reference each
    other — call it with *all* movement orders for the phase (every power's
    list concatenated, ``powers`` the matching per-order power) to grade
    cross-power edges correctly, or with one power's list (``powers`` the
    repeated power name) when only that power's submissions are available.
    ``state`` supplies ``units`` (power + location) for cross-power detection
    when ``powers`` is not given; pass both for a fully grounded grading.

    The coordination graph has one node per order and an edge from a
    ``SUPPORT`` or ``CONVOY_TRANSPORT`` to the order whose ``location`` equals
    the former's ``source`` (the supported/convoyed unit's territory). Each
    connected component is graded by the number of *pieces* it involves and
    the powers it spans. A piece is a distinct territory that appears as any
    member's ``location`` (the unit acting) or ``source`` (the unit being
    supported/convoyed) — counting pieces this way keeps a support of a
    *default* hold at two pieces even though only the support was actually
    submitted. An order's power is its ``powers[i]`` (when given) or the owner
    of its ``location`` / ``source`` from ``state["units"]``; cross-power
    means a component spans more than one such power.

    - 1 piece, one power          -> LOW
    - 2 pieces, one power         -> MEDIUM
    - 3+ pieces, or 2+ powers     -> HIGH
    """
    n = len(orders)
    if n == 0:
        return []
    if powers is None:
        powers = ["" for _ in range(n)]

    # Union-find over order indices.
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    # location -> list of order indices sitting there (the actable units).
    location_to_orders: dict[str, list[int]] = {}
    for i, order in enumerate(orders):
        location = _canonical_territory(order.get("location"))
        if location is not None:
            location_to_orders.setdefault(location, []).append(i)

    # Edges: a relational order's source points at the unit it supports/convoyed.
    for i, order in enumerate(orders):
        if order.get("type") not in _RELATIONAL_ORDER_TYPES:
            continue
        source = _canonical_territory(order.get("source"))
        if source is None:
            continue
        for j in location_to_orders.get(source, ()):
            if i != j:
                union(i, j)

    components: dict[int, list[int]] = {}
    for i in range(n):
        components.setdefault(find(i), []).append(i)

    owner = _territory_owner_map(state) if state is not None else {}

    def _order_powers(i: int) -> set[str]:
        p: set[str] = set()
        if powers[i]:
            p.add(powers[i])
        territories = [_canonical_territory(orders[i].get("location"))]
        if orders[i].get("type") in _RELATIONAL_ORDER_TYPES:
            territories.append(_canonical_territory(orders[i].get("source")))
        for territory in territories:
            if territory is None:
                continue
            power = owner.get(territory)
            if power is not None:
                p.add(power)
        return p

    result = [LOW] * n
    for indices in components.values():
        pieces: set[str] = set()
        powers_set: set[str] = set()
        for i in indices:
            location = _canonical_territory(orders[i].get("location"))
            if location is not None:
                pieces.add(location)
            if orders[i].get("type") in _RELATIONAL_ORDER_TYPES:
                source = _canonical_territory(orders[i].get("source"))
                if source is not None:
                    pieces.add(source)
            powers_set |= _order_powers(i)
        if len(pieces) >= 3 or len(powers_set) > 1:
            grade = HIGH
        elif len(pieces) == 2:
            grade = MEDIUM
        else:
            grade = LOW
        for i in indices:
            result[i] = grade
    return result
