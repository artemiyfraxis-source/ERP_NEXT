"""Загрузка файла на печать МФУ и результат скана агента принимают до 20 МБ, а не общий 1 МБ (02.12.2026)."""

from app.main import app
from app.shared.http_limits import RequestBodyLimitMiddleware


def _limits() -> dict[str, int]:
    for middleware in app.user_middleware:
        if middleware.cls is RequestBodyLimitMiddleware:
            return dict(middleware.kwargs["path_limits"])
    raise AssertionError("RequestBodyLimitMiddleware не подключён")


def test_mfp_print_upload_and_agent_scan_result_accept_twenty_megabytes():
    limits = _limits()
    for path in ("/api/stock/devices/mfp/abc/print", "/api/stock/documents/agent/jobs/1/result"):
        limit = next(value for prefix, value in limits.items() if path.startswith(prefix))
        assert limit >= 20 * 1_048_576, path
