"""Field-name guidance for rejected submit_orders calls.

Some models (observed: Kimi K2.6 on Ollama Cloud, game f40003d1) do not see the nested order
schema and guess field names (`order`, `unit`, `from`, `to`). A rejection that names one missing
field leaves them guessing again, so when the raw orders use unknown or missing fields, the
feedback also states the full expected shape. Legality stays with the engine; this only adds
text to an error the engine already returned.
"""

from collections.abc import Mapping
from typing import Any, Literal

OrderStage = Literal["ORDERS", "RETREATS", "BUILDS"]

_REQUIRED = ("type", "location")

_FIELDS: dict[OrderStage, tuple[dict[str, str], str]] = {
    "ORDERS": (
        {
            "type": "one of HOLD, MOVE, CONVOY_MOVE, SUPPORT, CONVOY_TRANSPORT",
            "location": "the territory the ordered unit occupies now",
            "destination": (
                "the target territory; required for MOVE, CONVOY_MOVE, SUPPORT, CONVOY_TRANSPORT"
            ),
            "source": (
                "the territory of the supported or convoyed unit; required for SUPPORT and "
                "CONVOY_TRANSPORT"
            ),
        },
        '{"type": "MOVE", "location": "<territory of your unit>", '
        '"destination": "<adjacent territory>"}',
    ),
    "RETREATS": (
        {
            "type": "RETREAT or DISBAND",
            "location": "the territory of the dislodged unit",
            "destination": "the territory to retreat into; required for RETREAT",
        },
        '{"type": "RETREAT", "location": "<territory of your dislodged unit>", '
        '"destination": "<territory to retreat into>"}',
    ),
    "BUILDS": (
        {
            "type": "BUILD or DISBAND",
            "location": "the home supply center to build in, or the unit to disband",
            "unitType": "ARMY or FLEET; required for BUILD",
        },
        '{"type": "BUILD", "location": "<free home supply center>", "unitType": "ARMY"}',
    ),
}


def order_shape_hint(stage: OrderStage, orders: Any) -> str | None:
    """Describe the expected order fields if any raw order uses unknown or missing ones."""
    fields, example = _FIELDS[stage]
    if not isinstance(orders, list):
        problems = ["'orders' must be an array of order objects."]
    else:
        problems = _field_problems(orders, fields)
    if not problems:
        return None
    described = ", ".join(f"'{name}' ({meaning})" for name, meaning in fields.items())
    return (
        f"{' '.join(problems)} Each order must be an object using only these fields: "
        f"{described}. Example: {example}."
    )


def _field_problems(orders: list[Any], fields: Mapping[str, str]) -> list[str]:
    grouped: dict[tuple[tuple[str, ...], tuple[str, ...]], list[int]] = {}
    for index, order in enumerate(orders):
        if not isinstance(order, Mapping):
            grouped.setdefault((("<not an object>",), ()), []).append(index)
            continue
        unknown = tuple(sorted(str(key) for key in order if key not in fields))
        missing = tuple(name for name in _REQUIRED if order.get(name) in (None, ""))
        if unknown or missing:
            grouped.setdefault((unknown, missing), []).append(index)
    problems = []
    for (unknown, missing), indices in grouped.items():
        subject = ", ".join(f"orders[{index}]" for index in indices)
        if unknown == ("<not an object>",):
            problems.append(f"{subject} must be an object.")
            continue
        parts = []
        if unknown:
            parts.append("uses unknown field(s) " + ", ".join(f"'{key}'" for key in unknown))
        if missing:
            parts.append("is missing " + ", ".join(f"'{name}'" for name in missing))
        problems.append(f"{subject} {' and '.join(parts)}.")
    return problems


def with_order_shape_hint(error_detail: str, stage: OrderStage, orders: Any) -> str:
    """Append the field-name guidance to an engine rejection when it applies."""
    hint = order_shape_hint(stage, orders)
    return f"{error_detail} {hint}" if hint else error_detail
