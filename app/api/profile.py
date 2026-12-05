from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user, require_roles
from app.schemas.auth import UpdateProfileAddressIn, UserProfile
from app.schemas.common import standard_error_responses
from app.services.profile_service import get_user_profile, update_profile_address

router = APIRouter(prefix="/profile", tags=["Профиль жителя и адрес (US-1.4, US-1.5)"])


@router.get(
    "",
    response_model=UserProfile,
    responses=standard_error_responses(401),
    summary="Получить профиль пользователя вместе с адресом",
    description=(
        "**Доступ:** `resident`, `dispatcher`, `master`, `manager`.\n\n"
        "Возвращает данные пользователя и сохранённые `profile_house_id`, `profile_address`, "
        "`profile_apartment`, `profile_company_id`, `profile_company_name` (или `null`, если адрес ещё не заполнен)."
    ),
)
async def get_profile(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserProfile:
    return await get_user_profile(db=db, user_id=user.user_id)


@router.put(
    "/address",
    response_model=UserProfile,
    responses=standard_error_responses(401, 403, 404),
    summary="Сохранить или изменить адрес профиля жителя",
    description=(
        "**Доступ:** `resident`.\n\n"
        "Привязывает профиль к дому из справочника (`house_id`) и сохраняет номер квартиры (`apartment`). "
        "Используется как при первичном заполнении адреса (`US-1.4`), так и при смене адреса профиля (`US-1.5`)."
    ),
)
async def set_profile_address(
    payload: UpdateProfileAddressIn,
    user: CurrentUser = Depends(require_roles("resident")),
    db: AsyncSession = Depends(get_db),
) -> UserProfile:
    return await update_profile_address(
        db=db,
        user_id=user.user_id,
        payload=payload,
    )