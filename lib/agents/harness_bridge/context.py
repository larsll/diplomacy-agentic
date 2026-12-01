"""Prompt rendering: turn context text sent to the Harness for each phase."""

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

# Keys rendered by _render_game_state or deliberately omitted (phase is in the prompt header).
# adjustmentCounts is the last applied Winter adjustment (not pending); only the diary reads it.
_HANDLED_STATE_KEYS = {
    "map",
    "phase",
    "orderOutcomes",
    "earlierOrderOutcomes",
    "units",
    "supplyCenters",
    "dislodged",
    "adjustmentCounts",
}


def _render_game_state(state: Mapping[str, Any]) -> str:
    """Render the board as compact text; the phase and order outcomes are rendered separately."""
    lines: list[str] = []
    units: dict[str, list[str]] = {}
    for unit in state.get("units") or []:
        units.setdefault(unit["power"], []).append(f"{unit['type']} at {unit['location']}")
    if units:
        lines.append("Units:")
        lines += [f"  {power}: {', '.join(items)}" for power, items in sorted(units.items())]
    centers = state.get("supplyCenters") or {}
    if centers:
        lines.append("Supply centers:")
        lines += [
            f"  {power} ({len(names)}): {', '.join(names)}"
            for power, names in sorted(centers.items())
            if names
        ]
    dislodged = state.get("dislodged") or []
    if dislodged:
        lines.append("Dislodged units (must retreat or disband):")
        for unit in dislodged:
            options = ", ".join(unit.get("retreatOptions") or []) or "none"
            lines.append(
                f"  {unit['power']}: {unit['type']} at {unit['location']}, "
                f"retreat options: {options}"
            )
    # Keys the engine adds later are passed through rather than silently dropped.
    for key in sorted(set(state) - _HANDLED_STATE_KEYS):
        lines.append(f"{key}: {json.dumps(state[key], sort_keys=True, separators=(',', ':'))}")
    return "\n".join(lines)


def _phase_header(state: Mapping[str, Any], label: str) -> str:
    """Open a prompt with its game phase so the year window can date it without parsing state."""
    phase = state.get("phase")
    return f"{phase} {label}. " if phase else ""


_UNCHANGED_SINCE_DIARY = (
    "\n\nThe board and the previous phase's results are unchanged "
    "since the resolved game state in your latest diary prompt."
)


def _render_turn_context(event: Mapping[str, Any]) -> str:
    if event.get("phase") == "orders":
        return _render_orders_context(event)
    if event.get("phase") == "retreats":
        return _render_retreats_context(event)
    if event.get("phase") == "builds":
        return _render_builds_context(event)
    if event.get("phase") == "diary":
        return _render_diary_context(event)
    if event.get("phase") == "narrate":
        return _render_narrate_context(event)
    round_number = int(event.get("round", 1))
    game_phase = event["gameState"]["phase"]
    inbox = event.get("inbox", [])
    notice = "Negotiation is open; no orders have been executed."
    if round_number > 1:
        notice = (
            "Other powers are still negotiating. Any orders submitted earlier have not been "
            "executed. Continue negotiating using the received messages below."
        )
    messages = "\n".join(
        f"{message['from']} -> {message['to']}: {message['body']}" for message in inbox
    )
    if not messages:
        messages = "(none)"
    # The season narration is constant for the season and public (derived from board state only)
    # - show it once, in round 1, alongside the board state, so each power plans with the same
    # sportscaster recap a viewer just read. Resending it every round would only burn tokens.
    narration = event.get("narration")
    narration_block = (
        f"\n\nThe announcer's recap of the season that just ended (public - shared with every "
        f"power):\n{narration}"
        if narration
        else ""
    )
    # Board state doesn't change during negotiation (only adjudication changes it, which happens
    # after this phase ends) and the Harness's own session already has it from round 1 - resending
    # it every round only burns tokens. The same goes for round 1 itself when the power's diary
    # turn already showed this resolved state and its outcomes.
    if round_number > 1:
        board_state = ""
    elif event.get("diaryRecorded"):
        board_state = narration_block + _UNCHANGED_SINCE_DIARY
    else:
        board_state = (
            narration_block
            + _describe_state_outcomes(
                event["gameState"],
                include_earlier=not _follows_winter_adjustment(event["gameState"]),
            )
            + "\n\nCurrent authoritative game state:\n"
            + _render_game_state(event["gameState"])
        )
    # The engine hard-rejects a turn whose send_messages calls exceed this cap (the caller then
    # degrades it as MALFORMED_OUTPUT), so the model must know the limit up front - it was
    # previously only revealed after a turn was already discarded (issue #6).
    max_messages = event.get("config", {}).get("timing", {}).get("maxMessagesPerAgentPerRound")
    cap_note = (
        f"Hard limit: you may send at most {max_messages} message(s) in total this round, "
        "counted across all of your send_messages calls combined; a turn that exceeds this is "
        "discarded entirely, so stay within it.\n"
        if max_messages is not None
        else ""
    )
    return (
        f"{game_phase} Negotiation round {round_number}. {notice}\n"
        "Use send_messages for private or public press - you may include multiple messages in "
        "a single call. Call end_negotiation once you have nothing more to say this round - it "
        "only signals readiness and does not submit any orders. submit_orders is for the "
        "separate orders phase later; calling it now will not record or execute your orders, "
        "so you must still call submit_orders again once the orders phase begins.\n"
        + cap_note
        + "\nReceived messages:\n"
        + messages
        + board_state
    )


def _render_orders_context(event: Mapping[str, Any]) -> str:
    # The board and the previous phase's outcomes are already in this power's session history from
    # negotiation round 1 and the diary, and nothing changes them before orders.
    header = _phase_header(event["gameState"], "Orders")
    notice = (
        "Negotiation has ended. You must call submit_orders now with one order for every unit "
        "you control - calling end_negotiation or submit_orders during negotiation did not "
        "submit anything, this is a new, required call."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal order set for every unit you control."
        )
    inbox = event.get("inbox")
    inbox_context = ""
    if inbox is not None:
        messages = "\n".join(
            f"{message['from']} -> {message['to']}: {message['body']}" for message in inbox
        )
        inbox_context = (
            "\n\nMessages from the final negotiation round "
            "(private press addressed to you and public press):\n" + (messages or "(none)")
        )
    state = (
        "\n\nCurrent authoritative game state:\n" + _render_game_state(event["gameState"])
        if retry_reason
        else ""
    )
    return f"{header}{notice}{inbox_context}{state}"


def _render_retreats_context(event: Mapping[str, Any]) -> str:
    header = _phase_header(event["gameState"], "Retreats")
    notice = (
        "One or more of your units was dislodged. Call submit_orders now with exactly one "
        "RETREAT (with 'destination') or DISBAND order for each dislodged unit."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal retreat order for every dislodged unit you control."
        )
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return (
        f"{header}{notice}{outcomes}\n\nCurrent authoritative game state:\n"
        + _render_game_state(event["gameState"])
    )


def _describe_order_outcomes(
    order_outcomes: Iterable[Mapping[str, Any]] | None,
    earlier: Iterable[Mapping[str, Any]] | None = None,
) -> str:
    """Render per-order results as compact, authoritative text, oldest adjudication first.

    pydip resolves every order simultaneously; a unit that didn't move often bounced against
    another unit (including one of the same power's own) rather than failing due to a reporting
    error, so spell that out explicitly instead of leaving models to infer it from a state diff.
    """
    earlier = list(earlier or [])
    lines = [_describe_order_outcome(outcome) for outcome in [*earlier, *(order_outcomes or [])]]
    if not lines:
        return ""
    scope = "orders resolved since the last report" if earlier else "previous phase's orders"
    return f"\n\nResults of the {scope} (authoritative - do not second-guess):\n" + "\n".join(lines)


def _describe_state_outcomes(state: Mapping[str, Any], *, include_earlier: bool = True) -> str:
    """Render a state's order results, adding the season's earlier adjudications (e.g. movement
    before retreats) so no power misses them."""
    earlier = state.get("earlierOrderOutcomes") if include_earlier else None
    return _describe_order_outcomes(state.get("orderOutcomes"), earlier)


def _follows_winter_adjustment(state: Mapping[str, Any]) -> bool:
    """True when the state's next phase is Spring, i.e. Winter has just been adjudicated."""
    return bool(re.match(r"^\d+-SPRING", str(state.get("phase", ""))))


def _describe_order_outcome(outcome: Mapping[str, Any]) -> str:
    """One order as `POWER: UNIT at Location TYPE ... (result)`, naming the supported unit."""
    power = outcome.get("power")
    order_type = outcome.get("type")
    result = outcome.get("result")
    if order_type == "WAIVE":
        return f"  {power}: {outcome.get('count')} unused build(s) ({result})"
    unit = outcome.get("location")
    if outcome.get("unitType"):
        unit = f"{outcome['unitType']} at {unit}"
    source = outcome.get("source")
    destination = outcome.get("destination")
    if order_type == "SUPPORT" and source:
        moving = destination and destination != source
        order = f"SUPPORT {source} -> {destination}" if moving else f"SUPPORT {source} holding"
    elif order_type == "CONVOY_TRANSPORT" and source:
        order = f"CONVOY {source} -> {destination}"
    elif destination:
        order = f"{order_type} -> {destination}"
    else:
        order = str(order_type)
    default_note = (
        "; default applied, no valid order was received"
        if outcome.get("attributedTo") == "SYSTEM_DEFAULT"
        else ""
    )
    return f"  {power}: {unit} {order} ({result}{default_note})"


def _describe_build_location(location: Mapping[str, Any]) -> str:
    territory = location["territory"]
    fleet_coasts = location.get("fleet")
    if not fleet_coasts:
        return f"{territory} (ARMY only, location='{territory}')"
    if len(fleet_coasts) == 1:
        return (
            f"{territory} (ARMY at location='{territory}' or FLEET at location='{fleet_coasts[0]}')"
        )
    coasts = ", ".join(f"'{coast}'" for coast in fleet_coasts)
    return f"{territory} (ARMY at location='{territory}' or FLEET at one of: {coasts})"


def _render_builds_context(event: Mapping[str, Any]) -> str:
    header = _phase_header(event["gameState"], "Builds")
    required_count = event.get("requiredCount")
    if required_count is not None and int(required_count) > 0:
        available_locations = event.get("availableBuildLocations") or []
        if available_locations:
            locations_text = "; ".join(
                _describe_build_location(location) for location in available_locations
            )
            location_notice = (
                f"You can build at the following unoccupied home supply center(s): "
                f"{locations_text}. Any other location is illegal for a build this phase."
            )
        else:
            location_notice = (
                "All of your home supply centers are currently occupied, so you cannot "
                "build this phase."
            )
        notice = (
            f"It is your winter adjustment phase. You may BUILD up to {required_count} new "
            f"unit(s). {location_notice} Call submit_orders with your BUILD orders (each needs "
            "'unitType' and 'location'), or an empty order list to forfeit some or all of "
            "your builds."
        )
    elif required_count is not None and int(required_count) < 0:
        notice = (
            f"It is your winter adjustment phase. You must DISBAND {abs(int(required_count))} "
            "unit(s). Call submit_orders with that many DISBAND orders (each needs 'location')."
        )
    else:
        notice = (
            "It is your winter adjustment phase. Call submit_orders now with BUILD (with "
            "'unitType' and 'location') or DISBAND orders for the required number of units."
        )
    retry_reason = event.get("retryReason")
    if isinstance(retry_reason, str) and event.get("retryErrorType") == "ConfirmBuildForfeiture":
        notice = retry_reason
    elif isinstance(retry_reason, str):
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal set of build/disband orders."
        )
    # The Winter diary already showed these results and this board; resend them only on a retry.
    if event.get("diaryRecorded") and not retry_reason:
        return f"{header}{notice}{_UNCHANGED_SINCE_DIARY}"
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return (
        f"{header}{notice}{outcomes}\n\nCurrent authoritative game state:\n"
        + _render_game_state(event["gameState"])
    )


def _render_diary_context(event: Mapping[str, Any]) -> str:
    header = _phase_header(event["gameState"], "Diary")
    # After Winter, the Fall results were already in the Fall diary.
    outcomes = _describe_state_outcomes(
        event["gameState"], include_earlier=not _follows_winter_adjustment(event["gameState"])
    )
    # The diary runs right after a phase resolves, so gameState.phase is the phase that comes next:
    # FALL after Spring movement, WINTER-ADJUSTMENT after Fall movement, SPRING after Winter.
    match = re.match(r"^\d+-(SPRING|FALL|WINTER)", str(event["gameState"].get("phase", "")))
    season: str | None = match.group(1) if match else None
    resolved, upcoming = (
        _DIARY_PHASE_TEXT.get(
            season,
            ("The movement phase has resolved.", "Before the next round of negotiation begins"),
        )
        if season is not None
        else ("The movement phase has resolved.", "Before the next round of negotiation begins")
    )
    adjustment = _describe_adjustment_result(event) if season == "SPRING" else ""
    return (
        f"{header}{resolved} {upcoming}, call diary_entry to privately record what happened and "
        f"your plan for next steps. This is never seen by other powers.{adjustment}{outcomes}\n\n"
        "Resolved game state:\n" + _render_game_state(event["gameState"])
    )


_DIARY_PHASE_TEXT = {
    "FALL": (
        "Spring movement (and any retreats) has resolved.",
        "Before Fall negotiation begins",
    ),
    "WINTER": (
        "Fall movement (and any retreats) has resolved.",
        "Before the Winter adjustment (where you build or disband to match your supply centers; "
        "there is no negotiation first)",
    ),
    "SPRING": (
        "The Winter adjustment has resolved.",
        "Before Spring negotiation begins",
    ),
}


def _describe_adjustment_result(event: Mapping[str, Any]) -> str:
    """Spell out, for the reading power only, what the Winter adjustment did (or did not) do.

    A power whose unit count already matched its supply-center count is never polled, so it has
    no order outcome at all - without this note it would get no personal feedback.
    """
    state = event["gameState"]
    power = event.get("power")
    required_count = (state.get("adjustmentCounts") or {}).get(power)
    if required_count is None:
        return ""
    own = [outcome for outcome in state.get("orderOutcomes") or [] if outcome.get("power") == power]
    if required_count == 0:
        units = sum(1 for unit in state.get("units") or [] if unit.get("power") == power)
        centers = len((state.get("supplyCenters") or {}).get(power, []))
        return (
            f"\n\nYour Winter adjustment: none needed - your {units} unit(s) matched your "
            f"{centers} supply center(s), so you neither built nor disbanded."
        )
    if required_count < 0:
        disbands = [outcome for outcome in own if outcome.get("type") == "DISBAND"]
        by_system = [o for o in disbands if o.get("attributedTo") == "SYSTEM_DEFAULT"]
        note = (
            f"\n\nYour Winter adjustment: you held more units than supply centers and had to "
            f"disband {abs(required_count)}; {len(disbands) - len(by_system)} disband "
            "order(s) were applied."
        )
        if by_system:
            locations = ", ".join(str(outcome.get("location")) for outcome in by_system)
            note += (
                f" You did not disband enough units, so {len(by_system)} more were disbanded "
                f"for you in alphabetical order: {locations}."
            )
        return note
    built = sum(
        1
        for outcome in own
        if outcome.get("type") == "BUILD" and outcome.get("result") == "succeeded"
    )
    note = f"\n\nYour Winter adjustment: you were owed {required_count} build(s) and built {built}."
    waive = next((outcome for outcome in own if outcome.get("type") == "WAIVE"), None)
    if waive is None:
        return note
    if waive.get("attributedTo") == "SYSTEM_DEFAULT":
        reason = (
            f" {waive.get('count')} build(s) could not be used: every home supply center was "
            "occupied or lost. Vacate a home center during Fall movement to be able to build "
            "next Winter."
        )
    else:
        # A rejected sheet looks the same as a chosen forfeit here, so do not claim it was chosen.
        reason = f" {waive.get('count')} build(s) went unused."
    return (
        note
        + reason
        + " Builds are never banked; you will be owed them again next Winter only if you still "
        "hold more supply centers than units and a home center is free then."
    )


def _previous_season_label(phase: str) -> str:
    """Return the human-readable name of the season that ended just before `phase`.

    Phase strings look like '1901-FALL-MOVEMENT' or '1901-WINTER-ADJUSTMENT'. The season about
    to begin is the phase's own season; the season that just ended is the one before it in the
    cycle Spring -> Fall -> Winter -> (next year) Spring.
    """
    match = re.match(r"^(\d+)-(SPRING|FALL|WINTER)", phase)
    if not match:
        return "(the season that just ended)"
    year = int(match.group(1))
    current = match.group(2)
    if current == "SPRING":
        return f"Fall {year - 1} (and the Winter {year - 1} adjustment that followed it)"
    if current == "FALL":
        return f"Spring {year}"
    return f"Fall {year}"


def _render_narrate_context(event: Mapping[str, Any]) -> str:
    previous_summary = event.get("previousSummary") or "(the game has just begun)"
    phase = event["gameState"]["phase"]
    is_welcome = bool(event.get("isWelcome")) or not str(previous_summary).strip()
    if is_welcome:
        intro = (
            "The game is about to begin. This is the opening season, so there is no previous "
            "season to recap yet - write a short welcome to the game instead. Introduce the "
            "board, the seven powers, and the openings that look most promising.\n\n"
        )
    else:
        recap_season = _previous_season_label(phase)
        # Only Fall movement changes centers; the model otherwise credits them to Winter.
        year_end_note = (
            "The results below list the Fall orders first, then the Winter builds and disbands: "
            "credit captures to Fall, and state builds exactly as listed.\n\n"
            if re.match(r"^\d+-SPRING", phase)
            else ""
        )
        intro = (
            f"The season that just ended is {recap_season}. A new season is about to begin. "
            "Call narrate with a sportscaster-style recap of the season that just ended "
            "(an overview, one entry per country, forward-looking opportunities, and an "
            "updated running summary), written for a general audience watching the game unfold.\n\n"
            + year_end_note
        )
    outcomes = _describe_state_outcomes(event["gameState"])
    return (
        intro + "Ground every claim only in the board state, the order results and the running "
        "summary below. Never reveal information a viewer could not infer from them, such as "
        "private messages, negotiations, or a power's hidden plans.\n\n"
        f"Running summary of the game so far:\n{previous_summary}"
        f"{outcomes}\n\n"
        "Current board state (authoritative - reflects every change from the season that just "
        "ended):\n" + _render_game_state(event["gameState"])
    )


def _render_narration_recap(payload: Mapping[str, Any]) -> str:
    """Render a NARRATION payload as compact readable text for injection into negotiation context.

    This is what each power sees at the start of a season before negotiating - the same picture
    a viewer just read, used only as context for planning. It is derived entirely from public
    board state, so surfacing it to every power leaks nothing private.
    """
    parts: list[str] = []
    if payload.get("overview"):
        parts.append(f"Overview: {payload['overview']}")
    countries = payload.get("countries") or []
    if countries:
        lines = "\n".join(
            f"  {entry.get('power')}: {entry.get('note')}"
            for entry in countries
            if isinstance(entry, Mapping)
        )
        if lines:
            parts.append("Per power:\n" + lines)
    opportunities = payload.get("opportunities") or []
    if opportunities:
        bullets = "\n".join(f"  - {opportunity}" for opportunity in opportunities)
        parts.append("Opportunities to watch:\n" + bullets)
    if payload.get("summary"):
        parts.append(f"Running summary: {payload['summary']}")
    return "\n\n".join(part for part in parts if part)
