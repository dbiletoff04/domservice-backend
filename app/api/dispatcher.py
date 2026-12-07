from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.schemas.common import RequestStatusCode, STATUS_NAMES, standard_error_responses
from app.schemas.requests import (
    AssignMasterIn,
    DispatcherCreateRequestIn,
    DispatcherRequestItemOut,
    MasterOptionOut,
    RejectWorkIn_Dispatcher,
    RequestCreatedOut,
    RequestStatusActionOut,
)
from app.services.dispatcher_service import (
    assign_master_to_request,
    create_request_by_phone,
    list_uk_masters,
    list_uk_requests,
    reject_request_by_dispatcher,
)
from app.services.request_service import format_deadline

router = APIRouter(prefix="/dispatcher", tags=["Диспетчер УК (F-06, F-09)"])


@router.get(
    "/requests",
    response_model=list[DispatcherRequestItemOut],
    responses=standard_error_responses(401, 403),
    summary="Реестр заявок своей УК (включая возвращённые)",
    description=(
        "**Доступ:** `dispatcher`.\n\n"
        "Возвращает заявки только управляющей компании текущего диспетчера "
        "(с отметкой `is_returned` и причиной возврата `return_comment` из истории). "
        "Для списка «Возвращённые» передайте `?status=returned`."
    ),
)
async def get_dispatcher_requests(
    status_filter: RequestStatusCode | None = Query(default=None, alias="status"),
    user: CurrentUser = Depends(require_roles("dispatcher")),
    db: AsyncSession = Depends(get_db),
) -> list[DispatcherRequestItemOut]:
    rows = await list_uk_requests(
        db=db,
        dispatcher=user,
        status_filter=status_filter.value if status_filter else None,
    )
    result: list[DispatcherRequestItemOut] = []
    for req in rows:
        sorted_history = sorted(req.history, key=lambda h: h.changed_at)
        last_comment = sorted_history[-1].comment if sorted_history else None
        returned_entries = [
            h for h in sorted_history if h.to_status_code == "returned"
        ]
        is_returned = len(returned_entries) > 0
        return_comment = returned_entries[-1].comment if returned_entries else None
        rejected_entries = [
            h for h in sorted_history if h.to_status_code == "rejected"
        ]
        rejection_reason = (
            rejected_entries[-1].comment
            if req.status_code == "rejected" and rejected_entries
            else None
        )
        master_name = (
            (req.master.full_name or req.master.phone) if req.master else None
        )
        result.append(
            DispatcherRequestItemOut(
                request_id=req.request_id,
                request_number=req.request_number,
                category_name=req.category.name if req.category else "",
                house_id=req.house_id,
                address=req.address,
                apartment=req.apartment,
                company_id=req.company_id,
                company_name=req.company.name if req.company else "",
                is_alternate_address=req.is_alternate_address,
                status=RequestStatusCode(req.status_code),
                status_name=(
                    req.status.name
                    if req.status
                    else STATUS_NAMES[RequestStatusCode(req.status_code)]
                ),
                rejection_reason=rejection_reason,
                deadline_at=req.deadline_at,
                deadline_display=format_deadline(req.deadline_at),
                created_at=req.created_at,
                resident_phone=req.resident.phone if req.resident else None,
                contact_name=req.contact_name,
                contact_phone=req.contact_phone,
                master_id=req.master_id,
                master_name=master_name,
                is_returned=is_returned,
                return_comment=return_comment,
                last_comment=last_comment,
            )
        )
    return result


@router.get(
    "/masters",
    response_model=list[MasterOptionOut],
    responses=standard_error_responses(401, 403),
    summary="Список мастеров своей УК",
    description="**Доступ:** `dispatcher`. Возвращает мастеров только своей управляющей компании.",
)
async def get_dispatcher_masters(
    user: CurrentUser = Depends(require_roles("dispatcher")),
    db: AsyncSession = Depends(get_db),
) -> list[MasterOptionOut]:
    masters = await list_uk_masters(db=db, dispatcher=user)
    return [
        MasterOptionOut(
            user_id=m.user_id,
            full_name=m.full_name,
            phone=m.phone,
            company_id=m.company_id,
        )
        for m in masters
        if m.company_id is not None
    ]


@router.post(
    "/requests",
    response_model=RequestCreatedOut,
    status_code=status.HTTP_201_CREATED,
    responses=standard_error_responses(400, 401, 403, 404),
    summary="Зарегистрировать заявку по телефонному звонку",
    description=(
        "**Доступ:** `dispatcher`.\n\n"
        "Регистрирует заявку от имени жителя по выбранному дому своей УК, "
        "сохраняет снимок адреса и контактов, записывает историю и ставит СМС-подтверждение в очередь."
    ),
)
async def create_request_by_phone_endpoint(
    payload: DispatcherCreateRequestIn,
    user: CurrentUser = Depends(require_roles("dispatcher")),
    db: AsyncSession = Depends(get_db),
) -> RequestCreatedOut:
    created = await create_request_by_phone(
        db=db,
        dispatcher=user,
        payload=payload,
    )
    return RequestCreatedOut(
        request_id=created.request_id,
        request_number=created.request_number,
        house_id=created.house_id,
        address=created.address,
        apartment=created.apartment,
        company_id=created.company_id,
        company_name=created.company.name if created.company else "",
        is_alternate_address=created.is_alternate_address,
        contact_name=created.contact_name,
        contact_phone=created.contact_phone,
        status=RequestStatusCode(created.status_code),
        status_name=STATUS_NAMES[RequestStatusCode(created.status_code)],
        deadline_display=format_deadline(created.deadline_at),
        created_at=created.created_at,
        message="Заявка зарегистрирована диспетчером",
    )


@router.patch(
    "/requests/{request_id}/assign",
    response_model=RequestStatusActionOut,
    responses=standard_error_responses(400, 401, 403, 404, 409),
    summary="Назначить или переназначить мастера и срок выполнения",
    description=(
        "**Доступ:** `dispatcher`.\n\n"
        "Разрешено из статусов `accepted`, `returned` (повторное назначение) и `master_assigned`. "
        "Проверяет, что заявка и мастер относятся к УК диспетчера."
    ),
)
async def assign_master(
    request_id: int,
    payload: AssignMasterIn,
    user: CurrentUser = Depends(require_roles("dispatcher")),
    db: AsyncSession = Depends(get_db),
) -> RequestStatusActionOut:
    updated = await assign_master_to_request(
        db=db,
        dispatcher=user,
        request_id=request_id,
        payload=payload,
    )
    return RequestStatusActionOut(
        request_id=updated.request_id,
        request_number=updated.request_number,
        status=RequestStatusCode(updated.status_code),
        status_name=STATUS_NAMES[RequestStatusCode(updated.status_code)],
        master_id=updated.master_id,
        deadline_at=updated.deadline_at,
        deadline_display=format_deadline(updated.deadline_at),
    )


@router.patch(
    "/requests/{request_id}/reject",
    response_model=RequestStatusActionOut,
    responses=standard_error_responses(401, 403, 404, 409),
    summary="Отклонить заявку диспетчером (US-D8)",
    description=(
        "**Доступ:** `dispatcher` (только по заявке своей УК из статуса `accepted` до назначения мастера).\n\n"
        "Проверяет обязательную причину по схеме `RejectWorkIn_Dispatcher` (Д6), "
        "переводит заявку в статус `rejected` («Отклонена»), сохраняет причину в истории "
        "и ставит уведомление жителю через функцию Д5."
    ),
)
async def reject_request_dispatcher(
    request_id: int,
    payload: RejectWorkIn_Dispatcher,
    user: CurrentUser = Depends(require_roles("dispatcher")),
    db: AsyncSession = Depends(get_db),
) -> RequestStatusActionOut:
    updated = await reject_request_by_dispatcher(
        db=db,
        dispatcher=user,
        request_id=request_id,
        payload=payload,
    )
    return RequestStatusActionOut(
        request_id=updated.request_id,
        request_number=updated.request_number,
        status=RequestStatusCode(updated.status_code),
        status_name=STATUS_NAMES[RequestStatusCode(updated.status_code)],
        master_id=updated.master_id,
        deadline_at=updated.deadline_at,
        deadline_display=format_deadline(updated.deadline_at),
        comment=payload.reason,
    )