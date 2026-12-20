"""/notifications (list, read, preferences) and the /events WebSocket."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.core.redis import get_async_redis
from app.database import session_scope
from app.dependencies import authenticate_token, current_user, get_db
from app.models import Notification, NotificationPreference
from app.schemas.analytics import NotificationOut
from app.schemas.auth import PreferencesIO
from app.services.security import AuthContext
from app.workers import outbox

router = APIRouter(tags=["notifications"])


@router.get("/notifications")
def list_notifications(unread: bool = False, before_id: int | None = None, limit: int = Query(default=30, ge=1, le=100),
                       ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    stmt = select(Notification).where(Notification.recipient_id == ctx.user_id)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    if before_id:
        stmt = stmt.where(Notification.id < before_id)
    rows = list(db.scalars(stmt.order_by(Notification.id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    unread_count = db.scalar(select(func.count()).select_from(Notification).where(Notification.recipient_id == ctx.user_id, Notification.read_at.is_(None)))
    return {"items": [NotificationOut.model_validate(r).model_dump() for r in rows], "unread": unread_count,
            "next_before_id": rows[-1].id if more and rows else None}


@router.post("/notifications/{notification_id}/read", status_code=204)
def mark_read(notification_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> None:
    n = db.get(Notification, notification_id)
    if n is None or n.recipient_id != ctx.user_id:
        raise NotFound("Notification not found")
    n.read_at = n.read_at or datetime.now(UTC)


@router.post("/notifications/read-all", status_code=204)
def mark_all_read(ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> None:
    db.execute(update(Notification).where(Notification.recipient_id == ctx.user_id, Notification.read_at.is_(None)).values(read_at=datetime.now(UTC)))


@router.get("/notifications/preferences", response_model=PreferencesIO)
def get_preferences(ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> PreferencesIO:
    pref = db.get(NotificationPreference, ctx.user_id)
    return PreferencesIO.model_validate(pref, from_attributes=True) if pref else PreferencesIO()


@router.put("/notifications/preferences", response_model=PreferencesIO)
def put_preferences(body: PreferencesIO, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> PreferencesIO:
    pref = db.get(NotificationPreference, ctx.user_id)
    if pref is None:
        pref = NotificationPreference(user_id=ctx.user_id)
        db.add(pref)
    for k, v in body.model_dump().items():
        setattr(pref, k, v)
    return body


@router.websocket("/events")
async def events(ws: WebSocket) -> None:
    """Live hints. The first message must be {"token": "<access token>"} (tokens never travel in URLs). Each
    connection subscribes only to channels the principal may see: its own user channel, plus its queue (agents) or
    every staff event (administrators). Clients refetch through the API, which re-checks authorization."""
    await ws.accept()
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=10))
        with session_scope() as db:
            ctx = authenticate_token(db, first.get("token"), None)
            pref = db.get(NotificationPreference, ctx.user_id)
    except Exception:
        await ws.close(code=4401)
        return
    if pref is not None and not pref.live_updates:
        await ws.send_json({"type": "disabled"})
        await ws.close(code=1000)
        return
    channels = [outbox.user_channel(ctx.user_id)]
    if ctx.is_admin:
        channels.append(outbox.STAFF_CHANNEL)
    elif ctx.is_agent and ctx.agent_queue_id is not None:
        channels.append(outbox.queue_channel(ctx.agent_queue_id))
    pubsub = get_async_redis().pubsub()
    await pubsub.subscribe(*channels)
    await ws.send_json({"type": "ready", "channels": len(channels)})

    async def pump() -> None:
        async for message in pubsub.listen():
            if message.get("type") == "message":
                await ws.send_text(message["data"])

    task = asyncio.create_task(pump())
    try:
        while True:
            if await ws.receive_text() == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        task.cancel()
        await pubsub.aclose()
