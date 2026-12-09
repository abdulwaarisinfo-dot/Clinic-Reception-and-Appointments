from urllib.parse import urlparse

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.realtime import manager

router = APIRouter()


@router.websocket("/ws")
async def ws(websocket: WebSocket):
    # Must be a signed-in admin, and the page must be served from this host (blocks cross-site hijacking).
    origin = websocket.headers.get("origin")
    if not websocket.session.get("admin") or (origin and urlparse(origin).netloc != websocket.headers.get("host")):
        await websocket.close(code=4401)
        return
    await manager.connect(websocket)
    try:
        while True:
            if await websocket.receive_text() == "ping":
                await websocket.send_text('{"event":"pong","data":{}}')
    except WebSocketDisconnect:
        manager.disconnect(websocket)
