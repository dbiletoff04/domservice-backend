from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.schemas.common import RequestStatusCode, STATUS_NAMES, standard_error_responses
from app.schemas.requests import (
    CompleteTaskIn,
    MasterTaskItemOut,
    RequestStatusActionOut,
)
from app.services.master_service import complete_master_task, list_master_tasks
from app.services.request_service import format_deadline

router = APIRouter(prefix="/master", tags=["Мастер (F-07, F-09)"])


@router.get(
    "/tasks",
    response_model=list[MasterTaskItemOut],
    responses=standard_error_responses(401, 403),
    summary="Список задач, назначенных текущему мастеру",
    description=(
        "**Доступ:** `master`.\n\n"
        "Возвращает назначенные этому мастеру заявки с адресом, описанием, сроком, "
        "телефоном жителя, контактными данными на месте (если заявка по другому адресу) "
        "и информацией о возврате (`is_returned`, `return_comment`)."
    ),
)
async def get_master_tasks(
    status_filter: RequestStatusCode | None = Query(default=None, alias="status"),
    user: CurrentUser = Depends(require_roles("master")),
    db: AsyncSession = Depends(get_db),
) -> list[MasterTaskItemOut]:
    rows = await list_master_tasks(
        db=db,
        master=user,
        status_filter=status_filter.value if status_filter else None,
    )
    result: list[MasterTaskItemOut] = []
    for req in rows:
        sorted_history = sorted(req.history, key=lambda h: h.changed_at)
        returned_entries = [
            h for h in sorted_history if h.to_status_code == "returned"
        ]
        is_returned = len(returned_entries) > 0
        return_comment = returned_entries[-1].comment if returned_entries else None

        result.append(
            MasterTaskItemOut(
                request_id=req.request_id,
                request_number=req.request_number,
                category_name=req.category.name if req.category else "",
                address=req.address,
                apartment=req.apartment,
                description=req.description,
                resident_phone=req.resident.phone if req.resident else "",
                is_alternate_address=req.is_alternate_address,
                contact_name=req.contact_name,
                contact_phone=req.contact_phone,
                status=RequestStatusCode(req.status_code),
                status_name=(
                    req.status.name
                    if req.status
                    else STATUS_NAMES[RequestStatusCode(req.status_code)]
                ),
                is_returned=is_returned,
                return_comment=return_comment,
                deadline_at=req.deadline_at,
                deadline_display=format_deadline(req.deadline_at),
            )
        )
    return result


@router.patch(
    "/tasks/{request_id}/complete",
    response_model=RequestStatusActionOut,
    responses=standard_error_responses(401, 403, 404, 409),
    summary="Отметить заявку выполненной",
    description=(
        "**Доступ:** `master` (только по назначенной ему заявке из статуса `master_assigned`).\n\n"
        "Переводит заявку в статус `pending_confirmation` («Ожидает подтверждения»), "
        "записывает событие в историю и ставит уведомление жителю в очередь."
    ),
)
async def complete_task(
    request_id: int,
    payload: CompleteTaskIn = Body(default_factory=CompleteTaskIn),
    user: CurrentUser = Depends(require_roles("master")),
    db: AsyncSession = Depends(get_db),
) -> RequestStatusActionOut:
    updated = await complete_master_task(
        db=db,
        master=user,
        request_id=request_id,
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