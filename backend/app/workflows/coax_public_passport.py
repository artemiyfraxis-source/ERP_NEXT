"""Электронный паспорт изделия по QR: `/p/<заводской №>?k=<подпись>` и `/p/<заводской №>.pdf?k=<подпись>` (владелец
01.12.2026: «нужен как электронный паспорт, так и печатный документ в нашем дизайне»).

Страница — без входа в ERP, только чтение, по образцу публичного паспорта СИ (`instrument_public_passport.py`): своя
подпись ссылки (HMAC тем же ключом ERP_PASSPORT_SECRET, область «item-passport:» — номера FRX идут подряд, без подписи
по ним перебирали бы заказчиков), те же лимиты, заголовки, CSP без скриптов и маскировка `/p/` в журналах. Неизвестный
номер, номер без подписи или с чужой — русская страница 404, одинаковая во всех случаях.
Показывает только разрешённое (`public_item_passport`): изделие, проект/заказ, заказчика, заводской номер, норму и
измеренный КСВН с графиком, дату и решение ОТК, СИ с поверкой и «Скачать PDF» — только у изделия, принятого ОТК.
Внутренних id, номера задания «ПЗ-…», инвентарных номеров, фамилий, других изделий и цен на странице нет; в PDF — ФИО
контролёра и начальника ОТК (подписи приёмки, решение владельца 01.12.2026). Запрос без входа архив не пишет: PDF —
из архива, иначе собранный заново. Вид — как у PL / DN (`fraxis_document`).
Любое другое изделие, принятое ОТК (владелец 03.12.2026; `item_passport.py`, `kind: "item"`), — своя страница:
изделие, заказ, заказчик, заводской №, технические данные из ЭТК, результаты чек-листа ОТК, дата решения и «Скачать
PDF»; без номера коробки, фамилий и внутренних id.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from contextlib import nullcontext
from functools import lru_cache
import hashlib
from html import escape
from io import BytesIO
import re
from typing import Any

from fastapi import APIRouter, Request, Response

from app.modules.production.vna_profiles import stand_note_of
from app.shared.clock import shop_now
from app.shared.fraxis_document import LOGO, REQUISITES
from app.shared.public_passport_limits import PassportLimitsUnavailable, PublicPassportLimits
from app.shared.public_url import item_passport_path, public_settings, verify_item_passport_token
from app.workflows.coax_passport_archive import ITEM, accepted_by_otk, as_on_paper, issued_pdf
from app.workflows.coax_passport_pdf import (
    day, decision_date, document_designation, frequency_axis, frequency_text, series_name, vswr_scale, ghz, instrument_text, measured_text, norm_max_of, norm_text, number, vswr_check,
    measured_band, sample_stand_note, vswr_series,
)
from app.workflows.item_passport import issued_passport, passport_available, serial_passport
from app.workflows.otk_sample import read_task_etk
from app.workflows.passport_sheet import sample_units, short_norm

router = APIRouter(tags=["public-passports"])

PUBLIC_STYLE = """
:root{color-scheme:light;--ink:#111;--muted:#444;--soft:#555;--rule:#9a9a9a;--label:#f1f1f1;--head:#e6e6e6;--norm:#c81e1e}
*{box-sizing:border-box}body{margin:0;background:#eceff1;color:var(--ink);font:15px/1.4 "Segoe UI",Arial,"Liberation Sans",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:860px;margin:24px auto;background:#fff;padding:28px 32px 32px;box-shadow:0 1px 3px rgba(0,0,0,.18)}
.top{display:grid;grid-template-columns:1fr auto;gap:24px;align-items:start;padding-bottom:12px;border-bottom:2px solid var(--ink)}
.brand img{width:190px;height:auto;display:block}.requisites{margin-top:8px;font-size:12px;line-height:1.4;color:var(--muted)}
.doc{text-align:right}.kind{font-size:16px;font-weight:700}.kind small{display:block;font-size:11px;font-weight:400;letter-spacing:.08em;color:var(--soft);text-transform:uppercase}
.number{font-size:26px;font-weight:700;line-height:1.15;margin-top:6px;overflow-wrap:anywhere}.meta{margin-top:4px}
h2{margin:22px 0 6px;font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#333}
table{width:100%;border-collapse:collapse}th,td{border:1px solid var(--rule);padding:7px 9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
.fields th{background:var(--label);font-weight:400;color:var(--muted);font-size:13px;width:30%}.fields td{font-weight:600}
.values th{background:var(--head);font-size:13px}.num{text-align:right;white-space:nowrap}
.verdict{display:inline-block;margin-top:2px;padding:4px 12px;border:2px solid var(--ink);font-size:18px;font-weight:700}
.pending{color:var(--muted)}.note{font-size:13px;color:var(--muted);margin:6px 0 0}
svg{display:block;width:100%;height:auto;margin-top:10px}svg text{font:12px "Segoe UI",Arial,sans-serif;fill:#555}
.actions{margin-top:24px;display:flex;gap:12px;flex-wrap:wrap}
a.download{display:inline-flex;align-items:center;min-height:44px;padding:10px 20px;background:var(--ink);color:#fff;text-decoration:none;font-weight:600}
a:focus-visible{outline:3px solid var(--ink);outline-offset:3px}
.legend{display:flex;gap:18px;flex-wrap:wrap;font-size:13px;margin:6px 0 0}.legend span::before{content:"";display:inline-block;width:18px;height:0;border-top:3px solid;vertical-align:middle;margin-right:6px}
.s0{color:#1950be}.s1{color:#111}.s2{color:#787878}.sn{color:#c81e1e}.sn::before{border-top-style:dashed!important}
footer{margin-top:24px;padding-top:8px;border-top:1px solid var(--rule);font-size:12px;color:#777}
@media(max-width:640px){main{margin:0;padding:16px 16px 24px;box-shadow:none}.top{grid-template-columns:1fr;gap:12px}.doc{text-align:left}
.brand img{width:150px}.number{font-size:21px}.fields th,.fields td{display:block;width:auto;border-top:0}.fields tr:first-child th{border-top:1px solid var(--rule)}
.fields th{padding:6px 9px 2px;border-bottom:0}svg text{font-size:22px}.fields td{padding:2px 9px 8px}th,td{padding:6px 7px;font-size:14px}.values th{font-size:12px}}
""".strip()
_STYLE_HASH = base64.b64encode(hashlib.sha256(PUBLIC_STYLE.encode()).digest()).decode()
PUBLIC_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Content-Security-Policy": ("default-src 'none'; style-src 'sha256-" + _STYLE_HASH + "'; img-src data:; base-uri 'none'; "
                                "frame-ancestors 'none'; form-action 'none'"),
}
_NOT_FOUND = ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" '
              'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">'
              f'<title>Паспорт изделия не найден</title><style>{PUBLIC_STYLE}</style></head><body><main>'
              '<h1>Паспорт изделия не найден</h1><p>Проверьте ссылку или QR-код на паспорте. Электронный паспорт есть только '
              'у изделия с выданным заводским номером; ссылку даёт QR-код его паспорта качества.</p>'
              '<p class="note">ООО «ЗЭП «ФРАКСИС» · order@fraxis.ru · fraxis.ru</p></main></body></html>')
# «FRX.<проект>.<изделие>.<k>»: проект и изделие — с точками, кириллицей и «/»; в конце — номер изделия.
_LOCATOR = re.compile(r"(FRX\..+\.\d+)(\.pdf)?")

PUBLIC_PASSPORT_LIMITS = PublicPassportLimits()


@lru_cache(maxsize=1)
def logo_data_uri() -> str:
    """Логотип страницы — тот же файл, что в PDF, уменьшенный до 480 px и вложенный data: (CSP не пускает внешние)."""
    from PIL import Image

    with Image.open(LOGO) as image:
        small = image.convert("L")
        small.thumbnail((480, 480))
        out = BytesIO()
        small.save(out, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


# --- проекция --------------------------------------------------------------------------------------------------------


RESULT_TEXT = {"pass": "Годно", "fail": "Не годно"}


def public_any_item(passport: Mapping[str, Any]) -> dict[str, Any]:
    """Паспорт изделия без замера КСВН: изделие, технические данные ЭТК, чек-лист ОТК и решение; без номера коробки,
    фамилий и внутренних id."""
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    acceptance = passport.get("acceptance") if isinstance(passport.get("acceptance"), Mapping) else None
    accepted = bool(acceptance)
    batch = bool(acceptance and acceptance.get("mode") == "batch")
    conceded = bool(acceptance and acceptance.get("concession"))
    decision = "Принято по решению о несоответствии" if conceded else "Годно — принято ОТК" + (" партией" if batch else "")
    return {
        "kind": ITEM,
        "factory_number": product.get("factory_number") or "",
        "name": product.get("name") or etk.get("product_name") or "",
        "order": certificate.get("order_number") or product.get("project") or "",
        "customer": certificate.get("customer") or "",
        "made_on": certificate.get("made_on") or "",
        "decision": decision if accepted else "",
        "date": day(passport.get("inspected_at")) if accepted else "",
        "passed": accepted,
        "technical": [{"title": str(group.get("title") or ""),
                       "rows": [(str(row.get("label") or ""), str(row.get("value") or "")) for row in group.get("rows") or ()]}
                      for group in passport.get("technical") or ()],
        "checklist": [(str(row.get("title") or ""), short_norm(row.get("criterion")),
                       RESULT_TEXT.get(str(row.get("result") or ""), "—")) for row in passport.get("checklist") or ()],
        # PDF — по тому же правилу, что «PDF» в ERP (`item_passport.passport_available`), и только принятому ОТК.
        "downloadable": accepted and accepted_by_otk(passport) and passport_available(passport),
    }


def public_archived(serial, task, issued) -> dict[str, Any]:
    """Страница изделия, когда ЭТК задания не прочитана: только то, что записано в архиве — выданный паспорт (дата, PDF);
    не выдавался — ни решения, ни PDF. Технических данных ЭТК нет: ЭТК не прочитана."""
    return {
        "kind": ITEM, "factory_number": serial.factory_number or "", "name": task.name or "",
        "order": task.project or "", "customer": "", "made_on": "",
        "decision": "Паспорт выдан" if issued is not None else "",
        "date": day(issued[2].isoformat()) if issued is not None else "",
        "passed": issued is not None, "technical": [], "checklist": [], "downloadable": issued is not None,
    }


def public_batch(passport: Mapping[str, Any]) -> dict[str, Any]:
    """Изделие задания с паспортом на партию (владелец 03.12.2026): номер паспорта на партию, количество и номера
    партии, контроль ОТК, технические данные и проверенные изделия; без фамилий, номера задания и внутренних id."""
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    item = passport.get("item") or {}
    accepted = bool(passport.get("quantity"))
    in_batch = bool(item.get("in_batch"))
    control = passport.get("control") or {}
    return {
        "kind": "batch",
        "number": passport.get("number") or "",
        "factory_number": item.get("factory_number") or product.get("factory_number") or "",
        "name": product.get("name") or etk.get("product_name") or "",
        "order": certificate.get("order_number") or product.get("project") or "",
        "customer": certificate.get("customer") or "",
        "made_on": certificate.get("made_on") or "",
        "decision": "Годно — принято ОТК в составе партии" if in_batch else "",
        "date": day(passport.get("inspected_at")) if accepted else "",
        "passed": in_batch,
        "quantity": f"{passport.get('quantity') or 0} шт.",
        "numbers": (passport.get("numbers") or {}).get("text") or "",
        "control": str(control.get("line") or ""),
        "technical": [{"title": str(group.get("title") or ""),
                       "rows": [(str(row.get("label") or ""), str(row.get("value") or "")) for row in group.get("rows") or ()]}
                      for group in passport.get("technical") or ()],
        "checklist": [(str(row.get("title") or ""), short_norm(row.get("criterion")),
                       RESULT_TEXT.get(str(row.get("result") or ""), "—")) for row in passport.get("checklist") or ()],
        "downloadable": accepted and in_batch and passport_available(passport),
    }


def public_item_passport(passport: Mapping[str, Any]) -> dict[str, Any]:
    """Только то, что видит владелец изделия: без id, номера задания, позиции, инвентарных номеров и фамилий."""
    if passport.get("kind") == ITEM:
        return public_any_item(passport)
    if passport.get("kind") == "batch":
        return public_batch(passport)
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    norm = passport.get("norm") or {}
    check = vswr_check(passport)
    measurement = (check or {}).get("measurement") or {}
    sample = passport.get("vswr_sample") or None
    sample_measured = sample_units(passport)   # образец группы этого изделия, а не вся выборка
    held = bool(passport.get("withheld"))   # правило свидетеля КСВН не выполнено — решения «Годно» на странице нет
    if held:
        decision, date = "", ""
    elif check:
        decision = check.get("verdict_name") or ""
        date = decision_date(passport)
    elif sample_measured:
        passed = all(unit.get("verdict") == "pass" for unit in sample_measured)
        decision = (f"Годно по выборке партии (1 из {sample['every']})" if passed
                    else f"Выборка партии (1 из {sample['every']}) не принята")
        date = decision_date(passport)
    else:
        decision, date = "", ""
    return {
        "factory_number": product.get("factory_number") or "",
        "name": product.get("name") or etk.get("product_name") or "",
        "order": certificate.get("order_number") or product.get("project") or "",
        "customer": certificate.get("customer") or "",
        "made_on": certificate.get("made_on") or "",
        "norm": norm_text(norm), "band": _band(norm.get("band_mhz")),
        "measured": measured_text(passport) if (check or sample_measured) else "",
        # QUALITY-02: полоса, которую файл замера действительно покрыл (`coax_passport_pdf.measured_band`), не полоса нормы.
        "measured_band": _band((measured_band(check) if check else None) or measurement.get("band_mhz")),
        # 03.12.2026: measured up to the stand's top — said next to the verdict and the measured band.
        "stand_note": stand_note_of(measurement.get("file_meta")) if check else sample_stand_note(sample),
        "decision": decision, "date": date, "passed": not held and (bool(check and check.get("verdict") == "pass")
        or bool(sample_measured and all(unit.get("verdict") == "pass" for unit in sample_measured))),
        "instrument": instrument_text(check.get("instrument")) if check else "",
        "series": vswr_series(check),
        "norm_max": norm_max_of(norm),
        # PDF — только у изделия, принятого ОТК (и годного).
        "downloadable": bool(check and check.get("verdict") == "pass" and accepted_by_otk(passport)
                             and passport_available(passport)),
    }


def _band(band) -> str:
    if not band or len(band) < 2 or band[0] is None or band[1] is None:
        return ""
    return f"{ghz(band[0])} – {ghz(band[1])} ГГц"


# --- страница --------------------------------------------------------------------------------------------------------


def _svg(series, norm_max: float | None) -> str:
    """Тот же график, что в PDF: шкала КСВН по данным, ось частоты по всей полосе, норма — линией, если она рядом с
    данными, иначе подписью «выше шкалы»; наибольший КСВН — точкой."""
    if not series:
        return ""
    frequencies = [mhz for _label, points in series for mhz, _value in points]
    if max(frequencies) <= min(frequencies):
        return ""
    axis, scale = frequency_axis(min(frequencies), max(frequencies)), vswr_scale(series, norm_max)
    left, top, width, height = 50, 12, 640, 240

    def x_of(mhz: float) -> float:
        return left + (mhz - axis.minimum) / (axis.maximum - axis.minimum) * width

    def y_of(value: float) -> float:
        return top + (scale.maximum - min(scale.maximum, max(scale.minimum, value))) / (scale.maximum - scale.minimum) * height

    body = ['<svg viewBox="0 0 720 300" role="img" aria-label="КСВН по частоте"><title>КСВН по частоте</title>']
    for mhz in axis.minor:
        body.append(f'<line x1="{x_of(mhz):.1f}" y1="{top}" x2="{x_of(mhz):.1f}" y2="{top + height}" stroke="#f0f0f0"/>')
    for value in scale.ticks:
        y = y_of(value)
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + width}" y2="{y:.1f}" stroke="#dcdcdc"/>')
        body.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{number(value)}</text>')
    for mhz in axis.ticks:
        body.append(f'<line x1="{x_of(mhz):.1f}" y1="{top}" x2="{x_of(mhz):.1f}" y2="{top + height}" stroke="#dcdcdc"/>')
        body.append(f'<text x="{x_of(mhz):.1f}" y="{top + height + 18}" text-anchor="middle">{axis.label(mhz)}</text>')
    body.append(f'<rect x="{left}" y="{top}" width="{width}" height="{height}" fill="none" stroke="#9a9a9a"/>')
    body.append(f'<text x="{left + width / 2:.0f}" y="{top + height + 40}" text-anchor="middle">Частота, {axis.unit}</text>')
    if norm_max is not None and scale.norm_shown:
        y = y_of(norm_max)
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + width}" y2="{y:.1f}" stroke="#c81e1e" '
                    'stroke-width="2" stroke-dasharray="7 5"/>')
    elif norm_max is not None:
        body.append(f'<text x="{left + width - 8}" y="{top + 18}" text-anchor="end" fill="#c81e1e">'
                    f'норма ≤ {number(norm_max)} — выше шкалы</text>')
    styles = (("#1950be", "3", ""), ("#111111", "2", ' stroke-dasharray="6 4"'), ("#787878", "2", ""))
    for (label, points), (color, line, dash) in zip(series, styles):
        path = " ".join(f"{x_of(mhz):.1f},{y_of(value):.1f}" for mhz, value in sorted(points))
        body.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="{line}"{dash}>'
                    f'<title>{escape(series_name(label))}</title></polyline>')
    worst_mhz, worst = max(((mhz, value) for _label, points in series for mhz, value in points), key=lambda point: point[1])
    body.append(f'<circle cx="{x_of(worst_mhz):.1f}" cy="{y_of(worst):.1f}" r="4" fill="#c81e1e"/>')
    anchor = "end" if x_of(worst_mhz) > left + width * 0.7 else "start"
    shift = -8 if anchor == "end" else 8
    body.append(f'<text x="{x_of(worst_mhz) + shift:.1f}" y="{max(top + 14, y_of(worst) - 8):.1f}" text-anchor="{anchor}" '
                f'font-weight="700" fill="#111">макс. {number(worst, 3)} на {frequency_text(worst_mhz)}</text>')
    body.append("</svg>")
    legend = "".join(f'<span class="s{index}">{escape(series_name(label))}</span>' for index, (label, _points) in enumerate(series[:3]))
    if norm_max is not None:
        legend += f'<span class="sn">норма ≤ {number(norm_max)}{"" if scale.norm_shown else " (выше шкалы)"}</span>'
    return "".join(body) + f'<p class="legend">{legend}</p>'


def _rows(rows) -> str:
    return "".join(f'<tr><th scope="row">{escape(label)}</th><td>{escape(value)}</td></tr>' for label, value in rows if value)


def _vswr_body(view: Mapping[str, Any]) -> list[str]:
    """Приёмка сборки по замеру: решение, дата и СИ; КСВН — норма, измерено, полоса и график."""
    if view["decision"]:
        note = f' <span class="note">({escape(view["stand_note"])})</span>' if view.get("stand_note") else ""
        parts = [f'<p class="verdict">{escape(view["decision"])}{note}</p>',
                 '<table class="fields"><tbody>',
                 _rows((("Дата решения", view["date"]), ("Средство измерений", view["instrument"]))),
                 '</tbody></table>']
    else:
        parts = ['<p class="pending">Приёмка ОТК не проведена: замера КСВН изделия ещё нет.</p>']
    parts += ['<h2>КСВН</h2><table class="values"><thead><tr><th>Параметр</th><th>Норма</th><th>Измерено</th></tr></thead><tbody>',
              f'<tr><td>КСВН</td><td>{escape(view["norm"])}</td><td>{escape(view["measured"] or "—")}</td></tr>']
    if view["band"] or view["measured_band"]:
        measured_band = "; ".join(filter(None, (view["measured_band"], view.get("stand_note") or "")))
        parts.append(f'<tr><td>Диапазон частот</td><td>{escape(view["band"] or "—")}</td><td>{escape(measured_band)}</td></tr>')
    parts += ['</tbody></table>', _svg(view["series"], view["norm_max"])]
    return parts


def _item_body(view: Mapping[str, Any]) -> list[str]:
    """Приёмка изделия без замера КСВН: решение и дата, технические данные ЭТК, результаты чек-листа ОТК."""
    if not view["decision"]:
        return ['<p class="pending">Приёмка ОТК не проведена: паспорт выдаётся после приёмки изделия ОТК.</p>']
    parts = [f'<p class="verdict">{escape(view["decision"])}</p>', '<table class="fields"><tbody>',
             _rows((("Дата решения", view["date"]),)), '</tbody></table>']
    for group in view["technical"]:
        if group["rows"]:
            parts += [f'<h2>{escape(group["title"])}</h2><table class="fields"><tbody>', _rows(group["rows"]),
                      '</tbody></table>']
    if view["checklist"]:
        parts.append('<h2>Проверки ОТК</h2><table class="values"><thead><tr><th>Проверка</th><th>Норма / критерий</th>'
                     '<th>Результат</th></tr></thead><tbody>')
        parts += [f'<tr><td>{escape(title)}</td><td>{escape(criterion)}</td><td>{escape(result)}</td></tr>'
                  for title, criterion, result in view["checklist"]]
        parts.append('</tbody></table>')
    return parts


def _batch_body(view: Mapping[str, Any]) -> list[str]:
    """Изделие в паспорте на партию: решение, партия (количество, номера, контроль ОТК), данные ЭТК, проверки."""
    if not view["decision"]:
        return ['<p class="pending">Приёмка ОТК не проведена: паспорт на партию выдаётся после приёмки изделия ОТК.</p>']
    parts = [f'<p class="verdict">{escape(view["decision"])}</p>', '<table class="fields"><tbody>',
             _rows((("Дата решения", view["date"]), ("Паспорт на партию", view["number"]),
                    ("Количество в партии", view["quantity"]), ("Заводские номера партии", view["numbers"]),
                    ("Контроль ОТК", view["control"]))), '</tbody></table>']
    for group in view["technical"]:
        if group["rows"]:
            parts += [f'<h2>{escape(group["title"])}</h2><table class="fields"><tbody>', _rows(group["rows"]),
                      '</tbody></table>']
    if view["checklist"]:
        parts.append('<h2>Проверенные ОТК изделия партии</h2><table class="values"><thead><tr><th>Заводской №</th>'
                     '<th>Проверка / норма</th><th>Результат</th></tr></thead><tbody>')
        parts += [f'<tr><td>{escape(title)}</td><td>{escape(criterion)}</td><td>{escape(result)}</td></tr>'
                  for title, criterion, result in view["checklist"]]
        parts.append('</tbody></table>')
    return parts


def public_item_passport_html(view: Mapping[str, Any], *, pdf_path: str) -> str:
    batch = view.get("kind") == "batch"
    shown = view["number"] if batch else document_designation(view["factory_number"])
    title = f"Паспорт {shown}"
    requisites = "<br>".join(escape(line) for line in REQUISITES)
    made = view["made_on"]
    made_text = f"{made[8:10]}.{made[5:7]}.{made[:4]}" if len(made) >= 10 else ""
    parts = [
        '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">',
        f'<title>{escape(title)}</title><style>{PUBLIC_STYLE}</style></head><body><main>',
        f'<header class="top"><div class="brand"><img src="{logo_data_uri()}" alt="Fraxis"><div class="requisites">{requisites}</div></div>',
        f'<div class="doc"><div class="kind">{"Паспорт на партию" if batch else "Электронный паспорт изделия"}'
        f'<small>{"Batch passport" if batch else "Quality certificate"}</small></div>',
        f'<h1 class="number">{escape(shown)}</h1>',
        f'<div class="meta">{"Дата выдачи <b>" + escape(view["date"]) + "</b>" if view["date"] else ""}</div></div></header>',
        '<h2>Изделие</h2><table class="fields"><tbody>',
        _rows((("Наименование изделия", view["name"]), ("Заводской №", view["factory_number"]),
               ("Проект / заказ", view["order"]), ("Заказчик", view["customer"]), ("Дата изготовления", made_text))),
        '</tbody></table>',
        '<h2>Приёмка ОТК</h2>',
    ]
    parts += (_batch_body(view) if batch else _item_body(view) if view.get("kind") == ITEM else _vswr_body(view))
    if view.get("downloadable"):
        parts.append(f'<div class="actions"><a class="download" href="{escape(pdf_path, quote=True)}">Скачать PDF</a></div>')
    parts.append('<footer>ООО «ЗЭП «ФРАКСИС» · Паспорт качества — документ ОТК изготовителя. '
                 'Электронный паспорт повторяет бумажный и не заменяет договорные документы.</footer></main></body></html>')
    return "".join(parts)


# --- маршрут ---------------------------------------------------------------------------------------------------------


def _limited() -> Response:
    return Response("Слишком много запросов. Повторите через минуту.", status_code=429,
                    media_type="text/plain", headers={**PUBLIC_HEADERS, "Retry-After": "60"})


def _unavailable() -> Response:
    return Response("Паспорт временно недоступен. Повторите запрос.", status_code=503,
                    media_type="text/plain", headers={**PUBLIC_HEADERS, "Retry-After": "1"})


def _missing() -> Response:
    if not PUBLIC_PASSPORT_LIMITS.allow_failure():
        return _limited()
    return Response(_NOT_FOUND, status_code=404, media_type="text/html", headers=PUBLIC_HEADERS)


# Зарегистрирован раньше маршрута СИ `/p/{locator:path}`: паспорт СИ — «<uuid>.<подпись>», здесь — «FRX.…».
@router.get("/p/FRX.{rest:path}", include_in_schema=False)
def view_item_passport(rest: str, request: Request) -> Response:
    try:
        return _view(f"FRX.{rest}", request)
    except PassportLimitsUnavailable:
        return _unavailable()


def _view(locator: str, request: Request) -> Response:
    match = _LOCATOR.fullmatch(locator)
    token = request.query_params.get("k", "")
    settings = public_settings()
    if match is None or not verify_item_passport_token(match[1], token, settings.passport_secret):
        return _missing()
    factory_number, pdf = match[1], bool(match[2])
    state = request.app.state
    factory = getattr(state, "production_uow_factory", None)
    if not callable(factory):
        return _unavailable()
    with factory() as uow:
        serial = uow.serials.by_factory_number(factory_number)
        task = uow.production.get(serial.task_id) if serial is not None else None
    if serial is None or task is None:
        return _missing()
    with PUBLIC_PASSPORT_LIMITS.pdf_slot() if pdf else nullcontext(True) as slot:
        if not slot:
            return _unavailable()
        with PUBLIC_PASSPORT_LIMITS.view(factory_number, token) as allowed:
            if not allowed:
                return _limited()
            techcards = getattr(state, "techcards_uow_factory", None)
            refs = getattr(state, "references_uow_factory", None)
            now = shop_now()
            techcards = techcards if callable(techcards) else None
            if read_task_etk(techcards, task).unread:
                # ЭТК задания сегодня не прочитана: страница — по ВЫДАННОМУ документу из архива (контролируемый документ,
                # координатор 21.12.2026), не по пересчёту паспорта; не выдавался — без решения и без PDF.
                issued = issued_passport(factory, task, serial)
                if pdf:
                    if issued is None:
                        return _missing()
                    return Response(issued[0], media_type="application/pdf", headers={
                        **PUBLIC_HEADERS, "Content-Disposition": 'attachment; filename="passport.pdf"'})
                return Response(public_item_passport_html(public_archived(serial, task, issued),
                                                          pdf_path=item_passport_path(factory_number, settings, pdf=True)),
                                media_type="text/html", headers=PUBLIC_HEADERS)
            passport = as_on_paper(factory, serial.id, serial_passport(
                factory, techcards, refs if callable(refs) else None, task, serial.position, now))
            view = public_item_passport(passport)
            if pdf:
                if not view["downloadable"]:
                    return _missing()
                content, _archived = issued_pdf(factory, serial.id, passport, issued_by="Электронный паспорт", now=now,
                                                archive=False)
                return Response(content, media_type="application/pdf", headers={
                    **PUBLIC_HEADERS, "Content-Disposition": 'attachment; filename="passport.pdf"'})
            return Response(public_item_passport_html(view, pdf_path=item_passport_path(factory_number, settings, pdf=True)),
                            media_type="text/html", headers=PUBLIC_HEADERS)
