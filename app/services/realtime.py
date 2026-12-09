"""WebSocket connection manager. In-process: fine for one worker (see README for scaling)."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("realtime")


class ConnectionManager:
    def __init__(self) -> None:
        self._conns: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._conns.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._conns.discard(ws)

    @property
    def count(self) -> int:
        return len(self._conns)

    async def broadcast(self, event: str, data: dict[str, Any] | None = None) -> None:
        """Send {event, data, ts} to every client; drop clients that fail."""
        msg = json.dumps({"event": event, "data": data or {}, "ts": datetime.now(timezone.utc).isoformat()}, default=str)

        async def _send(ws: WebSocket):
            try:
                await ws.send_text(msg)
            except Exception:  # noqa: BLE001  (client went away)
                self.disconnect(ws)

        await asyncio.gather(*(_send(w) for w in list(self._conns)))


manager = ConnectionManager()
