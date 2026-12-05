from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import Base, async_session_factory, engine
from app.models import (  # noqa: F401
    AppUser,
    House,
    ManagementCompany,
    Notification,
    ProblemCategory,
    Request,
    RequestStatus,
    RequestStatusHistory,
    UserRole,
)


SEED_ROLES = [
    {
        "role_code": "resident",
        "name": "Житель",
        "description": "Подаёт заявки, смотрит статусы, получает уведомления, подтверждает или возвращает работу",
    },
    {
        "role_code": "dispatcher",
        "name": "Диспетчер",
        "description": "Регистрирует заявки по звонку, назначает мастера и срок, отклоняет и обрабатывает возвраты",
    },
    {
        "role_code": "master",
        "name": "Мастер",
        "description": "Видит назначенные заявки, отмечает выполнение",
    },
    {
        "role_code": "manager",
        "name": "Руководитель УК",
        "description": "Формирует отчёт для ГИС ЖКХ",
    },
]

SEED_STATUSES = [
    {
        "status_code": "accepted",
        "name": "Принята",
        "description": "Заявка создана жителем или диспетчером",
    },
    {
        "status_code": "master_assigned",
        "name": "Мастер назначен",
        "description": "Назначены мастер и ориентировочный срок; после возврата выполняется заново",
    },
    {
        "status_code": "pending_confirmation",
        "name": "Ожидает подтверждения",
        "description": "Мастер отметил работу выполненной, ожидается ответ жителя",
    },
    {
        "status_code": "closed",
        "name": "Закрыта",
        "description": "Житель подтвердил выполнение работ",
    },
    {
        "status_code": "returned",
        "name": "Возвращена",
        "description": "Житель сообщил, что проблема не решена; комментарий сохранён в истории",
    },
    {
        "status_code": "rejected",
        "name": "Отклонена",
        "description": "Диспетчер отклонил ошибочно направленную заявку с обязательной причиной",
    },
]

SEED_COMPANIES = [
    {
        "name": "УК «Домсервис» (пилот)",
        "contact_phone": "+78443000000",
    },
    {
        "name": "УК «Волга-Сервис»",
        "contact_phone": "+78443000002",
    },
]

SEED_CATEGORIES = [
    {"name": "Сантехника", "is_active": True},
    {"name": "Электрика", "is_active": True},
    {"name": "Отопление", "is_active": True},
    {"name": "Водоснабжение", "is_active": True},
    {"name": "Лифт", "is_active": True},
    {"name": "Другое", "is_active": True},
]


async def init_db() -> None:
    """Создаёт таблицы, мигрирует существующую БД к схеме Р2 и наполняет справочники."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

        await conn.execute(
            text(
                "ALTER TABLE app_user "
                "ADD COLUMN IF NOT EXISTS profile_house_id INTEGER REFERENCES house(house_id) ON UPDATE CASCADE ON DELETE SET NULL, "
                "ADD COLUMN IF NOT EXISTS profile_apartment VARCHAR(16)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_app_user_profile_house_id ON app_user(profile_house_id)"
            )
        )

        await conn.execute(
            text("ALTER TABLE request ADD COLUMN IF NOT EXISTS submission_key UUID")
        )
        await conn.execute(
            text(
                "ALTER TABLE request ADD COLUMN IF NOT EXISTS submission_fingerprint VARCHAR(64)"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE request "
                "ADD COLUMN IF NOT EXISTS house_id INTEGER REFERENCES house(house_id) ON UPDATE CASCADE ON DELETE RESTRICT, "
                "ADD COLUMN IF NOT EXISTS is_alternate_address BOOLEAN NOT NULL DEFAULT FALSE, "
                "ADD COLUMN IF NOT EXISTS contact_name VARCHAR(128), "
                "ADD COLUMN IF NOT EXISTS contact_phone VARCHAR(20)"
            )
        )
        await conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_request_house_id ON request(house_id)")
        )
        await conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_request_resident_submission_key "
                "ON request (resident_id, submission_key) "
                "WHERE submission_key IS NOT NULL"
            )
        )

        await conn.execute(
            text(
                "INSERT INTO house (address, company_id) "
                "SELECT DISTINCT ON (LOWER(TRIM(r.address))) TRIM(r.address), r.company_id "
                "FROM request r "
                "WHERE r.house_id IS NULL AND TRIM(r.address) <> '' "
                "AND NOT EXISTS ("
                "    SELECT 1 FROM house h WHERE LOWER(TRIM(h.address)) = LOWER(TRIM(r.address))"
                ") "
                "ON CONFLICT (address) DO NOTHING"
            )
        )
        await conn.execute(
            text(
                "UPDATE request r "
                "SET house_id = h.house_id "
                "FROM house h "
                "WHERE r.house_id IS NULL AND LOWER(TRIM(r.address)) = LOWER(TRIM(h.address))"
            )
        )
        missing_house_cnt = await conn.scalar(
            text("SELECT COUNT(*) FROM request WHERE house_id IS NULL")
        )
        if missing_house_cnt == 0:
            await conn.execute(
                text("ALTER TABLE request ALTER COLUMN house_id SET NOT NULL")
            )

        await conn.execute(
            text(
                "DO $$ BEGIN "
                "ALTER TABLE request ADD CONSTRAINT chk_request_alternate_contacts "
                "CHECK ((NOT is_alternate_address) OR ("
                "contact_name IS NOT NULL AND length(trim(contact_name)) > 0 "
                "AND contact_phone IS NOT NULL AND length(trim(contact_phone)) > 0)); "
                "EXCEPTION WHEN duplicate_object THEN NULL; END $$;"
            )
        )
        await conn.execute(
            text(
                "DO $$ BEGIN "
                "ALTER TABLE request_status_history ADD CONSTRAINT chk_history_rejected_comment "
                "CHECK ((to_status_code <> 'rejected') OR ("
                "comment IS NOT NULL AND length(trim(comment)) > 0)); "
                "EXCEPTION WHEN duplicate_object THEN NULL; END $$;"
            )
        )

    async with async_session_factory() as session:
        await session.execute(
            pg_insert(UserRole)
            .values(SEED_ROLES)
            .on_conflict_do_nothing(index_elements=["role_code"])
        )
        await session.execute(
            pg_insert(RequestStatus)
            .values(SEED_STATUSES)
            .on_conflict_do_nothing(index_elements=["status_code"])
        )
        await session.execute(
            pg_insert(ManagementCompany)
            .values(SEED_COMPANIES)
            .on_conflict_do_nothing(index_elements=["name"])
        )
        await session.execute(
            pg_insert(ProblemCategory)
            .values(SEED_CATEGORIES)
            .on_conflict_do_nothing(index_elements=["name"])
        )
        await session.flush()

        uk1 = await session.scalar(
            select(ManagementCompany).where(
                ManagementCompany.name == "УК «Домсервис» (пилот)"
            )
        )
        uk2 = await session.scalar(
            select(ManagementCompany).where(
                ManagementCompany.name == "УК «Волга-Сервис»"
            )
        )
        uk1_id = uk1.company_id if uk1 else 1
        uk2_id = uk2.company_id if uk2 else uk1_id

        seed_houses = [
            {"address": "г. Волжский, ул. Ленина, д. 97", "company_id": uk1_id},
            {"address": "г. Волжский, ул. Мира, д. 15", "company_id": uk1_id},
            {"address": "г. Волжский, пр. Дружбы, д. 44", "company_id": uk2_id},
            {"address": "г. Волжский, ул. Спортивная, д. 3", "company_id": None},
        ]
        await session.execute(
            pg_insert(House)
            .values(seed_houses)
            .on_conflict_do_nothing(index_elements=["address"])
        )
        await session.flush()

        now = datetime.now(timezone.utc)
        users_count = await session.scalar(select(func.count(AppUser.user_id)))
        if users_count == 0:
            seed_users = [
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
                    "company_id": uk1_id,
                    "consent_at": now,
                },
                {
                    "phone": "79002223344",
                    "full_name": "Мастеров Алексей (Мастер 1)",
                    "role_code": "master",
                    "company_id": uk1_id,
                    "consent_at": now,
                },
                {
                    "phone": "79005556677",
                    "full_name": "Начальников Олег (Руководитель)",
                    "role_code": "manager",
                    "company_id": uk1_id,
                    "consent_at": now,
                },
            ]
            await session.execute(
                pg_insert(AppUser)
                .values(seed_users)
                .on_conflict_do_nothing(index_elements=["phone"])
            )

        # Гарантируем наличие тестовых сотрудников второй УК для проверки изоляции компаний
        uk2_staff = [
            {
                "phone": "79008889900",
                "full_name": "Козлова Елена (Диспетчер УК 2)",
                "role_code": "dispatcher",
                "company_id": uk2_id,
                "consent_at": now,
            },
            {
                "phone": "79008889911",
                "full_name": "Морозов Сергей (Мастер УК 2)",
                "role_code": "master",
                "company_id": uk2_id,
                "consent_at": now,
            },
        ]
        await session.execute(
            pg_insert(AppUser)
            .values(uk2_staff)
            .on_conflict_do_nothing(index_elements=["phone"])
        )

        await session.commit()