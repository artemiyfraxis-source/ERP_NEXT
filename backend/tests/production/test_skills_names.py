"""«Компетенции»: строка названа общим названием операции по коду, не текстом шага одной КБ (проход 17.12, PROD-21)."""

from app.modules.production import launchable
from decimal import Decimal

from app.modules.production.launchable import RouteStep, operation_codes


def _step(code, stage, position=1):
    return RouteStep(position, code, stage, "", Decimal(1), Decimal(0))


def test_rows_are_named_by_the_operation_code_not_by_the_step_text():
    launchable.set_stage_name_loader(lambda: {"INS_braid_1.00": "Надеть оплётку"})
    try:
        route = (_step("INS_braid_1.00", "Надеть оплётку X1 «I3» — XS-3, 1000 мм"), _step("twist", "Свивка X1 «I3» — 3 пары", 2),
                 _step("INS_unknown_9.99", "Резка трубок ТТК 4,8/1,6 — 3 × 20 мм", 3))
        codes = {item["code"]: item["name"] for item in operation_codes([route], [("cutWire", "")])}
    finally:
        launchable.set_stage_name_loader(None)

    assert codes["INS_braid_1.00"] == "Надеть оплётку"
    assert codes["twist"] == "Свивка"
    assert codes["cutWire"] == "Резка"
    # Названия нет нигде — пусто (экран покажет код), текст шага КБ не подставляется.
    assert codes["INS_unknown_9.99"] == ""
