from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..auth import require_admin
from ..config import Settings, get_settings
from ..database import get_session
from ..integrations.line_messaging import valid_webhook_signature
from ..meal_line_reminders import LineReminderRejected, request_manual_line_reminder
from ..models import ExternalIdentity, Order, User

line_messaging_router = APIRouter(tags=["line-messaging"])


class LineReminderCreate(BaseModel):
    kind: Literal["payment_reminder", "pickup_reminder"]


class LineMessageRead(BaseModel):
    id: str
    kind: str
    trigger: str
    status: str
    last_error: Optional[str] = None
    created_at: datetime
    sent_at: Optional[datetime] = None


@line_messaging_router.post("/v1/line/webhook")
async def line_webhook(request: Request, x_line_signature: str = Header(default=""),
        session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    body = await request.body()
    if not valid_webhook_signature(settings, body, x_line_signature):
        raise HTTPException(status_code=401, detail="LINE webhook signature invalid")
    try:
        events = json.loads(body).get("events") or []
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="LINE webhook body invalid") from None
    now = datetime.now(timezone.utc)
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or event.get("type") not in {"follow", "unfollow"}:
            continue
        source = event.get("source")
        subject = source.get("userId") if isinstance(source, dict) else None
        if isinstance(subject, str) and subject:
            await session.execute(update(ExternalIdentity).where(
                ExternalIdentity.provider == "line", ExternalIdentity.subject == subject,
            ).values(line_friend=event["type"] == "follow", line_friend_checked_at=now))
    await session.commit()
    return {"ok": True}


@line_messaging_router.post("/v1/admin/meal-orders/{order_id}/line-reminders", response_model=LineMessageRead, status_code=201)
async def admin_send_line_reminder(order_id: str, body: LineReminderCreate,
        admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings)) -> LineMessageRead:
    order = await session.scalar(select(Order).where(Order.id == order_id)
        .options(selectinload(Order.fulfillment), selectinload(Order.meal_event)))
    if order is None:
        raise HTTPException(status_code=404, detail="找不到訂單")
    try:
        message = await request_manual_line_reminder(session, settings, order, body.kind, admin.id,
            datetime.now(timezone.utc))
    except LineReminderRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return LineMessageRead.model_validate(message, from_attributes=True)
