"""Ad-hoc dump of every actor/session/event in a given AgentCore Memory resource.

Usage: python scripts/dump_memory.py <memory-id> [--region eu-central-1]
"""

from __future__ import annotations

import argparse
import json
import sys

import boto3


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("memory_id")
    parser.add_argument("--region", default="eu-central-1")
    args = parser.parse_args()

    client = boto3.client("bedrock-agentcore", region_name=args.region)
    result = {"memoryId": args.memory_id, "actors": {}}

    actor_token = None
    while True:
        kwargs = {"memoryId": args.memory_id, "maxResults": 100}
        if actor_token:
            kwargs["nextToken"] = actor_token
        print(f"[actors] list_actors(nextToken={actor_token!r})", file=sys.stderr, flush=True)
        resp = client.list_actors(**kwargs)
        actors = resp.get("actorSummaries", [])
        print(f"[actors] got {len(actors)} actors", file=sys.stderr, flush=True)
        for actor in actors:
            actor_id = actor["actorId"]
            print(f"  [actor] {actor_id}", file=sys.stderr, flush=True)
            result["actors"][actor_id] = {"sessions": {}}
            session_token = None
            while True:
                skwargs = {"memoryId": args.memory_id, "actorId": actor_id, "maxResults": 100}
                if session_token:
                    skwargs["nextToken"] = session_token
                sresp = client.list_sessions(**skwargs)
                sessions = sresp.get("sessionSummaries", [])
                print(f"    [sessions] got {len(sessions)} for actor {actor_id}", file=sys.stderr, flush=True)
                for session in sessions:
                    session_id = session["sessionId"]
                    print(f"      [session] {session_id}", file=sys.stderr, flush=True)
                    events = []
                    event_token = None
                    while True:
                        ekwargs = {
                            "memoryId": args.memory_id,
                            "actorId": actor_id,
                            "sessionId": session_id,
                            "includePayloads": True,
                            "maxResults": 100,
                        }
                        if event_token:
                            ekwargs["nextToken"] = event_token
                        eresp = client.list_events(**ekwargs)
                        got = eresp.get("events", [])
                        events.extend(got)
                        print(f"        [events] +{len(got)} (total {len(events)})", file=sys.stderr, flush=True)
                        event_token = eresp.get("nextToken")
                        if not event_token:
                            break
                    result["actors"][actor_id]["sessions"][session_id] = events
                session_token = sresp.get("nextToken")
                if not session_token:
                    break
        actor_token = resp.get("nextToken")
        if not actor_token:
            break

    with open("/tmp/memory_dump.json", "w") as f:
        json.dump(result, f, indent=2, default=str)
    print("wrote /tmp/memory_dump.json", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
