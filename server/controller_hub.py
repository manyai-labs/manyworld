"""WebSocket fan-out hub, disconnect detection, and dashboard tick payload builder."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING

from fastapi import WebSocket

from engine.store import load_json
from observability import get_logger, log_event as operational_log

if TYPE_CHECKING:
    from world.loop import World


logger = get_logger("server")


def _is_expected_proactor_client_disconnect(context: dict) -> bool:
    """Recognize the Windows transport reset emitted for an abruptly closed client."""
    exc = context.get("exception")
    error_code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    return (
        isinstance(exc, ConnectionResetError)
        and error_code == 10054
        and "_ProactorBasePipeTransport._call_connection_lost"
        in str(context.get("message") or "")
    )


class WebSocketHub:
    """Track dashboard clients and fan out structured server events."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.clients.add(websocket)
        operational_log(
            logger, logging.INFO, "websocket.connected", clients=len(self.clients)
        )

    def disconnect(self, websocket: WebSocket) -> None:
        self.clients.discard(websocket)
        operational_log(
            logger, logging.INFO, "websocket.disconnected", clients=len(self.clients)
        )

    # One stalled client must not hold every other dashboard's tick hostage.
    send_timeout_s = 5.0

    async def broadcast(self, message: dict) -> None:
        clients = list(self.clients)
        if not clients:
            return
        # Serialize once, outside the per-client guard: an unserializable
        # payload is a programming error, not a reason to drop every client.
        text = json.dumps(message)

        async def deliver(websocket: WebSocket) -> Exception | None:
            try:
                await asyncio.wait_for(
                    websocket.send_text(text), timeout=self.send_timeout_s
                )
            except Exception as exc:  # transport failure or a stalled peer
                return exc
            return None

        results = await asyncio.gather(*(deliver(client) for client in clients))
        for websocket, failure in zip(clients, results, strict=True):
            if failure is None:
                continue
            operational_log(
                logger,
                logging.WARNING,
                "websocket.broadcast.failed",
                clients=len(self.clients),
                error_type=type(failure).__name__,
                error=str(failure),
            )
            self.disconnect(websocket)


def build_tick_payload(world: World, tick: int, summary: dict) -> dict:
    """Build the dashboard's current world snapshot for HTTP and WebSockets."""
    from .projections.decisions import (
        VISIBLE_FIRM_FINANCE_EVENT,
        redact_firm_finance_provenance,
    )

    store = world.store
    metric_names = (
        "gdp_proxy",
        "cpi",
        "unemployment",
        "index",
        "policy_rate",
        "money_supply",
        "gini",
        "sentiment",
    )
    metrics = {name: store.metric_latest(name, 0.0) for name in metric_names}
    with store.transaction_lock():
        rows = store.query(
            f"SELECT * FROM events WHERE tick=? AND importance>=1.5 AND {VISIBLE_FIRM_FINANCE_EVENT} "
            "ORDER BY id DESC LIMIT 12",
            (tick, store.committed_tick),
        )
    events = [
        {
            "id": int(row["id"]),
            "tick": int(row["tick"]),
            "kind": row["kind"],
            "importance": row["importance"],
            "payload": redact_firm_finance_provenance(
                row["kind"], load_json(row["payload_json"], {})
            ),
        }
        for row in rows
    ]
    news = [
        {"headline": row["headline"], "outlet": row["outlet_name"], "tone": row["tone"]}
        for row in store.query(
            "SELECT * FROM news_articles WHERE tick=? ORDER BY id DESC LIMIT 4", (tick,)
        )
    ]
    ticker = []
    for firm in store.query("SELECT id, name FROM firms WHERE status='listed'"):
        price = world.economy.exchange.last_price(int(firm["id"]))
        if price is not None:
            ticker.append({
                "firm_id": int(firm["id"]),
                "name": firm["name"],
                "price_cents": price,
            })
    return {
        "type": "tick",
        "tick": tick,
        "emitted_at_ms": int(time.time() * 1000),
        "summary": summary,
        "metrics": metrics,
        "events": events,
        "news": news,
        "ticker": ticker,
        "governor": world.gateway.governor.status(),
        "status": world.status,
        "pause_reason": world.last_pause_reason,
        "report_path": world.last_report_path,
    }
