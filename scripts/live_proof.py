"""live_proof.py: prove the always-on live market-data runtime against a RUNNING API (CLOSEOUT 04-03).

It does what a browser does and nothing more: logs in as the owner, opens the market-data WebSocket,
subscribes to one instrument, listens for ``--seconds``, reads ``GET /api/v1/market-data/live-status``
while the stream is up, unsubscribes, and watches the provider connection close. Run it against the
e2e API (``api-e2e`` in .claude/launch.json) with a real instrument, for example Coinbase's BTC-USD
(public data, no key) or, once the owner has set the Alpaca keys, a U.S. equity.

    cd apps/api && uv run python ../../scripts/live_proof.py \\
        --instrument <uuid> --seconds 30 [--api http://127.0.0.1:8000]

The owner's e-mail and password come from E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD (the throwaway e2e
database's synthetic owner), never from a command line. Nothing is stored by this script; the
server's own writes (latest state, bars, gaps) are read back with ``market-data coverage``.
Exit status 0 only when every check passed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any

import httpx
import websockets


def check(results: list[tuple[str, bool, str]], name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


async def run(args: argparse.Namespace) -> int:
    email = os.environ.get("E2E_OWNER_EMAIL", "owner@example.com")
    password = os.environ.get("E2E_OWNER_PASSWORD")
    if not password:
        print("set E2E_OWNER_PASSWORD (the e2e database's synthetic owner)", file=sys.stderr)
        return 2
    results: list[tuple[str, bool, str]] = []
    base = args.api.rstrip("/")
    ws_url = base.replace("http", "ws", 1) + "/api/v1/ws/market-data"

    async with httpx.AsyncClient(base_url=base, timeout=15) as http:
        login = await http.post("/api/v1/auth/login", json={"email": email, "password": password})
        check(results, "owner login", login.status_code == 200, f"HTTP {login.status_code}")
        if login.status_code != 200:
            return 1
        cookie = "; ".join(f"{c.name}={c.value}" for c in http.cookies.jar)

        before = (await http.get("/api/v1/market-data/live-status")).json()
        check(
            results,
            "the runtime is enabled and this process owns the streams",
            bool(before["enabled"] and before["owner"]),
            f"enabled={before['enabled']} owner={before['owner']} lease_error={before['lease_error']}",
        )
        check(
            results,
            "no provider is connected before anyone asks (demand-driven)",
            all(p["state"] in ("IDLE",) for p in before["providers"]),
            ", ".join(f"{p['provider_id']}={p['state']}" for p in before["providers"]),
        )

        events: dict[str, int] = {}
        first: dict[str, Any] = {}
        last: dict[str, Any] = {}
        started = time.monotonic()
        async with websockets.connect(
            ws_url,
            additional_headers={"Cookie": cookie, "Origin": args.origin},
            open_timeout=15,
        ) as socket:
            hello = json.loads(await socket.recv())
            check(results, "browser socket opens", hello.get("type") == "hello", str(hello)[:100])
            await socket.send(
                json.dumps(
                    {
                        "type": "subscribe",
                        "request_id": "proof-1",
                        "subscriptions": [
                            {"instrument_id": args.instrument, "channels": args.channels.split(",")}
                        ],
                    }
                )
            )
            ack = json.loads(await socket.recv())
            accepted = ack.get("accepted") or []
            check(
                results,
                "the server accepts the subscription and names the source",
                ack.get("type") == "subscription_ack" and bool(accepted),
                json.dumps(accepted[:1] or ack.get("rejected")),
            )
            if not accepted:
                return 1
            provider_id = accepted[0]["provider_id"]

            deadline = time.monotonic() + args.seconds
            status_during: dict[str, Any] = {}
            while time.monotonic() < deadline:
                try:
                    raw = await asyncio.wait_for(socket.recv(), timeout=1.0)
                except TimeoutError:
                    raw = None
                if raw is not None:
                    message = json.loads(raw)
                    kind = message.get("type", "?")
                    events[kind] = events.get(kind, 0) + 1
                    first.setdefault(kind, message)
                    last[kind] = message
                if not status_during and time.monotonic() - started > min(8, args.seconds / 2):
                    status_during = (await http.get("/api/v1/market-data/live-status")).json()

            data_kinds = {k: v for k, v in events.items() if k in ("trade", "quote", "bar")}
            check(
                results,
                "real market events reached the browser",
                sum(data_kinds.values()) > 0,
                f"{events} in {args.seconds}s",
            )
            if "trade" in last:
                trade = last["trade"].get("data", last["trade"])
                print(f"      last trade: {json.dumps(trade)[:230]}", flush=True)

            stream = next(
                (p for p in status_during.get("providers", []) if p["provider_id"] == provider_id),
                None,
            )
            check(
                results,
                "the status endpoint shows the provider connected with traffic and nothing quarantined",
                bool(
                    stream
                    and stream["state"] == "CONNECTED"
                    and stream["messages"] > 0
                    and stream["quarantined"] == 0
                ),
                json.dumps(
                    {
                        k: stream[k]
                        for k in ("state", "subscribed", "messages", "quarantined", "reconnects", "last_error")
                    }
                    if stream
                    else None
                ),
            )

            await socket.send(
                json.dumps(
                    {
                        "type": "unsubscribe",
                        "request_id": "proof-2",
                        "subscriptions": [
                            {"instrument_id": args.instrument, "channels": args.channels.split(",")}
                        ],
                    }
                )
            )
            left = time.monotonic()

        # the socket is closed: the last subscriber is gone, so the provider stream closes itself
        closed_after: float | None = None
        for _ in range(int(args.idle_wait * 2)):
            await asyncio.sleep(0.5)
            now = (await http.get("/api/v1/market-data/live-status")).json()
            current = next(p for p in now["providers"] if p["provider_id"] == provider_id)
            if current["state"] == "IDLE":
                closed_after = time.monotonic() - left
                break
        check(
            results,
            "after the last subscriber left, the provider connection closed by itself",
            closed_after is not None,
            f"IDLE after {closed_after:.1f}s" if closed_after is not None else f"still {current['state']}",
        )

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed", flush=True)
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--instrument", required=True, help="instrument UUID in the e2e database")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://127.0.0.1:5173")
    parser.add_argument("--channels", default="trade,bar_1m")
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--idle-wait", type=int, default=45, help="seconds to wait for the close")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
