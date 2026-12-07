from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.schemas.common import standard_error_responses
from app.schemas.reports import GisReportPreviewOut
from app.services.manager_service import build_gis_report, render_gis_report_csv

router = APIRouter(prefix="/manager", tags=["Руководитель УК (F-10)"])


@router.get(
    "/reports/gis",
    response_model=GisReportPreviewOut,
    responses=standard_error_responses(400, 401, 403),
    summary="Сформировать отчёт для ГИС ЖКХ за период",
    description=(
        "**Доступ:** только `manager`.\n\n"
        "Отбирает заявки **только управляющей компании руководителя** за выбранный период, "
        "подсчитывает показатели через функцию `check_requests` (Д7) и поддерживает "
        "предпросмотр (`format=json`) или выгрузку файла (`format=csv`)."
    ),
)
async def export_gis_report(
    period_type: Literal["month", "quarter", "year"] = Query(default="quarter"),
    start_date: date | None = Query(
        default=None,
        description="Дата начала периода (YYYY-MM-DD); если не указана — вычисляется по period_type",
    ),
    end_date: date | None = Query(
        default=None,
        description="Дата окончания периода (YYYY-MM-DD); если не указана — вычисляется по period_type",
    ),
    output_format: Literal["json", "csv"] = Query(default="json", alias="format"),
    user: CurrentUser = Depends(require_roles("manager")),
    db: AsyncSession = Depends(get_db),
):
    report = await build_gis_report(
        db=db,
        manager=user,
        period_type=period_type,
        start_date=start_date,
        end_date=end_date,
    )

    if output_format == "csv":
        csv_bytes = render_gis_report_csv(report)
        filename = f"gis_report_{report.start_date}_{report.end_date}.csv"
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Report-Total": str(report.total_requests),
                "X-Report-Unclosed": str(report.unclosed_requests),
                "X-Report-Requires-Review": str(report.requires_review).lower(),
            },
        )

    return report