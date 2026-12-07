import logging
import secrets

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.messages import (
    UI_ERROR_CATEGORY_REQUIRED,
    UI_ERROR_SEND_FAILED,
    format_status_notification,
)
from app.core.security import CurrentUser
from app.models.references import House, ProblemCategory
from app.models.request import Request, RequestStatusHistory
from app.models.user import AppUser
from app.schemas.requests import (
    AssignMasterIn,
    DispatcherCreateRequestIn,
    RejectWorkIn_Dispatcher,
)
from app.services.auth_service import find_user_by_phone, normalize_phone
from app.services.notification_service import enqueue_notification
from app.services.request_service import format_deadline

logger = logging.getLogger("domservice.dispatcher")


def _require_dispatcher_company(dispatcher: CurrentUser) -> int:
    if dispatcher.company_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="У диспетчера не задана управляющая компания",
        )
    return dispatcher.company_id


async def list_uk_requests(
    db: AsyncSession,
    dispatcher: CurrentUser,
    status_filter: str | None = None,
) -> list[Request]:
    """Возвращает реестр заявок только управляющей компании текущего диспетчера."""
    company_id = _require_dispatcher_company(dispatcher)
    stmt = (
        select(Request)
        .options(
            selectinload(Request.category),
            selectinload(Request.status),
            selectinload(Request.company),
            selectinload(Request.house),
            selectinload(Request.resident),
            selectinload(Request.master),
            selectinload(Request.history),
        )
        .where(Request.company_id == company_id)
    )
    if status_filter is not None:
        stmt = stmt.where(Request.status_code == status_filter)

    stmt = stmt.order_by(Request.created_at.desc())
    return list((await db.scalars(stmt)).all())


async def list_uk_masters(
    db: AsyncSession,
    dispatcher: CurrentUser,
) -> list[AppUser]:
    """Возвращает список мастеров, относящихся только к УК текущего диспетчера."""
    company_id = _require_dispatcher_company(dispatcher)
    stmt = (
        select(AppUser)
        .where(
            AppUser.role_code == "master",
            AppUser.company_id == company_id,
        )
        .order_by(AppUser.full_name.asc().nulls_last(), AppUser.user_id.asc())
    )
    return list((await db.scalars(stmt)).all())


async def create_request_by_phone(
    db: AsyncSession,
    dispatcher: CurrentUser,
    payload: DispatcherCreateRequestIn,
) -> Request:
    """Регистрация заявки диспетчером по телефонному звонку."""
    company_id = _require_dispatcher_company(dispatcher)
    resident_phone = normalize_phone(payload.phone)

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
            detail="Выбранный дом не привязан к управляющей компании",
        )
    if house.company_id != company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Выбранный дом обслуживается другой управляющей компанией",
        )

    resident = await find_user_by_phone(db, resident_phone)
    if resident is not None and resident.role_code != "resident":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Указанный номер телефона принадлежит сотруднику УК, а не жителю",
        )

    profile_matches = (
        resident is not None
        and resident.profile_house_id is not None
        and resident.profile_house_id == house.house_id
        and (resident.profile_apartment or "").strip().lower()
        == payload.apartment.lower()
    )
    if resident is not None and resident.profile_house_id is not None:
        is_alternate = payload.is_alternate_address or (not profile_matches)
    else:
        is_alternate = payload.is_alternate_address

    contact_name: str | None = None
    contact_phone: str | None = None
    if is_alternate:
        if not payload.contact_name or not payload.contact_phone or not payload.contact_phone.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="При заявке по другому адресу укажите имя и телефон контактного лица",
            )
        contact_name = payload.contact_name
        contact_phone = normalize_phone(payload.contact_phone)

    try:
        if resident is None:
            resident = AppUser(
                phone=resident_phone,
                full_name=payload.resident_name,
                role_code="resident",
                company_id=None,
                consent_at=None,
            )
            db.add(resident)
            await db.flush()

        temp_number = f"TMP-{secrets.token_hex(5)}"
        new_request = Request(
            request_number=temp_number,
            resident_id=resident.user_id,
            company_id=company_id,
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
        db.add(new_request)
        await db.flush()

        new_request.request_number = f"REQ-{new_request.request_id}"

        history_entry = RequestStatusHistory(
            request_id=new_request.request_id,
            from_status_code=None,
            to_status_code="accepted",
            actor_id=dispatcher.user_id,
            comment="Заявка зарегистрирована диспетчером по телефону",
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=new_request.request_id,
            recipient_id=resident.user_id,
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
        logger.error("[DISPATCHER] Ошибка создания заявки по звонку: %s", exc)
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


async def assign_master_to_request(
    db: AsyncSession,
    dispatcher: CurrentUser,
    request_id: int,
    payload: AssignMasterIn,
) -> Request:
    """Назначает или повторно назначает мастера и плановый срок на заявку своей УК."""
    company_id = _require_dispatcher_company(dispatcher)

    req = await db.scalar(select(Request).where(Request.request_id == request_id))
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )
    if req.company_id != company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к заявке другой управляющей компании",
        )
    if req.status_code not in {"accepted", "returned", "master_assigned"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Нельзя назначить мастера для заявки в статусе «{req.status_code}»",
        )

    master = await db.scalar(select(AppUser).where(AppUser.user_id == payload.master_id))
    if master is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Выбранный мастер не найден",
        )
    if master.role_code != "master":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Указанный пользователь не является мастером",
        )
    if master.company_id != company_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Выбранный мастер относится к другой управляющей компании",
        )

    old_status = req.status_code
    master_name = master.full_name or master.phone
    req.master_id = master.user_id
    req.deadline_at = payload.deadline_at
    req.status_code = "master_assigned"
    deadline_str = format_deadline(req.deadline_at)

    history_comment = (
        f"Повторное назначение после возврата: мастер {master_name}, срок: {deadline_str}"
        if old_status == "returned"
        else f"Назначен мастер {master_name}, срок: {deadline_str}"
    )

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code=old_status,
            to_status_code="master_assigned",
            actor_id=dispatcher.user_id,
            comment=history_comment,
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code="master_assigned",
            message_text=format_status_notification(
                status_code="master_assigned",
                request_number=req.request_number,
                master_name=master_name,
                deadline_display=deadline_str,
            ),
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[DISPATCHER] Заявка %s: %s -> master_assigned (master_id=%s, deadline=%s)",
        req.request_number,
        old_status,
        master.user_id,
        deadline_str,
    )
    return req


async def reject_request_by_dispatcher(
    db: AsyncSession,
    dispatcher: CurrentUser,
    request_id: int,
    payload: RejectWorkIn_Dispatcher,
) -> Request:
    """
    Отклонение ошибочно направленной заявки диспетчером своей УК (US-D8, Р2):
    - доступно только диспетчеру той же УК (403 на чужую УК);
    - допустимо только из статуса accepted («Принята», до назначения мастера -> иначе 409);
    - сохраняет причину из Д6 в history.comment, переводит заявку в rejected
      и ставит уведомление жителю через функцию из Д5.
    """
    company_id = _require_dispatcher_company(dispatcher)

    req = await db.scalar(select(Request).where(Request.request_id == request_id))
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заявка не найдена",
        )
    if req.company_id != company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к заявке другой управляющей компании",
        )
    if req.status_code != "accepted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Отклонить заявку можно только из статуса «Принята» до назначения мастера",
        )

    old_status = req.status_code
    req.status_code = "rejected"

    notification_text = format_status_notification(
        status_code="rejected",
        request_number=req.request_number,
        rejected_reason=payload.reason,
    )

    try:
        history_entry = RequestStatusHistory(
            request_id=req.request_id,
            from_status_code=old_status,
            to_status_code="rejected",
            actor_id=dispatcher.user_id,
            comment=payload.reason,
        )
        db.add(history_entry)

        enqueue_notification(
            db=db,
            request_id=req.request_id,
            recipient_id=req.resident_id,
            status_code="rejected",
            message_text=notification_text,
        )

        await db.commit()
        await db.refresh(req)
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[DISPATCHER] Заявка %s отклонена диспетчером user_id=%s, причина: %s",
        req.request_number,
        dispatcher.user_id,
        payload.reason,
    )
    return req