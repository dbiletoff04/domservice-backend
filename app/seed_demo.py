import asyncio
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import async_session_factory, engine
from app.core.init_db import init_db
from app.core.messages import format_status_notification
from app.models.references import House, ManagementCompany, ProblemCategory
from app.models.request import Notification, Request, RequestStatusHistory
from app.models.user import AppUser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("domservice.seed")


async def seed_demo_data() -> None:
    """Идемпотентно подготавливает тестовые дома, аккаунты 4 ролей и заявки во всех статусах."""
    await init_db()
    now = datetime.now(timezone.utc)

    async with async_session_factory() as db:
        uk1 = await db.scalar(
            select(ManagementCompany).where(
                ManagementCompany.name == "УК «Домсервис» (пилот)"
            )
        )
        uk2 = await db.scalar(
            select(ManagementCompany).where(
                ManagementCompany.name == "УК «Волга-Сервис»"
            )
        )
        assert uk1 is not None and uk2 is not None

        h1 = await db.scalar(
            select(House).where(House.address == "г. Волжский, ул. Ленина, д. 97")
        )
        h2 = await db.scalar(
            select(House).where(House.address == "г. Волжский, ул. Мира, д. 15")
        )
        h3 = await db.scalar(
            select(House).where(House.address == "г. Волжский, пр. Дружбы, д. 44")
        )
        h4 = await db.scalar(
            select(House).where(House.address == "г. Волжский, ул. Спортивная, д. 3")
        )
        assert h1 is not None and h2 is not None and h3 is not None and h4 is not None

        # Гарантируем наличие всех 7 тестовых аккаунтов по 4 ролям
        demo_users = [
            {
                "phone": "79001112233",
                "full_name": "Иванов Иван (Житель 1)",
                "role_code": "resident",
                "company_id": None,
                "consent_at": now,
            },
            {
                "phone": "79004445566",
                "full_name": "Петрова Анна (Житель 2)",
                "role_code": "resident",
                "company_id": None,
                "consent_at": now,
            },
            {
                "phone": "79007778899",
                "full_name": "Сидоров Петр (Диспетчер УК 1)",
                "role_code": "dispatcher",
                "company_id": uk1.company_id,
                "consent_at": now,
            },
            {
                "phone": "79008889900",
                "full_name": "Козлова Елена (Диспетчер УК 2)",
                "role_code": "dispatcher",
                "company_id": uk2.company_id,
                "consent_at": now,
            },
            {
                "phone": "79002223344",
                "full_name": "Мастеров Алексей (Мастер УК 1)",
                "role_code": "master",
                "company_id": uk1.company_id,
                "consent_at": now,
            },
            {
                "phone": "79008889911",
                "full_name": "Морозов Сергей (Мастер УК 2)",
                "role_code": "master",
                "company_id": uk2.company_id,
                "consent_at": now,
            },
            {
                "phone": "79005556677",
                "full_name": "Начальников Олег (Руководитель УК 1)",
                "role_code": "manager",
                "company_id": uk1.company_id,
                "consent_at": now,
            },
        ]
        await db.execute(
            pg_insert(AppUser)
            .values(demo_users)
            .on_conflict_do_nothing(index_elements=["phone"])
        )
        await db.flush()

        res1 = await db.scalar(select(AppUser).where(AppUser.phone == "79001112233"))
        res2 = await db.scalar(select(AppUser).where(AppUser.phone == "79004445566"))
        disp1 = await db.scalar(select(AppUser).where(AppUser.phone == "79007778899"))
        master1 = await db.scalar(select(AppUser).where(AppUser.phone == "79002223344"))
        assert res1 and res2 and disp1 and master1

        # Заполняем адрес профиля Жителю 1 (если ещё пусто); Житель 2 остаётся без адреса для теста US-1.4
        if res1.profile_house_id is None:
            res1.profile_house_id = h1.house_id
            res1.profile_apartment = "42"

        cat_plumbing = await db.scalar(
            select(ProblemCategory).where(ProblemCategory.name == "Сантехника")
        )
        cat_electric = await db.scalar(
            select(ProblemCategory).where(ProblemCategory.name == "Электрика")
        )
        cat_heating = await db.scalar(
            select(ProblemCategory).where(ProblemCategory.name == "Отопление")
        )
        assert cat_plumbing and cat_electric and cat_heating

        demo_specs = [
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000101"),
                "resident": res1,
                "house": h1,
                "apartment": "42",
                "category": cat_plumbing,
                "description": "Подтекает кран на кухне",
                "target_status": "accepted",
                "master": None,
                "deadline": None,
                "is_alt": False,
                "contact_name": None,
                "contact_phone": None,
                "extra_comment": None,
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000102"),
                "resident": res1,
                "house": h1,
                "apartment": "42",
                "category": cat_electric,
                "description": "Мигает свет в прихожей",
                "target_status": "master_assigned",
                "master": master1,
                "deadline": now + timedelta(days=1),
                "is_alt": False,
                "contact_name": None,
                "contact_phone": None,
                "extra_comment": None,
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000103"),
                "resident": res1,
                "house": h2,
                "apartment": "15",
                "category": cat_heating,
                "description": "Не греет батарея в комнате",
                "target_status": "pending_confirmation",
                "master": master1,
                "deadline": now + timedelta(hours=6),
                "is_alt": True,
                "contact_name": "Иванова Мария",
                "contact_phone": "79001234567",
                "extra_comment": None,
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000104"),
                "resident": res1,
                "house": h1,
                "apartment": "42",
                "category": cat_plumbing,
                "description": "Засор в ванной (выполнено)",
                "target_status": "closed",
                "master": master1,
                "deadline": now - timedelta(days=1),
                "is_alt": False,
                "contact_name": None,
                "contact_phone": None,
                "extra_comment": None,
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000105"),
                "resident": res1,
                "house": h1,
                "apartment": "42",
                "category": cat_plumbing,
                "description": "Протечка стояка в санузле",
                "target_status": "returned",
                "master": master1,
                "deadline": now - timedelta(hours=3),
                "is_alt": False,
                "contact_name": None,
                "contact_phone": None,
                "extra_comment": "После визита мастера течь осталась",
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000106"),
                "resident": res2,
                "house": h2,
                "apartment": "8",
                "category": cat_electric,
                "description": "Просьба заменить личный электросчётчик",
                "target_status": "rejected",
                "master": None,
                "deadline": None,
                "is_alt": False,
                "contact_name": None,
                "contact_phone": None,
                "extra_comment": "Внутриквартирные приборы учёта не входят в зону ответственности УК",
            },
            {
                "key": uuid.UUID("00000000-0000-4000-8000-000000000107"),
                "resident": res1,
                "house": h3,
                "apartment": "10",
                "category": cat_plumbing,
                "description": "Течь в подвале второго подъезда (другая УК)",
                "target_status": "accepted",
                "master": None,
                "deadline": None,
                "is_alt": True,
                "contact_name": "Сосед Сергей",
                "contact_phone": "79003332211",
                "extra_comment": None,
            },
        ]

        created_count = 0
        for spec in demo_specs:
            existing = await db.scalar(
                select(Request).where(Request.submission_key == spec["key"])
            )
            if existing is not None:
                continue

            req = Request(
                request_number=f"TMP-{secrets.token_hex(5)}",
                submission_key=spec["key"],
                resident_id=spec["resident"].user_id,
                company_id=spec["house"].company_id,
                house_id=spec["house"].house_id,
                category_id=spec["category"].category_id,
                address=spec["house"].address,
                apartment=spec["apartment"],
                is_alternate_address=spec["is_alt"],
                contact_name=spec["contact_name"],
                contact_phone=spec["contact_phone"],
                description=spec["description"],
                status_code=spec["target_status"],
                master_id=spec["master"].user_id if spec["master"] else None,
                deadline_at=spec["deadline"],
            )
            db.add(req)
            await db.flush()
            req.request_number = f"REQ-{req.request_id}"

            # Строим корректную цепочку истории до целевого статуса
            db.add(
                RequestStatusHistory(
                    request_id=req.request_id,
                    from_status_code=None,
                    to_status_code="accepted",
                    actor_id=spec["resident"].user_id,
                    comment="Тестовая заявка создана жителем",
                )
            )
            target = spec["target_status"]
            if target == "rejected":
                db.add(
                    RequestStatusHistory(
                        request_id=req.request_id,
                        from_status_code="accepted",
                        to_status_code="rejected",
                        actor_id=disp1.user_id,
                        comment=spec["extra_comment"],
                    )
                )
            elif target in {"master_assigned", "pending_confirmation", "closed", "returned"}:
                db.add(
                    RequestStatusHistory(
                        request_id=req.request_id,
                        from_status_code="accepted",
                        to_status_code="master_assigned",
                        actor_id=disp1.user_id,
                        comment=f"Назначен мастер {spec['master'].full_name}",
                    )
                )
            if target in {"pending_confirmation", "closed", "returned"}:
                db.add(
                    RequestStatusHistory(
                        request_id=req.request_id,
                        from_status_code="master_assigned",
                        to_status_code="pending_confirmation",
                        actor_id=spec["master"].user_id,
                        comment="Мастер отметил работу выполненной",
                    )
                )
            if target == "closed":
                db.add(
                    RequestStatusHistory(
                        request_id=req.request_id,
                        from_status_code="pending_confirmation",
                        to_status_code="closed",
                        actor_id=spec["resident"].user_id,
                        comment="Житель подтвердил выполнение работ",
                    )
                )
            elif target == "returned":
                db.add(
                    RequestStatusHistory(
                        request_id=req.request_id,
                        from_status_code="pending_confirmation",
                        to_status_code="returned",
                        actor_id=spec["resident"].user_id,
                        comment=spec["extra_comment"],
                    )
                )

            db.add(
                Notification(
                    request_id=req.request_id,
                    recipient_id=spec["resident"].user_id,
                    status_code=target,
                    message_text=format_status_notification(
                        status_code=target,
                        request_number=req.request_number,
                        master_name=spec["master"].full_name if spec["master"] else None,
                        deadline_display=(
                            spec["deadline"].strftime("%d.%m.%Y %H:%M")
                            if spec["deadline"]
                            else "Уточняется"
                        ),
                        rejected_reason=spec["extra_comment"] if target == "rejected" else None,
                    ),
                    state="sent",
                    attempts=1,
                    sent_at=now,
                )
            )
            created_count += 1

        await db.commit()
        logger.info("Готово! Новых демо-заявок добавлено: %s", created_count)


async def main() -> None:
    try:
        await seed_demo_data()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())