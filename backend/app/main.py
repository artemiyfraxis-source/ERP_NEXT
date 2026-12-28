"""Fraxis ERP Next modular monolith entrypoint."""

from datetime import datetime
import math
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .database import configure_database, equipment_setup_enabled
from .modules.operations.application import background_health
from .modules.production.resource_claims import ResourcesBusy
from .modules.techcards.kitset_names import tls_exception_hosts
from .shared.clock import SHOP_TZ, shop_moment, shop_now
from .shared.http_auth import Principal
from .modules.identity import api as identity_api
from .modules.identity.middleware import IdentitySessionMiddleware
from .shared.http_limits import RequestBodyLimitMiddleware
from .shared.security_headers import SecurityHeadersMiddleware
from .shared.public_url import public_settings
from .shared.stop_file import watch_stop_file
from .shared.warehouse_location import configured_rack_layout
from .modules.procurement import api as procurement_api
from .modules.procurement import requests_api as procurement_requests_api
from .modules.receiving import api as receiving_api
from .modules.warehouse import api as warehouse_api
from .modules.warehouse import labels_api as warehouse_labels_api
from .modules.warehouse import receipt_llm_api as warehouse_receipt_llm_api
from .modules.warehouse import receipts_api as warehouse_receipts_api
from .modules.warehouse import scan_jobs_api as warehouse_scan_jobs_api
from .modules.warehouse import print_scan_api as warehouse_print_scan_api
from .modules.warehouse import vna_jobs_api as warehouse_vna_jobs_api
from .modules.fulfillment import api as fulfillment_api
from .modules.production import api as production_api
from .modules.production import cutting_api as production_cutting_api
from .modules.production import plan_api as production_plan_api
from .modules.production import autoplan_api as production_autoplan_api
from .modules.production import ship_plan_api as production_ship_plan_api
from .modules.production import leftovers_api as production_leftovers_api
from .modules.production import downtime_api as production_downtime_api
from .modules.production import baseline_api as production_baseline_api
from .modules.production import machine_load_api as production_machine_load_api
from .modules.production import board_api as production_board_api
from .modules.production import norm_fact_api as production_norm_fact_api
from .modules.production import skills_api as production_skills_api
from .workflows import production_workload_api
from .workflows import shipping_forecast_api
from .workflows import production_launch_ready_api
from .workflows import production_today_api
from .workflows import shop_now_api
from .workflows import project_deadlines_api
from .workflows import kb_exclusion_api
from .workflows import partner_questions_api
from .modules.shipping import api as shipping_api
from .modules.references import api as references_api
from .modules.references import wire_dia_api as references_wire_dia_api
from .modules.references import import_api as references_import_api
from .modules.operations import api as operations_api
from .modules.requests import api as requests_api
from .modules.techcards import api as techcards_api
from .modules.techcards import kitset_api as kitsets_api
from .modules.techcards import assembly_api
from .modules.techcards import harness_catalog_api
from .modules.techcards import harness_api
from .modules.techcards import td_issues_api
from .modules.techcards import std_figures_api
from .shared.bulk_import import MAX_IMPORT_BODY_BYTES
from .shared.http_auth import techcards_router_principal
from .workflows import devices_api, employee_card_api, home_today_api, leave_api, search_api
from .workflows import documents_api
from .workflows import kd_one_file
from .workflows import project_drawings_print
from .modules.purchasing import api_documents as purchasing_documents_api
from .modules.purchasing import api_internal_projects as purchasing_internal_projects_api
from .modules.purchasing import api_items as purchasing_items_api
from .modules.purchasing import api_orders as purchasing_orders_api
from .modules.purchasing import api_prices as purchasing_prices_api
from .modules.purchasing import api_purchase_board as purchasing_buy_api
from .modules.purchasing import api_rfq as purchasing_rfq_api
from .modules.purchasing import api_settings as purchasing_settings_api
from .modules.purchasing import api_suppliers as purchasing_suppliers_api
from .workflows import finished_goods_api
from .workflows import goods_item_correction_api
from .workflows import production_intake_api
from .workflows import coax_passports_api, coax_public_passport, coax_vswr_api, instrument_concessions_api, instrument_from_stock, instrument_labels, misreceipt_to_finished, instrument_public_passport, marking_labels, rf_kit_standards_api
from .workflows import factory_numbers_api, marking_outside_api
from .workflows import production_registry_api
from .workflows import machines_api
from .workflows import equipment_setup_model
from .workflows import machine_writes_api
from .workflows import machine_control_api
from .workflows import manual_jobs_api
from .workflows import manual_job_stock
from .workflows import machine_runs_api
from .workflows import machine_speed_api
from .workflows import etk_setup_units as etk_setup_units_api
from .workflows import task_machine_actions as task_machine_actions_api
from .modules.production import rf_interfaces_api
from .modules.production import mating_api as production_mating_api
from .modules.production import vna_check_api as production_vna_check_api
from .workflows import vna_plan_api
from .workflows import qc_plan_api
from .workflows import qc_items_api
from .workflows import batch_passport
from .workflows import otk_passport_print
from .workflows import vna_bench_api, vna_bench_checks, vna_control_api, vna_measurement_api, vna_port_cables_api, vna_screens_api
from .workflows import vna_queue_api
from .workflows import receiving_by_upd_api
from .workflows import shipping_upd_scan_api
from .workflows import scan_agent_install
from .workflows.instrument_catalog_api import router as instrument_catalog_router
from .modules.purchasing import api_upd as purchasing_upd_api

app = FastAPI(
    title="Fraxis ERP Next",
    description="Gradual replacement for the Google Apps Script ERP contour",
    version="0.1.0",
)


def _plain_json(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isfinite(value)  # inf/nan are not valid JSON: JSONResponse would fail
    return isinstance(value, (int, str))


def _validation_item(item: dict) -> dict:
    out = {key: item[key] for key in ("type", "loc", "msg") if key in item}
    ctx = item.get("ctx")
    if isinstance(ctx, dict) and ctx:
        out["ctx"] = {str(key): value if _plain_json(value) else str(value)
                      for key, value in ctx.items()}
    return out


@app.exception_handler(RequestValidationError)
async def validation_error_without_input(_request: Request, error: RequestValidationError) -> JSONResponse:
    """FastAPI's 422 echoes the whole rejected body back (`input`) — a password among it on a bad login (21.10).
    Keep only where and what failed, plus `ctx` (the limits: gt/ge/le/max_length…, stringified) so the screen can say
    «не меньше 0» instead of «undefined»."""
    return JSONResponse(status_code=422, content={"detail": [_validation_item(item) for item in error.errors()]})


@app.exception_handler(ResourcesBusy)
async def production_resources_busy(_request: Request, error: ResourcesBusy) -> JSONResponse:
    """The production resource lock timed out: a retryable 503 with a plain message, not a 500 (prod 23.11)."""
    return JSONResponse(status_code=503, content={"detail": str(error)}, headers={"Retry-After": "5"})


app.state.cookie_secure = os.getenv("ERP_COOKIE_SECURE", "1").strip().lower() not in {
    "0",
    "false",
    "no",
}
configured_rack_layout()  # a broken ERP_WAREHOUSE_RACK_LAYOUT stops the start, not the first placement
public_settings()  # reject a malformed public origin or passport key before accepting requests
# Supplier domains read without a certificate check (audit U09): shown on «Системный журнал» and in /api/health?detail.
app.state.tls_exception_hosts = tls_exception_hosts()
app.add_middleware(
    RequestBodyLimitMiddleware,
    max_bytes=1_048_576,
    path_limits={"/api/techcards/kitsets": 30 * 1_048_576, "/api/production/vswr": 17 * 1_048_576, "/api/production/instruments": 30 * 1_048_576, "/api/shipping/upd-files": 30 * 1_048_576,
                 "/api/procurement/invoice-files": 30 * 1_048_576, "/api/receiving/files": 30 * 1_048_576, "/api/stock/receipts/scan": 21 * 1_048_576,
                 "/api/stock/scan/agent/jobs": 21 * 1_048_576,
                 # МФУ: файл на печать (до 20 МБ в окне) и результат скана от агента — не общий 1 МБ (02.12: Пантум «тело слишком большое»).
                 "/api/stock/devices/mfp": 21 * 1_048_576, "/api/stock/documents/agent/jobs": 21 * 1_048_576,
                 # ВАЦ: ответ развёртки КБ на максимуме ВАЦ (СТО-002 ред. 3, прил. А.2) — .s2p до 6 МиБ в base64 ~8 МиБ; потолок 9 МиБ — и в самом обработчике.
                 "/api/stock/vna/commands": 9 * 1_048_576,
                 "/api/techcards/assembly/drawings": 30 * 1_048_576, "/api/techcards/std-figures": 18 * 1_048_576, "/api/purchasing/upd/import-edo": 30 * 1_048_576,
                 "/api/references/import": MAX_IMPORT_BODY_BYTES},
)
app.add_middleware(IdentitySessionMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(
    techcards_api.router,
    dependencies=[Depends(techcards_router_principal)],
)
app.include_router(
    td_issues_api.router,
    dependencies=[Depends(techcards_router_principal)],
)
# Рисунки стандартов читает любой вошедший (карточки дефектов в «Заданиях»), поэтому без входа в техкарты.
app.include_router(std_figures_api.router)
# Коды операций в архиве читает и монтажник из своего задания (пометка «операция в архиве» на листе ЭТК) — без входа в техкарты.
app.include_router(techcards_api.archived_codes_router)
app.include_router(harness_catalog_api.router)
app.include_router(identity_api.router)
app.include_router(requests_api.router)
app.include_router(procurement_api.router)
app.include_router(procurement_requests_api.router)
app.include_router(receiving_by_upd_api.router)  # before receiving's /{line_id}/… routes
app.include_router(shipping_upd_scan_api.router)
app.include_router(receiving_api.router)
app.include_router(warehouse_api.router)
app.include_router(warehouse_labels_api.router)
app.include_router(warehouse_receipt_llm_api.router)  # before /receipts/{receipt_id}
app.include_router(warehouse_receipts_api.router)
app.include_router(warehouse_scan_jobs_api.router)
app.include_router(warehouse_print_scan_api.router)
app.include_router(warehouse_vna_jobs_api.router)
app.include_router(scan_agent_install.router)
app.include_router(fulfillment_api.router)
app.include_router(production_api.router)
app.include_router(production_cutting_api.router)
app.include_router(production_plan_api.router)
app.include_router(production_autoplan_api.router)
app.include_router(production_ship_plan_api.router)
app.include_router(production_leftovers_api.router)
app.include_router(production_downtime_api.router)
app.include_router(production_baseline_api.router)
app.include_router(production_machine_load_api.router)
app.include_router(production_board_api.router)
app.include_router(production_norm_fact_api.router)
app.include_router(production_skills_api.router)
app.include_router(production_workload_api.router)
app.include_router(shipping_forecast_api.router)
app.include_router(production_launch_ready_api.router)
app.include_router(production_today_api.router)
app.include_router(shop_now_api.router)
app.include_router(project_deadlines_api.router)
app.include_router(partner_questions_api.router)  # before kitsets_api: /{project}/partner-questions
app.include_router(kb_exclusion_api.router)  # before kitsets_api: /{project}/kb/{index}/…
app.include_router(kitsets_api.router)
app.include_router(assembly_api.router)
app.include_router(harness_api.router)
app.include_router(shipping_api.router)
app.include_router(references_api.router)
app.include_router(instrument_catalog_router)
app.include_router(references_wire_dia_api.router)
app.include_router(references_import_api.router)
app.include_router(operations_api.router)
app.include_router(employee_card_api.router)
app.include_router(leave_api.router)
app.include_router(documents_api.router)
app.include_router(project_drawings_print.router)
app.include_router(kd_one_file.router)
app.include_router(devices_api.router)
app.include_router(search_api.router)
app.include_router(home_today_api.router)
for _purchasing in (purchasing_settings_api, purchasing_suppliers_api, purchasing_items_api, purchasing_rfq_api,
               purchasing_internal_projects_api, purchasing_prices_api, purchasing_upd_api, purchasing_documents_api,
               purchasing_orders_api, purchasing_buy_api):
    app.include_router(_purchasing.router)
app.include_router(finished_goods_api.router)
app.include_router(goods_item_correction_api.router)
app.include_router(production_intake_api.router)
app.include_router(coax_vswr_api.router)
app.include_router(coax_passports_api.router)
app.include_router(production_registry_api.router)
app.include_router(rf_interfaces_api.router)
app.include_router(production_mating_api.router)
app.include_router(production_vna_check_api.router)
app.include_router(vna_plan_api.router)
app.include_router(qc_plan_api.router)
app.include_router(qc_items_api.router)
app.include_router(batch_passport.router)
app.include_router(otk_passport_print.router)
app.include_router(vna_measurement_api.router)
app.include_router(vna_bench_api.router)
app.include_router(vna_bench_checks.router)
app.include_router(vna_port_cables_api.router)
app.include_router(vna_control_api.router)
app.include_router(vna_queue_api.router)
app.include_router(vna_screens_api.router)
app.include_router(instrument_from_stock.router)
app.include_router(misreceipt_to_finished.router)
app.include_router(instrument_labels.router)
app.include_router(instrument_concessions_api.router)
app.include_router(coax_public_passport.router)  # /p/FRX.… before the СИ catch-all /p/{locator}
app.include_router(instrument_public_passport.router)
app.include_router(rf_kit_standards_api.router)
app.include_router(marking_labels.router)
app.include_router(marking_outside_api.router)
app.include_router(factory_numbers_api.router)
app.include_router(machine_writes_api.router)
app.include_router(machine_control_api.router)
app.include_router(manual_jobs_api.router)
app.include_router(manual_job_stock.router)
app.include_router(machine_runs_api.router)
app.include_router(machine_speed_api.router)
app.include_router(etk_setup_units_api.router)
app.include_router(task_machine_actions_api.router)
app.include_router(machines_api.router)
app.include_router(equipment_setup_model.router)

_equipment_enabled = equipment_setup_enabled()
if database_url := os.getenv("ERP_DATABASE_URL"):
    configure_database(app, database_url, equipment_enabled=_equipment_enabled)
elif _equipment_enabled:
    raise RuntimeError("ERP_DATABASE_URL is required when equipment setup is enabled")
if _equipment_enabled:
    from .modules.equipment_setup.api import router as equipment_setup_router
    from .workflows.ob019_setup import router as ob019_setup_router
    app.include_router(equipment_setup_router)
    app.include_router(ob019_setup_router)
watch_stop_file()  # локальная ERP на ПК: обновление останавливает API файлом-стопом (scripts/update-local.ps1)


def signed_in_principal(request: Request) -> Principal | None:
    """The caller if signed in, else None — /api/health itself stays open to the container health check."""
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, Principal) else None


@app.get("/api/health")
def health(
    request: Request,
    principal: Annotated[Principal | None, Depends(signed_in_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    db: int = 0,
    detail: int = 0,
):
    if detail:
        return _health_detail(request, principal, now)
    if not db:
        return {"ok": True, "service": "erp-next"}
    try:
        with app.state.database_engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:  # noqa: BLE001 - наружу уходит только короткий текст, без стека и адреса БД
        return JSONResponse(status_code=503, content={"ok": False, "error": "База данных недоступна или не размечена миграциями"})
    return {"ok": True, "revision": revision}


@app.get("/api/clock")
def clock(now: Annotated[datetime, Depends(shop_now)]):
    """The shop clock for the browser (open, like /api/health): the zone every screen shows and prints in, the server's
    «now» in that zone (the browser corrects its own clock by it) and the shop's «today».
    `{"zone": "Europe/Berlin", "now": "2026-12-22T14:05:31.123+01:00", "today": "2026-12-22"}`."""
    moment = shop_moment(now)
    return JSONResponse(
        {"zone": SHOP_TZ.key, "now": moment.isoformat(timespec="milliseconds"), "today": moment.date().isoformat()},
        headers={"Cache-Control": "no-store"},
    )


def _health_detail(request: Request, principal: Principal | None, now: datetime):
    """Audit U08: does the background actually work — heartbeats of the worker's job groups and the age of the oldest
    pending message. Administrators only (it names the jobs and their last errors). 503 when any of it is red, so a
    monitor can poll this one address."""
    if principal is None:
        return JSONResponse(status_code=401, content={"detail": "Требуется вход в ERP"})
    if principal.service or not principal.full_access:
        return JSONResponse(status_code=403, content={"detail": "Только администратору."})
    factory = getattr(app.state, "operations_uow_factory", None)
    if not callable(factory):
        return JSONResponse(status_code=503, content={"ok": False, "error": "База ERP не настроена"})
    try:
        background, counts = background_health(now, factory())
    except Exception:  # noqa: BLE001 - наружу уходит только короткий текст, без стека и адреса БД
        return JSONResponse(status_code=503, content={"ok": False, "error": "База данных недоступна"})
    body = {
        **operations_api.background_payload(background, counts),
        "service": "erp-next",
        "tls_exceptions": operations_api.tls_exceptions(request),
    }
    return JSONResponse(status_code=200 if background.ok else 503, content=body)


frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
