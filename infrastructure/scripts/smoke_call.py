"""End-to-end smoke test of the call path, without a browser or microphone.

Registers a throwaway user, starts a call session through the public API, joins the LiveKit room as the
"caller" with the returned token, and checks that the agent worker is dispatched, joins, and drives the
session lifecycle (created → active → ended/failed) via the internal API.

Usage (needs the `livekit` and `httpx` packages, e.g. the agent venv):
    python infrastructure/scripts/smoke_call.py --api http://localhost:8000 --hold 8
"""

import argparse
import asyncio
import sys
import time
import uuid

import httpx
from livekit import rtc

SPA = {"X-Requested-With": "nivara-spa"}


async def session_status(client: httpx.AsyncClient, session_id: str) -> dict[str, object]:
    resp = await client.get("/api/v1/call-sessions")
    resp.raise_for_status()
    for item in resp.json()["items"]:
        if item["id"] == session_id:
            return dict(item)
    raise RuntimeError("session not found")


async def main(api_url: str, hold_seconds: float, livekit_url: str | None) -> int:
    async with httpx.AsyncClient(base_url=api_url, headers=SPA, timeout=10) as client:
        email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
        r = await client.post("/api/v1/auth/register",
                              json={"email": email, "full_name": "Smoke Tester", "password": "smoke1234"})
        r.raise_for_status()
        r = await client.post("/api/v1/call-sessions")
        r.raise_for_status()
        call = r.json()
        sid = call["session_id"]
        print(f"[1] session created: {sid} (room {call['room_name']})")

        room = rtc.Room()
        agent_joined = asyncio.Event()

        @room.on("participant_connected")
        def _joined(p: rtc.RemoteParticipant) -> None:
            if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT or p.identity.startswith("agent"):
                print(f"[3] agent joined the room as {p.identity!r}")
                agent_joined.set()

        await room.connect(livekit_url or call["livekit_url"], call["token"])
        print("[2] caller connected to LiveKit")
        for p in room.remote_participants.values():
            _joined(p)
        try:
            await asyncio.wait_for(agent_joined.wait(), timeout=20)
        except TimeoutError:
            print("FAIL: agent did not join within 20 s (is the worker running and registered?)")
            return 1

        deadline = time.monotonic() + 10
        status = await session_status(client, sid)
        while status["status"] == "created" and time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            status = await session_status(client, sid)
        print(f"[4] session status after agent join: {status['status']}")

        await asyncio.sleep(hold_seconds)
        await room.disconnect()
        await client.post(f"/api/v1/call-sessions/{sid}/end")
        await asyncio.sleep(3)
        status = await session_status(client, sid)
        print(f"[5] final: status={status['status']} end_reason={status['end_reason']} "
              f"duration={status['duration_seconds']}s")
        ok = status["status"] in ("ended", "failed") and status["started_at"] is not None
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--livekit-url", default=None, help="override the URL returned by the API")
    ap.add_argument("--hold", type=float, default=8.0, help="seconds to stay in the call")
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args.api, args.hold, args.livekit_url)))
