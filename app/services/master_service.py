import logging

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.messages import format_status_notification
from app.core.security import CurrentUser
from app.models.request import Request, RequestStatusHistory
from app.services.notification_service import enqueue_notification

logger = logging.getLogger("domservice.master")


async def list_master_tasks(
    db: AsyncSession,
    master: CurrentUser,
    status_filter: str | None = None,
) -> list[Request]:
    """Возвращает список заявок, назначенных только текущему мастеру."""
    stmt = (
        select(Request)
        .options(
            selectinload(Request.category),
            selectinload(Request.status),
            selectinload(Request.resident),
            selectinload(Request.history),
        )
        .where(Request.master_id == master.user_id)
    )
    if status_filter is not None:
        stmt = stmt.where(Request.status_code == status_filter)

    stmt = stmt.order_by(Request.updated_at.desc(), Request.request_id.desc())
    return list((await db.scalars(stmt)).all())


async def complete_master_task(
    db: AsyncSession,
    master: CurrentUser,
    request_id: int,
) -> Request:
    """
    Отметка «Выполнено» мастером:
    - проверяет существование заявки (404);
    - проверяет, что заявка назначена именно этому мастеру (403, NFR-07);
    - проверяет допустимость перехода (только из master_assigned -> 409);
    - переводит в pending_confirmation, пишет историю и ставит уведомление в очередь.
    """
    req = await db.scalar(select(Request).where(Request.request_id == request_id))
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )

    if req.master_id != master.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа: заявка не назначена этому мастеру",
        )

    if req.status_code != "master_assigned":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Отметить выполнение можно только для заявки в статусе «Мастер назначен»",
        )

    old_status = req.status_code
    req.status_code = "pending_confirmation"

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code=old_status,
            to_status_code="pending_confirmation",
            actor_id=master.user_id,
            comment="Мастер отметил работу выполненной",
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code="pending_confirmation",
            message_text=format_status_notification(
                status_code="pending_confirmation",
                request_number=req.request_number,
            ),
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[MASTER] Мастер user_id=%s отметил выполнение заявки %s (статус -> pending_confirmation)",
        master.user_id,
        req.request_number,
    )
    return req