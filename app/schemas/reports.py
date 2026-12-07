from datetime import date, datetime
from pydantic import BaseModel
from app.schemas.common import RequestStatusCode


class GisReportRowOut(BaseModel):
    request_number: str
    address: str
    apartment: str
    category_name: str
    status: RequestStatusCode
    status_name: str
    created_at: datetime
    closed_at: datetime | None = None


class GisReportPreviewOut(BaseModel):
    company_id: int
    company_name: str
    period_label: str
    start_date: date
    end_date: date
    total_requests: int
    unclosed_requests: int
    requires_review: bool
    warning: str | None = None
    rows: list[GisReportRowOut]