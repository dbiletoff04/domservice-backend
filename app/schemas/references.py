from pydantic import BaseModel, Field
from app.schemas.common import RequestStatusCode


class StatusReferenceItem(BaseModel):
    status_code: RequestStatusCode
    name: str
    description: str


class CategoryReferenceItem(BaseModel):
    category_id: int
    name: str
    is_active: bool = True


class HouseReferenceItem(BaseModel):
    house_id: int
    address: str
    company_id: int | None = Field(
        default=None,
        description="ID обслуживающей УК (может быть null, если дом не привязан к УК)",
    )
    company_name: str | None = Field(
        default=None,
        description="Название обслуживающей УК для отображения на экране",
    )
    has_company: bool = Field(
        ...,
        description="True, если у дома есть действующая привязка к УК",
    )