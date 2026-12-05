import logging

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.references import House
from app.models.user import AppUser
from app.schemas.auth import UpdateProfileAddressIn, UserProfile
from app.schemas.common import UserRoleCode

logger = logging.getLogger("domservice.profile")


def build_user_profile(user: AppUser) -> UserProfile:
    house = user.profile_house if user.profile_house_id else None
    return UserProfile(
        user_id=user.user_id,
        phone=user.phone,
        full_name=user.full_name,
        role=UserRoleCode(user.role_code),
        company_id=user.company_id,
        profile_house_id=user.profile_house_id,
        profile_address=house.address if house else None,
        profile_apartment=user.profile_apartment,
        profile_company_id=house.company_id if house else None,
        profile_company_name=house.company.name if house and house.company else None,
        consent_at=user.consent_at,
    )


async def search_houses(
    db: AsyncSession,
    query: str | None = None,
    only_with_company: bool = False,
    limit: int = 20,
) -> list[House]:
    stmt = select(House).options(selectinload(House.company))
    if only_with_company:
        stmt = stmt.where(House.company_id.is_not(None))
    if query is not None and query.strip():
        cleaned = query.strip()
        stmt = stmt.where(House.address.ilike(f"%{cleaned}%"))

    stmt = stmt.order_by(House.address.asc()).limit(limit)
    return list((await db.scalars(stmt)).all())


async def get_user_profile(db: AsyncSession, user_id: int) -> UserProfile:
    user = await db.scalar(
        select(AppUser)
        .options(selectinload(AppUser.profile_house).selectinload(House.company))
        .where(AppUser.user_id == user_id)
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Пользователь не найден",
        )
    return build_user_profile(user)


async def update_profile_address(
    db: AsyncSession,
    user_id: int,
    payload: UpdateProfileAddressIn,
) -> UserProfile:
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

    user = await db.scalar(select(AppUser).where(AppUser.user_id == user_id))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Пользователь не найден",
        )

    user.profile_house_id = house.house_id
    user.profile_apartment = payload.apartment
    await db.commit()

    updated = await get_user_profile(db, user_id)
    logger.info(
        "[PROFILE] Обновлён адрес профиля user_id=%s: house_id=%s (%s), кв. %s",
        user_id,
        house.house_id,
        house.address,
        payload.apartment,
    )
    return updated