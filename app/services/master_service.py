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
    - для жителя, зарегистрированного в приложении (consent_at заполнен),
      переводит заявку в pending_confirmation (ожидает подтверждения жителем);
    - для телефонного обращения жителя без аккаунта в приложении (consent_at is None)
      сразу переводит заявку в closed (Т7, Сценарий 4).
    """
    req = await db.scalar(
        select(Request)
        .options(selectinload(Request.resident))
        .where(Request.request_id == request_id)
    )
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
    is_phone_only_resident = req.resident is not None and req.resident.consent_at is None

    if is_phone_only_resident:
        target_status = "closed"
        history_comment = (
            "Мастер отметил работу выполненной "
            "(заявка закрыта автоматически: обращение по телефону без личного кабинета)"
        )
    else:
        target_status = "pending_confirmation"
        history_comment = "Мастер отметил работу выполненной"

    req.status_code = target_status

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code=old_status,
            to_status_code=target_status,
            actor_id=master.user_id,
            comment=history_comment,
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code=target_status,
            message_text=format_status_notification(
                status_code=target_status,
                request_number=req.request_number,
            ),
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[MASTER] Мастер user_id=%s отметил выполнение заявки %s (статус -> %s)",
        master.user_id,
        req.request_number,
        target_status,
    )
    return req