from scripts.game_complexity_report import MoveRow, extract_complex_moves, format_table

_PHASE = "1901-SPRING-MOVEMENT"


def _resolution(*records: dict) -> dict:
    return {"type": "RESOLUTION", "phase": _PHASE, "payload": list(records)}


def _board(*units: tuple[str, str, str]) -> dict:
    return {
        "type": "BOARD_STATE",
        "phase": _PHASE,
        "payload": {
            "units": [{"power": p, "type": t, "location": loc} for p, t, loc in units],
        },
    }


def test_extract_keeps_only_medium_and_high_moves() -> None:
    frames = [
        _board(("FRANCE", "ARMY", "Paris"), ("GERMANY", "ARMY", "Kiel")),
        _resolution(
            {
                "type": "MOVE",
                "location": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "attributedTo": "AGENT",
                "complexity": "MEDIUM",
            },
            {
                "type": "MOVE",
                "location": "Kiel",
                "destination": "Holland",
                "power": "GERMANY",
                "attributedTo": "AGENT",
                "complexity": "LOW",
            },
            {
                "type": "HOLD",
                "location": "Munich",
                "power": "GERMANY",
                "attributedTo": "SYSTEM_DEFAULT",
                "complexity": "LOW",
            },
        ),
    ]

    rows, ungraded = extract_complex_moves(frames)

    assert rows == [
        MoveRow(_PHASE, "FRANCE", "ARMY", "Paris", "MOVE", "", "Burgundy", "MEDIUM"),
    ]
    assert ungraded == 0


def test_extract_reads_unit_type_from_preceding_board_state() -> None:
    frames = [
        _board(("ITALY", "FLEET", "Naples")),
        _resolution(
            {
                "type": "MOVE",
                "location": "Naples",
                "destination": "Ionian Sea",
                "power": "ITALY",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
        ),
        _board(("ITALY", "FLEET", "Ionian Sea")),
        {
            "type": "RESOLUTION",
            "phase": "1901-FALL-MOVEMENT",
            "payload": [
                {
                    "type": "HOLD",
                    "location": "Ionian Sea",
                    "power": "ITALY",
                    "source": "AGENT",
                    "complexity": "HIGH",
                },
            ],
        },
    ]

    rows, _ = extract_complex_moves(frames)

    assert [row.unit_type for row in rows] == ["FLEET", "FLEET"]


def test_extract_marks_unknown_unit_type_as_unknown() -> None:
    frames = [
        _resolution(
            {
                "type": "MOVE",
                "location": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
        ),
    ]

    rows, _ = extract_complex_moves(frames)

    assert rows[0].unit_type == "?"


def test_extract_prefers_engine_stamped_unit_type_over_board() -> None:
    frames = [
        _resolution(
            {
                "type": "MOVE",
                "location": "Helgoland Bight",
                "destination": "Holland",
                "unitType": "FLEET",
                "power": "GERMANY",
                "attributedTo": "AGENT",
                "complexity": "MEDIUM",
            },
        ),
    ]

    rows, _ = extract_complex_moves(frames)

    assert rows[0].unit_type == "FLEET"


def test_extract_ignores_unchecked_unit_type_on_legacy_record() -> None:
    # Before the engine stamped unitType, any value was copied verbatim from the agent.
    frames = [
        _board(("GERMANY", "ARMY", "Belgium")),
        _resolution(
            {
                "type": "MOVE",
                "location": "Belgium",
                "destination": "Holland",
                "unitType": "FLEET",
                "power": "GERMANY",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
        ),
    ]

    rows, _ = extract_complex_moves(frames)

    assert rows[0].unit_type == "ARMY"


def test_extract_recovers_support_source_from_clobbered_record() -> None:
    frames = [
        _resolution(
            {
                "type": "MOVE",
                "location": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
            {
                "type": "SUPPORT",
                "location": "Marseilles",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
        )
    ]

    rows, _ = extract_complex_moves(frames)

    support = rows[1]
    assert (support.unit_location, support.order_type) == ("Marseilles", "SUPPORT")
    assert (support.source, support.destination) == ("Paris", "Burgundy")


def test_extract_uses_stored_support_source_directly() -> None:
    frames = [
        _resolution(
            {
                "type": "SUPPORT",
                "location": "Marseilles",
                "source": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "complexity": "MEDIUM",
            },
        )
    ]

    rows, _ = extract_complex_moves(frames)

    assert (rows[0].source, rows[0].destination) == ("Paris", "Burgundy")


def test_extract_renders_support_of_hold_with_destination_equal_to_source() -> None:
    frames = [
        _resolution(
            {
                "type": "SUPPORT",
                "location": "Munich",
                "source": "Munich",
                "destination": "Munich",
                "power": "GERMANY",
                "complexity": "MEDIUM",
            },
        )
    ]

    rows, _ = extract_complex_moves(frames)

    assert (rows[0].source, rows[0].destination) == ("Munich", "Munich")


def test_extract_marks_ambiguous_support_source_as_unknown() -> None:
    frames = [
        _resolution(
            {
                "type": "MOVE",
                "location": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
            {
                "type": "MOVE",
                "location": "Munich",
                "destination": "Burgundy",
                "power": "GERMANY",
                "source": "AGENT",
                "complexity": "MEDIUM",
            },
            {
                "type": "SUPPORT",
                "location": "Marseilles",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
                "complexity": "HIGH",
            },
        )
    ]

    rows, _ = extract_complex_moves(frames)

    assert rows[-1].source == "?"


def test_extract_counts_movement_records_missing_complexity() -> None:
    frames = [
        _resolution(
            {
                "type": "MOVE",
                "location": "Paris",
                "destination": "Burgundy",
                "power": "FRANCE",
                "source": "AGENT",
            },
            {
                "type": "RETREAT",
                "location": "Vienna",
                "destination": "Galicia",
                "power": "AUSTRIA",
                "source": "AGENT",
                "classification": "UNKNOWN",
            },
        )
    ]

    rows, ungraded = extract_complex_moves(frames)

    assert rows == []
    assert ungraded == 1


def test_extract_ignores_non_resolution_frames() -> None:
    frames = [
        {"type": "ORDER_SUBMITTED", "phase": _PHASE, "payload": {"power": "FRANCE", "orders": []}},
        {"type": "BOARD_STATE", "phase": _PHASE, "payload": {"units": []}},
    ]

    assert extract_complex_moves(frames) == ([], 0)


def test_format_table_renders_markdown_with_expected_columns() -> None:
    rows = [MoveRow(_PHASE, "FRANCE", "ARMY", "Paris", "MOVE", "", "Burgundy", "MEDIUM")]

    table = format_table(rows)

    assert table.splitlines() == [
        "| Phase | Power | Unit type | Unit location | Order type | Source | Destination "
        "| Complexity |",
        "|---|---|---|---|---|---|---|---|",
        "| 1901-SPRING-MOVEMENT | FRANCE | ARMY | Paris | MOVE |  | Burgundy | MEDIUM |",
    ]
