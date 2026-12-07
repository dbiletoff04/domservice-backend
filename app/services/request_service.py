import hashlib
import logging
import secrets
import uuid
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.messages import (
    UI_ERROR_CATEGORY_REQUIRED,
    UI_ERROR_SEND_FAILED,
    format_status_notification,
)
from app.core.security import CurrentUser
from app.models.references import House, ProblemCategory
from app.models.request import Request, RequestStatusHistory
from app.models.user import AppUser
from app.schemas.requests import CreateRequestIn, DemoChangeStatusIn
from app.services.auth_service import normalize_phone
from app.services.notification_service import enqueue_notification

logger = logging.getLogger("domservice.requests")

ROLE_TITLES = {
    "resident": "Житель",
    "dispatcher": "Диспетчер УК",
    "master": "Мастер",
    "manager": "Руководитель УК",
}


def format_deadline(deadline_at: datetime | None) -> str:
    if deadline_at is None:
        return "Уточняется"
    return deadline_at.strftime("%d.%m.%Y %H:%M")


def format_actor_name(actor: AppUser | None) -> str:
    if actor is None:
        return "Система"
    if actor.full_name:
        return actor.full_name
    return ROLE_TITLES.get(actor.role_code, actor.phone)


def build_submission_fingerprint(user_id: int, payload: CreateRequestIn) -> str:
    raw = (
        f"{user_id}|{payload.category_id}|{payload.house_id}|{payload.apartment}|"
        f"{payload.is_alternate_address}|{payload.contact_name or ''}|"
        f"{payload.contact_phone or ''}|{payload.description}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def create_resident_request(
    db: AsyncSession,
    user: CurrentUser,
    payload: CreateRequestIn,
    simulate_error: bool = False,
    idempotency_key: str | None = None,
) -> Request:
    """Подача заявки с определением УК по выбранному дому (Р2)."""
    submission_uuid: uuid.UUID | None = None
    fingerprint: str | None = None

    if idempotency_key is not None and idempotency_key.strip():
        try:
            submission_uuid = uuid.UUID(idempotency_key.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Некорректный формат заголовка Idempotency-Key (ожидается UUID)",
            ) from exc

        fingerprint = build_submission_fingerprint(user.user_id, payload)
        existing = await db.scalar(
            select(Request)
            .options(
                selectinload(Request.company),
                selectinload(Request.house),
            )
            .where(
                Request.resident_id == user.user_id,
                Request.submission_key == submission_uuid,
            )
        )
        if existing is not None:
            if existing.submission_fingerprint == fingerprint:
                return existing
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ключ Idempotency-Key уже использован для другой заявки",
            )

    category = await db.scalar(
        select(ProblemCategory).where(
            ProblemCategory.category_id == payload.category_id,
            ProblemCategory.is_active.is_(True),
        )
    )
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UI_ERROR_CATEGORY_REQUIRED,
        )

    house = await db.scalar(
        select(House)
        .options(selectinload(House.company))
        .where(House.house_id == payload.house_id)
    )
    if house is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Выбранный дом не найден в справочнике",
        )
    if house.company_id is None or house.company is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Выбранный дом не привязан к управляющей компании. Заявка не может быть создана.",
        )

    profile_matches = (
        user.profile_house_id is not None
        and user.profile_house_id == house.house_id
        and (user.profile_apartment or "").strip().lower() == payload.apartment.lower()
    )
    if user.profile_house_id is not None:
        is_alternate = payload.is_alternate_address or (not profile_matches)
    else:
        is_alternate = payload.is_alternate_address

    contact_name: str | None = None
    contact_phone: str | None = None
    if is_alternate:
        if not payload.contact_name or not payload.contact_phone or not payload.contact_phone.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="При подаче заявки по другому адресу укажите имя и телефон контактного лица",
            )
        contact_name = payload.contact_name
        contact_phone = normalize_phone(payload.contact_phone)

    temp_number = f"TMP-{secrets.token_hex(5)}"
    new_request = Request(
        request_number=temp_number,
        submission_key=submission_uuid,
        submission_fingerprint=fingerprint,
        resident_id=user.user_id,
        company_id=house.company_id,
        house_id=house.house_id,
        category_id=category.category_id,
        address=house.address,
        apartment=payload.apartment,
        is_alternate_address=is_alternate,
        contact_name=contact_name,
        contact_phone=contact_phone,
        description=payload.description,
        status_code="accepted",
    )

    try:
        db.add(new_request)
        await db.flush()

        new_request.request_number = f"REQ-{new_request.request_id}"

        history_comment = (
            f"Заявка создана жителем (другой адрес, контакт: {contact_name})"
            if is_alternate
            else "Заявка создана жителем"
        )
        history_entry = RequestStatusHistory(
            request_id=new_request.request_id,
            from_status_code=None,
            to_status_code="accepted",
            actor_id=user.user_id,
            comment=history_comment,
        )
        db.add(history_entry)
        await db.flush()

        if simulate_error and settings.app_debug:
            raise RuntimeError(
                "Искусственная ошибка при постановке уведомления в очередь (тест NFR-03)"
            )

        enqueue_notification(
            db=db,
            request_id=new_request.request_id,
            recipient_id=user.user_id,
            status_code="accepted",
            message_text=format_status_notification(
                status_code="accepted",
                request_number=new_request.request_number,
            ),
        )

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.error(
            "[NFR-03 ROLLBACK] Откат транзакции при создании заявки (user_id=%s): %s",
            user.user_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=UI_ERROR_SEND_FAILED,
        ) from exc

    loaded = await db.scalar(
        select(Request)
        .options(
            selectinload(Request.company),
            selectinload(Request.house),
            selectinload(Request.category),
            selectinload(Request.status),
        )
        .where(Request.request_id == new_request.request_id)
    )
    assert loaded is not None
    return loaded


async def list_resident_requests(
    db: AsyncSession,
    user: CurrentUser,
    status_filter: str | None = None,
) -> list[Request]:
    """Возвращает только заявки текущего жителя (от новых к старым)."""
    stmt = (
        select(Request)
        .options(
            selectinload(Request.category),
            selectinload(Request.status),
            selectinload(Request.company),
            selectinload(Request.house),
            selectinload(Request.history),
        )
        .where(Request.resident_id == user.user_id)
    )
    if status_filter is not None:
        stmt = stmt.where(Request.status_code == status_filter)

    stmt = stmt.order_by(Request.created_at.desc())
    return list((await db.scalars(stmt)).all())


async def get_request_detail_for_user(
    db: AsyncSession,
    request_id: int,
    user: CurrentUser,
) -> Request:
    """Возвращает полную карточку заявки с проверкой доступа по ролям (NFR-07)."""
    stmt = (
        select(Request)
        .options(
            selectinload(Request.category),
            selectinload(Request.status),
            selectinload(Request.company),
            selectinload(Request.house),
            selectinload(Request.master),
            selectinload(Request.resident),
            selectinload(Request.history).selectinload(RequestStatusHistory.actor),
            selectinload(Request.history).selectinload(RequestStatusHistory.to_status),
        )
        .where(Request.request_id == request_id)
    )
    req = await db.scalar(stmt)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )

    if user.role == "resident" and req.resident_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к чужой заявке",
        )
    if user.role == "dispatcher" and req.company_id != user.company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к заявке другой управляющей компании",
        )
    if user.role == "master" and req.master_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа: заявка не назначена этому мастеру",
        )

    return req


async def confirm_resident_request(
    db: AsyncSession,
    request_id: int,
    user: CurrentUser,
) -> Request:
    """
    Подтверждение выполнения работ жителем (F-08, ВИ-05):
    - доступно только владельцу заявки (403 на чужую);
    - допустимо только из статуса pending_confirmation (иначе 409);
    - переводит в closed, пишет историю и ставит уведомление в очередь.
    """
    req = await db.scalar(select(Request).where(Request.request_id == request_id))
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )
    if req.resident_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к чужой заявке",
        )
    if req.status_code != "pending_confirmation":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Подтвердить выполнение можно только для заявки в статусе «Ожидает подтверждения»",
        )

    req.status_code = "closed"

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code="pending_confirmation",
            to_status_code="closed",
            actor_id=user.user_id,
            comment="Житель подтвердил выполнение работ",
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code="closed",
            message_text=format_status_notification(
                status_code="closed",
                request_number=req.request_number,
            ),
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[REQUEST] Житель user_id=%s подтвердил выполнение заявки %s (статус -> closed)",
        user.user_id,
        req.request_number,
    )
    return req


async def reject_resident_request(
    db: AsyncSession,
    request_id: int,
    user: CurrentUser,
    comment: str,
) -> Request:
    """
    Возврат заявки жителем («Проблема не решена», F-08, F-09, ВИ-05):
    - доступно только владельцу заявки (403 на чужую);
    - допустимо только из статуса pending_confirmation (иначе 409);
    - переводит в returned, сохраняет комментарий в истории (виден диспетчеру и мастеру)
      и ставит уведомление в очередь.
    """
    req = await db.scalar(select(Request).where(Request.request_id == request_id))
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )
    if req.resident_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к чужой заявке",
        )
    if req.status_code != "pending_confirmation":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Вернуть на доработку можно только заявку в статусе «Ожидает подтверждения»",
        )

    req.status_code = "returned"

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code="pending_confirmation",
            to_status_code="returned",
            actor_id=user.user_id,
            comment=comment,
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code="returned",
            message_text=format_status_notification(
                status_code="returned",
                request_number=req.request_number,
            ),
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[REQUEST] Житель user_id=%s вернул заявку %s (статус -> returned, comment=%s)",
        user.user_id,
        req.request_number,
        comment,
    )
    return req


# TEMPORARY (ЛР6): служебная смена статуса (заменяется в ЛР7)
async def demo_change_request_status(
    db: AsyncSession,
    request_id: int,
    user: CurrentUser,
    payload: DemoChangeStatusIn,
) -> tuple[Request, str, str]:
    if not settings.app_debug:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Служебное изменение статуса доступно только в режиме отладки",
        )

    req = await db.scalar(
        select(Request)
        .options(selectinload(Request.master))
        .where(Request.request_id == request_id)
    )
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )

    if user.role == "resident" and req.resident_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к чужой заявке",
        )
    if user.role in {"dispatcher", "master", "manager"} and req.company_id != user.company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к заявке другой управляющей компании",
        )

    old_status = req.status_code
    new_status = payload.status.value
    if old_status == new_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Заявка уже находится в этом статусе",
        )

    master_name: str | None = req.master.full_name if req.master else None
    if new_status == "master_assigned" and req.master_id is None:
        demo_master = await db.scalar(
            select(AppUser)
            .where(AppUser.role_code == "master")
            .order_by(AppUser.user_id.asc())
        )
        if demo_master is not None:
            req.master_id = demo_master.user_id
            master_name = demo_master.full_name or demo_master.phone

    if payload.deadline_at is not None:
        req.deadline_at = payload.deadline_at

    req.status_code = new_status
    deadline_str = format_deadline(req.deadline_at)
    notification_text = format_status_notification(
        status_code=new_status,
        request_number=req.request_number,
        master_name=master_name,
        deadline_display=deadline_str,
        reason=payload.comment,
    )

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code=old_status,
            to_status_code=new_status,
            actor_id=user.user_id,
            comment=payload.comment or f"[Временно ЛР6] Демо-перевод статуса в «{new_status}»",
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code=new_status,
            message_text=notification_text,
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    return req, old_status, notification_text