from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.schemas.common import RequestStatusCode


class CreateRequestIn(BaseModel):
    house_id: int = Field(..., ge=1, description="ID дома из справочника /api/references/houses")
    apartment: str = Field(..., description="Номер квартиры (не пустой, до 16 символов)")
    category_id: int = Field(..., ge=1, description="ID категории проблемы")
    description: str = Field(..., description="Описание проблемы (не пустое, до 1000 символов)")
    is_alternate_address: bool = Field(
        default=False,
        description="Признак подачи заявки по адресу, отличному от адреса профиля",
    )
    contact_name: str | None = Field(
        default=None,
        max_length=128,
        description="Имя контактного лица на месте (обязательно, если адрес отличается от профиля)",
    )
    contact_phone: str | None = Field(
        default=None,
        max_length=20,
        description="Телефон контактного лица на месте (обязательно, если адрес отличается от профиля)",
    )

    @field_validator("apartment")
    @classmethod
    def validate_apartment(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Укажите номер квартиры")
        if len(cleaned) > 16:
            raise ValueError("Номер квартиры слишком длинный (максимум 16 символов)")
        return cleaned

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Опишите проблему")
        if len(cleaned) < 3:
            raise ValueError("Описание проблемы слишком короткое (минимум 3 символа)")
        if len(cleaned) > 1000:
            raise ValueError("Описание проблемы слишком длинное (максимум 1000 символов)")
        return cleaned

    @field_validator("contact_name")
    @classmethod
    def validate_contact_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "house_id": 1,
                "apartment": "42",
                "category_id": 1,
                "description": "Протекает кран на кухне под раковиной",
                "is_alternate_address": False,
                "contact_name": None,
                "contact_phone": None,
            }
        }
    )


class DispatcherCreateRequestIn(CreateRequestIn):
    phone: str = Field(..., min_length=1, max_length=20, description="Телефон звонящего жителя")
    resident_name: str | None = Field(
        default=None,
        max_length=128,
        description="ФИО жителя (если обращается впервые по телефону)",
    )

    @field_validator("resident_name")
    @classmethod
    def validate_resident_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "phone": "79001112233",
                "resident_name": "Иванов Иван",
                "house_id": 1,
                "apartment": "42",
                "category_id": 1,
                "description": "Заявка принята по телефону: свищ на трубе",
                "is_alternate_address": False,
                "contact_name": None,
                "contact_phone": None,
            }
        }
    )


class RequestCreatedOut(BaseModel):
    request_id: int
    request_number: str
    house_id: int
    address: str
    apartment: str
    company_id: int
    company_name: str
    is_alternate_address: bool = False
    contact_name: str | None = None
    contact_phone: str | None = None
    status: RequestStatusCode
    status_name: str
    deadline_display: str = "Уточняется"
    created_at: datetime
    message: str = "Заявка принята"


class RequestSummaryOut(BaseModel):
    request_id: int
    request_number: str
    category_name: str
    house_id: int
    address: str
    apartment: str
    company_id: int
    company_name: str
    is_alternate_address: bool = False
    status: RequestStatusCode
    status_name: str
    rejection_reason: str | None = Field(
        default=None,
        description="Причина отклонения (заполнена, если статус «Отклонена»)",
    )
    deadline_at: datetime | None = None
    deadline_display: str
    created_at: datetime


class StatusHistoryItemOut(BaseModel):
    history_id: int
    from_status: RequestStatusCode | None = None
    to_status: RequestStatusCode
    to_status_name: str
    actor_name: str
    comment: str | None = None
    changed_at: datetime


class RequestDetailOut(BaseModel):
    request_id: int
    request_number: str
    house_id: int
    address: str
    apartment: str
    company_id: int
    company_name: str
    is_alternate_address: bool = False
    contact_name: str | None = None
    contact_phone: str | None = None
    category_id: int
    category_name: str
    description: str
    status: RequestStatusCode
    status_name: str
    rejection_reason: str | None = Field(
        default=None,
        description="Причина отклонения диспетчером (заполнена для статуса «Отклонена»)",
    )
    master_name: str | None = None
    resident_phone: str | None = Field(
        default=None, description="Телефон жителя (передаётся мастеру и диспетчеру)"
    )
    deadline_at: datetime | None = None
    deadline_display: str
    created_at: datetime
    updated_at: datetime
    history: list[StatusHistoryItemOut]


class ConfirmWorkIn(BaseModel):
    resolution: Literal["accepted"] = "accepted"


class RejectWorkIn(BaseModel):
    comment: str = Field(
        ...,
        min_length=3,
        max_length=500,
        description="Обязательный комментарий: что именно не решено",
    )

    @field_validator("comment", mode="before")
    @classmethod
    def trim_comment(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    model_config = ConfigDict(
        json_schema_extra={"example": {"comment": "Кран всё ещё подтекает после ухода мастера"}}
    )


class RejectWorkIn_Dispatcher(BaseModel):
    reason: str = Field(
        ...,
        min_length=3,
        max_length=500,
        description="Обязательная причина: почему заявка была отклонена",
    )
    comment: str | None = Field(
        default=None,
        min_length=3,
        max_length=500,
        description="Дополнительный комментарий (опционально)",
    )

    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("comment", mode="before")
    @classmethod
    def trim_comment(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    model_config = ConfigDict(
        json_schema_extra={"example": {"reason": "Дом обслуживает другая УК"}}
    )


class AssignMasterIn(BaseModel):
    master_id: int = Field(..., ge=1, description="ID мастера своей УК")
    deadline_at: datetime | None = Field(
        default=None, description="Плановый срок выполнения (если не задан — «Уточняется»)"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "master_id": 4,
                "deadline_at": "2026-12-02T12:00:00+03:00",
            }
        }
    )


class CompleteTaskIn(BaseModel):
    status: Literal["completed"] = "completed"


class RequestStatusActionOut(BaseModel):
    request_id: int
    request_number: str
    status: RequestStatusCode
    status_name: str
    master_id: int | None = None
    deadline_at: datetime | None = None
    deadline_display: str | None = None
    comment: str | None = None


class DispatcherRequestItemOut(RequestSummaryOut):
    resident_phone: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    master_id: int | None = None
    master_name: str | None = None
    is_returned: bool = False
    return_comment: str | None = None
    last_comment: str | None = None


class MasterOptionOut(BaseModel):
    user_id: int
    full_name: str | None = None
    phone: str
    company_id: int


class MasterTaskItemOut(BaseModel):
    request_id: int
    request_number: str
    category_name: str
    address: str
    apartment: str
    description: str
    resident_phone: str
    is_alternate_address: bool = False
    contact_name: str | None = None
    contact_phone: str | None = None
    status: RequestStatusCode
    status_name: str
    is_returned: bool = False
    return_comment: str | None = None
    deadline_at: datetime | None = None
    deadline_display: str


# TEMPORARY (ЛР6): схемы временной смены статуса до реализации рабочего места диспетчера в ЛР7
class DemoChangeStatusIn(BaseModel):
    status: RequestStatusCode = Field(..., description="Новый статус заявки")
    deadline_at: datetime | None = Field(
        default=None,
        description="Опционально: установить ориентировочный срок (удобно для статуса master_assigned)",
    )
    comment: str | None = Field(
        default=None,
        max_length=500,
        description="Опциональный комментарий для истории статусов",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "master_assigned",
                "deadline_at": "2026-11-12T12:00:00+03:00",
                "comment": "Демонстрация смены статуса (в ЛР7 заменит диспетчер)",
            }
        }
    )


class DemoChangeStatusOut(BaseModel):
    request_id: int
    request_number: str
    old_status: RequestStatusCode
    new_status: RequestStatusCode
    new_status_name: str
    deadline_display: str
    notification_queued: bool = True
    notification_text: str
    note: str = "Временная функция демонстрации для ЛР6 (в ЛР7 заменяется рабочим местом диспетчера)"