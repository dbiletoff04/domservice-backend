import calendar
import csv
import io
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import CurrentUser
from app.models.references import ManagementCompany
from app.models.request import Request
from app.schemas.common import RequestStatusCode, STATUS_NAMES
from app.schemas.reports import GisReportPreviewOut, GisReportRowOut
from app.services.report_metrics import check_requests, is_request_unclosed

logger = logging.getLogger("domservice.manager")


def resolve_report_period(
    period_type: Literal["month", "quarter", "year"],
    start_date: date | None,
    end_date: date | None,
) -> tuple[date, date]:
    today = datetime.now(timezone.utc).date()

    if start_date is None and end_date is None:
        if period_type == "month":
            last_day = calendar.monthrange(today.year, today.month)[1]
            return date(today.year, today.month, 1), date(today.year, today.month, last_day)
        if period_type == "quarter":
            q_start_month = ((today.month - 1) // 3) * 3 + 1
            q_end_month = q_start_month + 2
            last_day = calendar.monthrange(today.year, q_end_month)[1]
            return date(today.year, q_start_month, 1), date(today.year, q_end_month, last_day)
        return date(today.year, 1, 1), date(today.year, 12, 31)

    resolved_start = start_date or end_date
    resolved_end = end_date or start_date
    assert resolved_start is not None and resolved_end is not None

    if resolved_start > resolved_end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Дата начала периода не может быть больше даты окончания",
        )
    return resolved_start, resolved_end


def _extract_closed_at(req: Request) -> datetime | None:
    if req.status_code != "closed":
        return None
    closed_events = [
        h.changed_at for h in req.history if h.to_status_code == "closed"
    ]
    if closed_events:
        return max(closed_events)
    return req.updated_at


async def build_gis_report(
    db: AsyncSession,
    manager: CurrentUser,
    period_type: Literal["month", "quarter", "year"],
    start_date: date | None,
    end_date: date | None,
) -> GisReportPreviewOut:
    """
    Формирует отчёт для ГИС ЖКХ только по заявкам УК руководителя за период.
    Статусы отобранных заявок передаются в функцию check_requests (Д7).
    """
    if manager.company_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="У руководителя не задана управляющая компания",
        )

    period_start, period_end = resolve_report_period(period_type, start_date, end_date)
    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt_exclusive = datetime.combine(
        period_end + timedelta(days=1), time.min, tzinfo=timezone.utc
    )

    company = await db.scalar(
        select(ManagementCompany).where(
            ManagementCompany.company_id == manager.company_id
        )
    )
    company_name = company.name if company else f"УК #{manager.company_id}"

    stmt = (
        select(Request)
        .options(
            selectinload(Request.category),
            selectinload(Request.status),
            selectinload(Request.history),
        )
        .where(
            Request.company_id == manager.company_id,
            Request.created_at >= start_dt,
            Request.created_at < end_dt_exclusive,
        )
        .order_by(Request.created_at.asc(), Request.request_id.asc())
    )
    requests = list((await db.scalars(stmt)).all())

    status_list = [req.status_code for req in requests]
    metrics = check_requests(status_list)

    rows: list[GisReportRowOut] = []
    for req in requests:
        status_enum = RequestStatusCode(req.status_code)
        status_name = req.status.name if req.status else STATUS_NAMES[status_enum]
        rows.append(
            GisReportRowOut(
                request_number=req.request_number,
                address=req.address,
                apartment=req.apartment,
                category_name=req.category.name if req.category else "",
                status=status_enum,
                status_name=status_name,
                created_at=req.created_at,
                closed_at=_extract_closed_at(req),
            )
        )

    needs_checking = bool(metrics["needs_checking"])
    warning = (
        "В периоде есть незакрытые заявки — отчёт помечен как «Требует проверки»"
        if needs_checking
        else None
    )

    logger.info(
        "[MANAGER REPORT] УК=%s, период=%s..%s, всего=%s, незакрытых=%s, требует_проверки=%s",
        manager.company_id,
        period_start,
        period_end,
        metrics["total"],
        metrics["unclosed"],
        needs_checking,
    )

    return GisReportPreviewOut(
        company_id=manager.company_id,
        company_name=company_name,
        period_label=period_type,
        start_date=period_start,
        end_date=period_end,
        total_requests=int(metrics["total"]),
        unclosed_requests=int(metrics["unclosed"]),
        requires_review=needs_checking,
        warning=warning,
        rows=rows,
    )


def render_gis_report_csv(report: GisReportPreviewOut) -> bytes:
    """Формирует человекочитаемый CSV-файл отчёта на русском языке (UTF-8 с BOM для Excel)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")

    writer.writerow(
        [
            "Управляющая компания",
            report.company_name,
            "Период",
            f"{report.start_date.strftime('%d.%m.%Y')} - {report.end_date.strftime('%d.%m.%Y')}",
            "Статус отчёта",
            "Требует проверки" if report.requires_review else "Готов к сдаче",
        ]
    )
    writer.writerow([])
    writer.writerow(
        [
            "Номер заявки",
            "Адрес дома",
            "Квартира",
            "Категория проблемы",
            "Статус",
            "Дата подачи",
            "Дата закрытия",
            "Примечание",
        ]
    )

    if not report.rows:
        writer.writerow(
            [
                "—",
                "—",
                "—",
                "—",
                "—",
                "—",
                "—",
                "Заявок за выбранный период не найдено",
            ]
        )
    else:
        for row in report.rows:
            note = "Требует проверки" if is_request_unclosed(row.status.value) else ""
            writer.writerow(
                [
                    row.request_number,
                    row.address,
                    row.apartment,
                    row.category_name,
                    row.status_name,
                    row.created_at.strftime("%d.%m.%Y %H:%M"),
                    row.closed_at.strftime("%d.%m.%Y %H:%M") if row.closed_at else "—",
                    note,
                ]
            )

    writer.writerow([])
    writer.writerow(
        [
            "ИТОГО",
            f"Всего заявок: {report.total_requests}",
            f"Незакрытых: {report.unclosed_requests}",
            "",
            "Требует проверки" if report.requires_review else "Все заявки завершены",
            "",
            "",
            report.warning or "",
        ]
    )

    return buffer.getvalue().encode("utf-8-sig")