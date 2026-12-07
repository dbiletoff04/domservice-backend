from typing import Any


def is_request_unclosed(request: Any) -> bool:
    """
    Функция из Д7 (по таблице статусов Р2):
    accepted, master_assigned, pending_confirmation, returned -> незакрытые (True);
    closed, rejected -> завершённые (False).
    """
    unclosed_dict = {
        "accepted": True,
        "master_assigned": True,
        "pending_confirmation": True,
        "returned": True,
        "closed": False,
        "rejected": False,
    }
    unclosed_default_status = True

    if isinstance(request, str):
        status_value = request
    else:
        raw = getattr(request, "status_code", None)
        if raw is None:
            raw = getattr(request, "status", None)
        status_value = getattr(raw, "status_code", raw)

    result = unclosed_dict.get(status_value)
    if result is None:
        return unclosed_default_status
    return result


def check_requests(requests_list: list[Any]) -> dict[str, int | bool]:
    """
    Функция из Д7: принимает список статусов/заявок и возвращает:
    total — всего заявок,
    unclosed — количество незакрытых,
    needs_checking — признак «Требует проверки» (True, если незакрытых >= 1).
    """
    total = 0
    unclosed = 0
    needs_checking = False

    for request in requests_list:
        total += 1
        if is_request_unclosed(request):
            unclosed += 1
            needs_checking = True

    return {
        "total": total,
        "unclosed": unclosed,
        "needs_checking": needs_checking,
    }