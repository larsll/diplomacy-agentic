"""One-off: dump the full raw contents of one actor/session in an AgentCore Memory resource.

Prints progress line by line and the actual (unredacted) event payloads, unlike
scripts/inspect_agentcore_memory.py which summarizes/redacts reasoning text.
"""

from __future__ import annotations

import json
import sys

import boto3

MEMORY_ID = "DiplomacyDevMemory-XXXXXXXXXX"  # dummy placeholder - fill in with a real memory ID before running
REGION = "eu-central-1"
ACTOR_ID_FILTER = "GAME-"  # skip ad-hoc probe actors, pick a real per-game actor


def log(*args: object) -> None:
    print(*args, flush=True)


def main() -> None:
    client = boto3.client("bedrock-agentcore", region_name=REGION)

    log("Listing actors...")
    actors_resp = client.list_actors(memoryId=MEMORY_ID, maxResults=100)
    actor_summaries = actors_resp.get("actorSummaries", [])
    log(f"Found {len(actor_summaries)} actor(s) (first page).")

    game_actors = [a["actorId"] for a in actor_summaries if a["actorId"].startswith(ACTOR_ID_FILTER)]
    if not game_actors:
        log("No real game actors found on this page.")
        return

    actor_id = game_actors[0]
    log(f"\nUsing first real game actor: {actor_id}")

    log("Listing sessions for this actor...")
    sessions_resp = client.list_sessions(memoryId=MEMORY_ID, actorId=actor_id, maxResults=100)
    session_summaries = sessions_resp.get("sessionSummaries", [])
    log(f"Found {len(session_summaries)} session(s) (first page).")
    for session in session_summaries:
        log(" session:", session["sessionId"])

    if not session_summaries:
        log("No sessions found for this actor.")
        return

    session_id = session_summaries[0]["sessionId"]
    log(f"\nUsing first session: {session_id}")

    log("Listing events for this session (includePayloads=True)...")
    events = []
    next_token = None
    while True:
        kwargs = {
            "memoryId": MEMORY_ID,
            "actorId": actor_id,
            "sessionId": session_id,
            "includePayloads": True,
            "maxResults": 100,
        }
        if next_token:
            kwargs["nextToken"] = next_token
        resp = client.list_events(**kwargs)
        page = resp.get("events", [])
        events.extend(page)
        log(f" fetched page of {len(page)} event(s), total so far: {len(events)}")
        next_token = resp.get("nextToken")
        if not next_token:
            break

    log(f"\nTotal events: {len(events)}\n")
    for i, event in enumerate(events):
        log(f"--- event {i + 1}/{len(events)}: eventId={event.get('eventId')} ---")
        print(json.dumps(event, indent=2, default=str), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stdout.flush()
        raise
