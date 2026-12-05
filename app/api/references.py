from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.references import ProblemCategory, RequestStatus
from app.schemas.common import RequestStatusCode
from app.schemas.references import (
    CategoryReferenceItem,
    HouseReferenceItem,
    StatusReferenceItem,
)
from app.services.profile_service import search_houses

router = APIRouter(prefix="/references", tags=["Справочники"])


@router.get(
    "/statuses",
    response_model=list[StatusReferenceItem],
    summary="Получить перечень всех статусов заявки",
    description="Доступ: все пользователи. Возвращает статусы жизненного цикла заявки из БД.",
)
async def get_statuses(db: AsyncSession = Depends(get_db)) -> list[StatusReferenceItem]:
    rows = (await db.scalars(select(RequestStatus))).all()
    return [
        StatusReferenceItem(
            status_code=RequestStatusCode(row.status_code),
            name=row.name,
            description=row.description,
        )
        for row in rows
    ]


@router.get(
    "/categories",
    response_model=list[CategoryReferenceItem],
    summary="Получить активные категории проблем",
    description="Доступ: все пользователи. Возвращает активные категории из БД.",
)
async def get_categories(
    db: AsyncSession = Depends(get_db),
) -> list[CategoryReferenceItem]:
    rows = (
        await db.scalars(
            select(ProblemCategory)
            .where(ProblemCategory.is_active.is_(True))
            .order_by(ProblemCategory.category_id.asc())
        )
    ).all()
    return [
        CategoryReferenceItem(
            category_id=row.category_id,
            name=row.name,
            is_active=row.is_active,
        )
        for row in rows
    ]


@router.get(
    "/houses",
    response_model=list[HouseReferenceItem],
    summary="Поиск домов по адресу в справочнике",
    description=(
        "Доступ: все пользователи.\n\n"
        "Ищет дома по подстроке адреса `q` (без учёта регистра). "
        "Если `q` не передан — возвращает первые дома из справочника. "
        "Если подходящих домов нет — возвращает пустой список `[]`."
    ),
)
async def get_houses(
    q: str | None = Query(
        default=None,
        max_length=255,
        description="Строка поиска по адресу (например, «Ленина»)",
    ),
    only_with_company: bool = Query(
        default=False,
        description="Если true — показывать только дома с привязанной УК",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> list[HouseReferenceItem]:
    houses = await search_houses(
        db=db,
        query=q,
        only_with_company=only_with_company,
        limit=limit,
    )
    return [
        HouseReferenceItem(
            house_id=h.house_id,
            address=h.address,
            company_id=h.company_id,
            company_name=h.company.name if h.company else None,
            has_company=h.company_id is not None,
        )
        for h in houses
    ]