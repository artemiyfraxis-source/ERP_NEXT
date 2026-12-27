#!/usr/bin/env python
"""Seed the ERP_NEXT demo instance through the HTTP API only (run once on a fresh, migrated DB).

    cd backend; <venv python> ../scripts/demo/seed_demo.py   (API running on 8021 over ERP_DATABASE_URL)

Every step is wrapped: a failure is printed with the step's name and the rest keeps going (so one run lists everything
that is broken), but the script then exits with code 1 — a seed that did not fully run is not a success.
"""
import base64
import json
import os
import re
import subprocess
import sys
import traceback
import uuid
from datetime import date, timedelta
from urllib.parse import urlsplit

import httpx

BASE = os.environ.get("DEMO_BASE", "http://127.0.0.1:8021")
BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend")
DB_URL = os.environ.get("ERP_DATABASE_URL") or f"sqlite+pysqlite:///{BACKEND}/demo.db"
PW = "Demo-2026!"
TODAY = date.today()
D = lambda n: str(TODAY + timedelta(days=n))  # noqa: E731
MSK = "г. Москва, ул. 6-я Радиальная, д. 17"
RAM = "г. Раменское, ул. 100-й Свирской Дивизии, д. 52"

COUNT: dict[str, int] = {}
FAILS: list[str] = []
CURRENT = ["—"]  # the step that is running: every failure line names it


def bump(key: str, n: int = 1) -> None:
    COUNT[key] = COUNT.get(key, 0) + n


class Client:
    def __init__(self, login="preview", password="Preview-2026!"):
        self.login = login
        self.h = httpx.Client(base_url=BASE, timeout=120)
        r = self.h.post("/api/auth/login", json={"login": login, "password": password})
        if r.status_code != 200:
            raise RuntimeError(f"login {login}: {r.status_code} {r.text[:200]}")

    def call(self, method, path, **kw):
        headers = {"x-csrf-token": self.h.cookies.get("erp_csrf", ""), "Idempotency-Key": str(uuid.uuid4())}
        for attempt in range(3):
            try:
                return self.h.request(method, path, headers=headers, **kw)
            except httpx.TransportError:
                if attempt == 2:
                    raise

    def ok(self, method, path, tag=None, **kw):
        try:
            r = self.call(method, path, **kw)
        except Exception as error:  # noqa: BLE001
            FAILS.append(f"[{CURRENT[0]}] {method} {path}: transport {error!r}")
            print(f"  FAIL {method} {path}: transport {error!r}")
            return None
        try:
            body = r.json() if r.content else {}
        except Exception:  # noqa: BLE001
            body = r.text
        if r.status_code >= 400:
            msg = f"[{CURRENT[0]}] {method} {path} -> {r.status_code} {str(body)[:260]}"
            FAILS.append(msg)
            print("  FAIL " + msg)
            return None
        if tag:
            bump(tag)
        return body


def step(title):
    def deco(fn):
        def run(*a, **kw):
            print(f"== {title}")
            CURRENT[0] = title
            try:
                return fn(*a, **kw)
            except Exception as error:  # noqa: BLE001
                FAILS.append(f"[{title}] шаг упал: {error!r}")
                print(f"  STEP FAILED {title}: {error!r}")
                traceback.print_exc()
        return run
    return deco


def outbox() -> None:
    """The outbox worker is a separate process: drain it so hand-offs, receipts and notifications land."""
    env = dict(os.environ, ERP_DATABASE_URL=DB_URL)
    r = subprocess.run([sys.executable, "-m", "app.outbox_worker", "--once"],
                       cwd=BACKEND, env=env, capture_output=True, text=True)
    if r.returncode:
        print("  outbox worker:", r.stderr[-300:])


S: dict = {}  # shared state between steps

# ── 1. Staff ────────────────────────────────────────────────────────────────────────────────────────


@step("1. Staff")
def staff():
    adm = S["adm"]
    people = [
        ("petrov.buyer", "Петров Сергей", "Снабжение", "buyer", ""),
        ("sidorova.wh", "Сидорова Мария", "Склад", "receiver", "ЦАР"),
        ("kuznetsov.wh", "Кузнецов Игорь", "Склад", "receiver", "ЖУК"),
        ("ivanov.master", "Иванов Павел", "Производство", "master", "ЦАР"),
        ("smirnova.op", "Смирнова Елена", "Производство", "staff", "ЦАР"),
        ("volkov.op", "Волков Дмитрий", "Производство", "staff", "ЦАР"),
        ("orlova.eng", "Орлова Анна", "Технологический отдел", "engineer", ""),
        ("belov.head", "Белов Андрей", "Производство", "prodhead", ""),
        ("lebedeva.qc", "Лебедева Ольга", "ОТК", "qc", "ЦАР"),
    ]
    for login, name, dept, role, site in people:
        adm.ok("POST", "/api/auth/staff", "staff", json=dict(
            login=login, email=f"{login.replace('.', '_')}@fraxis-demo.ru", name=name, department=dept,
            role=role, site=site, password=PW))
    # Роль qc -> уровень «Бригадир», у которого «ОТК» только на просмотр (после уровней доступа 0086): правку ОТК
    # даём личным исключением, иначе приборы и приёмка ОТК в демо отвечают 403.
    access = adm.ok("GET", "/api/auth/access")
    qc_user = next((u for u in (access or {}).get("users", []) if u["login"] == "lebedeva.qc"), None)
    if qc_user:
        adm.ok("PUT", f"/api/auth/access/users/{qc_user['id']}", json={"access": {"quality": "edit"}})
    for login, *_ in people:
        S[login] = Client(login, PW)


# ── 2. Requests ─────────────────────────────────────────────────────────────────────────────────────


def rq(name, typ, qty, unit, proj, price, *, purpose=None, cat="ОП", qd="Да",
       point=MSK, dl=7, pl=21, comment=None):
    # Номер проекта заказчика (614К.1, 621К.2) — всегда назначение «Коммерческий проект»: иначе весь POST отвечает 422.
    purpose = purpose or ("Коммерческий проект" if proj else "Обеспечение производства")
    d = dict(purpose=purpose, delivery_point=point, name=name, item_type=typ, quantity=str(qty), unit=unit,
             quality_document=qd, procurement_deadline=D(dl), planned_date=D(pl), category=cat,
             price_with_vat=price)
    if proj:
        d["project_reference"] = proj
    if comment:
        d["comment"] = comment
    return d


@step("2. Requests")
def requests_():
    eng = S["orlova.eng"]
    items = [
        rq("Провод МГТФ 0.35 мм² белый", "Комплектующие", 200, "м", "614К.1", "38.00", dl=3, pl=10),
        rq("Провод НВ-4 0.5 мм² красный", "Комплектующие", 150, "м", "614К.1", "24.50", dl=3, pl=10),
        rq("Клемма JST XH 2.54 мм, 4 pin, розетка", "Комплектующие", 120, "шт", "614К.1", "9.80", dl=4, pl=12),
        rq("Разъём Molex Micro-Fit 3.0, 12 pin", "Комплектующие", 40, "шт", "614К.1", "65.00", dl=5, pl=14),
        rq("Термоусадочная трубка 3:1, 6 мм, чёрная", "Расходники", 60, "м", "614К.1", "42.00", point=RAM, dl=5, pl=14),
        rq("Кабель КСПВГ 4х0.5", "Комплектующие", 300, "м", "621К.2", "31.00", dl=7, pl=18),
        rq("Разъём DB-9 вилка на кабель", "Комплектующие", 25, "шт", "621К.2", "118.00", dl=8, pl=20),
        rq("Стяжки нейлоновые 200х3.6", "Расходники", 10, "уп", "621К.2", "210.00", point=RAM, dl=9, pl=21),
        rq("Кембрики маркировочные 2.5 мм", "Расходники", 5, "уп", "614К.1", "380.00", dl=10, pl=21),
        # Эти три уйдут в «Запросы КП» (шаг 3b): без поставщика, срочность разная.
        rq("Гильзы НШВИ 0.75 мм², красные", "Расходники", 500, "шт", "614К.1", "3.20", dl=1, pl=9),
        rq("Лента polyimide 10 мм", "Расходники", 8, "шт", "621К.2", "260.00", point=RAM, dl=6, pl=16),
        rq("Трубка ТУТ 2:1, 3 мм, прозрачная", "Расходники", 80, "м", "621К.2", "19.00", dl=12, pl=25),
        rq("Обжимной инструмент для клемм JST", "Инструмент", 2, "шт", "", "4500.00",
           purpose="Хоз деятельность", cat="Общепром", qd="Нет", dl=14, pl=30),
        rq("Флюс-гель ФТС, 10 мл", "Расходники", 6, "шт", "", "150.00",
           purpose="Расходники", cat="Общепром", qd="Нет", dl=14, pl=30),
    ]
    r = eng.ok("POST", "/api/requests", json={"requests": items})
    if r:
        bump("requests", len(r["requests"]))


@step("2b. Hand-off to procurement")
def handoff():
    buyer = S["petrov.buyer"]
    rows = S["adm"].ok("GET", "/api/requests")["requests"]
    ids = [r["id"] for r in rows if not r["name"].startswith(("Обжимной", "Флюс"))]
    if buyer.ok("POST", "/api/requests/handoff", json={"request_ids": ids}):
        bump("handoff", len(ids))
    outbox()


# ── 3. Procurement ──────────────────────────────────────────────────────────────────────────────────

SUPPLIER = {
    "Провод МГТФ": ("ООО «Кабельторг»", "31.15", "КТ-4471"),
    "Провод НВ-4": ("ООО «Кабельторг»", "20.08", "КТ-4471"),
    "Кабель КСПВГ": ("ООО «Кабельторг»", "25.41", "КТ-4471"),
    "Клемма JST": ("ООО «ЧипДип»", "8.03", "ЧД-90215"),
    "Разъём Molex": ("ООО «ЧипДип»", "53.28", "ЧД-90215"),
    "Разъём DB-9": ("ООО «ЧипДип»", "96.72", "ЧД-90215"),
    "Термоусадочная": ("ООО «Электро-Сервис»", "34.43", "ЭС-0533"),
    "Стяжки": ("ООО «Электро-Сервис»", "172.13", "ЭС-0533"),
}


def _prefix(name: str):
    return next(k for k in SUPPLIER if name.startswith(k))


@step("3. Procurement")
def procurement():
    buyer = S["petrov.buyer"]
    # «В закупку» нажал закупщик — строки уже у него «В работе» (взять их не нужно).
    lines = {}
    for l in buyer.ok("GET", "/api/procurement/mine")["lines"]:
        try:
            lines[_prefix(l["calculated_name"])] = l
        except StopIteration:
            pass
    take = ["Провод МГТФ", "Провод НВ-4", "Клемма JST", "Разъём Molex", "Термоусадочная",
            "Кабель КСПВГ", "Разъём DB-9", "Стяжки"]
    missing = [k for k in take if k not in lines]
    if missing:
        FAILS.append(f"[{CURRENT[0]}] procurement: not in buyer's «В работе» after handoff: {missing}")
        return
    bump("taken", len(take))
    ver = {lines[k]["id"]: lines[k]["version"] for k in take}
    S["pline"] = {k: lines[k]["id"] for k in take}
    for k in take:  # «Стяжки» get a supplier but no request: «В работе», group «ООО «Электро-Сервис»»
        l = lines[k]
        r = buyer.ok("PATCH", f"/api/procurement/{l['id']}/facts", "facts", json={
            "version": ver[l["id"]], "supplier": SUPPLIER[k][0],
            "actual_quantity": l["calculated_quantity"], "actual_unit": l["calculated_unit"]})
        if r:
            ver[l["id"]] = r["line"]["version"]
    buyer.ok("POST", "/api/procurement/supplier-requests", "supplier_order_batches", json={"line_ids": [S["pline"][k] for k in take[:7]]})
    mine = {l["id"]: l for l in buyer.ok("GET", "/api/procurement/mine")["lines"]}

    def money(k, invoice_day):
        l = mine[S["pline"][k]]
        sup, price, inv = SUPPLIER[k]
        r = buyer.ok("PATCH", f"/api/procurement/{l['id']}/money", "money", json={
            "version": l["version"], "currency": "RUB", "price": price, "vat_rate": "22%",
            "invoice_item_name": l["calculated_name"], "invoice_number": inv, "invoice_date": D(invoice_day)})
        return r["line"] if r else None

    def invoice(l, arrival):
        r = buyer.ok("POST", f"/api/procurement/{l['id']}/invoice", "invoices", json={
            "version": l["version"],
            "invoice_url": f"https://files.example.com/invoices/{SUPPLIER[_prefix(l['calculated_name'])][2]}.pdf",
            "expected_arrival": D(arrival)})
        return r["line"] if r else None

    S["invoiced"] = {}
    for k, arrival in (("Провод МГТФ", 0), ("Провод НВ-4", 0), ("Клемма JST", 0), ("Разъём Molex", 3), ("Термоусадочная", 4)):
        l = money(k, -3)
        l = invoice(l, arrival) if l else None
        if l:
            S["invoiced"][k] = l
    first = S["invoiced"].get("Провод МГТФ")
    if first:
        buyer.ok("POST", f"/api/procurement/{first['id']}/paid", "paid", json={"version": first["version"]})
    bulk = [{"line_id": v["id"], "version": v["version"]} for k, v in S["invoiced"].items() if k != "Провод МГТФ"]
    if bulk and buyer.ok("POST", "/api/procurement/paid", json={"items": bulk}):
        bump("paid", len(bulk))
    # КСПВГ: invoice loaded, awaiting payment («В оплату»)
    l = money("Кабель КСПВГ", -1)
    if l:
        invoice(l, 8)
    # DB-9 stays «Жду счет», Стяжки «В работе», Кембрики «Новый»
    outbox()


@step("3b. Запрос КП и решения")
def rfq():
    """Запрос КП на три строки у трёх поставщиков, по три котировки на строку, решения по двум строкам:
    в «Запросах КП» — матрица с ценами, в «Закупке» — карточки по решениям."""
    buyer = S["petrov.buyer"]
    want = ("Гильзы НШВИ", "Лента polyimide", "Трубка ТУТ")
    lines = [l for l in buyer.ok("GET", "/api/purchasing/rfqs/candidates")["lines"] if l["name"].startswith(want)]
    if len(lines) != len(want):
        FAILS.append(f"[{CURRENT[0]}] rfq: ожидались строки {want}, в кандидатах {[l['name'] for l in lines]}")
        return
    suppliers = ["ООО «ЧипДип»", "ООО «Электро-Сервис»", "ООО «Кабельторг»"]
    made = buyer.ok("POST", "/api/purchasing/rfqs", "rfqs", json={
        "line_ids": [l["id"] for l in lines], "title": "Расходники для жгутов",
        "suppliers": [{"name": n, "reason": "manual"} for n in suppliers], "sent_on": D(-2)})
    if not made:
        return
    rfq_id = made["id"]
    matrix = buyer.ok("GET", f"/api/purchasing/rfqs/{rfq_id}")
    if not matrix:
        return
    sup_ids = {x["name"]: x["supplier_id"] for x in matrix["suppliers"]}
    order = {w: i for i, w in enumerate(want)}
    rlines = sorted(matrix["lines"], key=lambda r: next(order[w] for w in want if r["name"].startswith(w)))
    price = {  # поставщик -> цена за единицу с НДС по строкам (Гильзы, Лента, Трубка)
        suppliers[0]: (3.50, 285.00, 21.50), suppliers[1]: (3.20, 270.00, 19.40), suppliers[2]: (3.90, 292.00, 18.90)}
    for sname, prices in price.items():
        rows = [{"rfq_line_id": rl["id"], "unit_price": str(p), "vat_included": True,
                 "lead_days": 3 if sname == suppliers[1] else 7, "in_stock": sname == suppliers[0]}
                for rl, p in zip(rlines, prices)]
        buyer.ok("POST", f"/api/purchasing/rfqs/{rfq_id}/quotes", "quotes", json={
            "supplier_id": sup_ids[sname], "received_on": D(-1), "valid_until": D(14), "source": "manual",
            "number": f"КП-{sname[5:9]}", "lines": rows})
    # Решение — по самой дешёвой котировке двух строк (три цены на строку — «ворота» пройдены); «Лента» остаётся без решения.
    matrix = buyer.ok("GET", f"/api/purchasing/rfqs/{rfq_id}")
    for rl in (matrix["lines"] if matrix else []):
        if rl["name"].startswith("Лента") or not rl.get("cheapest_quote_line_id"):
            continue
        buyer.ok("POST", f"/api/purchasing/rfqs/{rfq_id}/decisions", "decisions", json={
            "rfq_line_id": rl["id"], "quote_line_id": rl["cheapest_quote_line_id"]})
    outbox()


@step("4. Receiving")
def receiving():
    sid, kuz = S["sidorova.wh"], S["kuznetsov.wh"]
    queue = sid.ok("GET", "/api/receiving")["lines"]
    print("  receiving queue ЦАР:", [(l["article"][:20], l["status"]) for l in queue])
    spec = {  # article prefix -> (rack, series, fact qty, quality doc type)
        "Провод МГТФ": ("1F4", "МГ-2609", None, "Паспорт"),
        "Провод НВ-4": ("1F5", "НВ-0918", "148", "Паспорт"),  # 2 м short vs the invoice
        "Клемма JST": ("2B3", "JST-4402", None, "Сертификат"),
    }
    for l in queue:
        key = next((k for k in spec if l["article"].startswith(k)), None)
        if not key:
            continue  # Molex — leave in the queue («В пути»)
        rack, series, fact, qdt = spec[key]
        fact_q = fact or l["ordered_quantity"]
        r = sid.ok("POST", f"/api/receiving/{l['id']}/inspect", "inspected", json={
            "version": l["version"], "fact_quantity": fact_q, "document_quantity": l["ordered_quantity"],
            "shipping_document_url": f"https://files.example.com/upd/{series}.pdf",
            "quality_document_url": f"https://files.example.com/cert/{series}.pdf",
            "series": series, "manufacturer": "ОАО «Завод кабельных изделий»" if "Провод" in key else "JST Mfg.",
            "country": "Россия" if "Провод" in key else "Япония", "quality_document_type": qdt,
            "quality_document_number": f"{series}-К", "document_number": f"УПД-{series[-4:]}",
            "document_date": D(-1),
            # Как на экране приёмки: категория ГРН берётся из строки заказа, а без неё выбирает приёмщик — покупное идёт как PPM.
            "grn_category": l.get("grn_category") or "PPM", "grn_context": l.get("grn_context") or {}})
        if not r:
            continue
        line = r["line"]
        if line["status"] == "Принято":
            sid.ok("POST", f"/api/receiving/{line['id']}/place", "placed",
                   json={"version": line["version"], "storage_location": rack})
        else:
            print("  inspect result status:", line["status"])
    # ЖУК: термоусадка arrives without quality paperwork -> waits in the queue
    for l in kuz.ok("GET", "/api/receiving")["lines"]:
        if l["article"].startswith("Термоусадочная"):
            kuz.ok("POST", f"/api/receiving/{l['id']}/inspect", "receiving_waiting", json={
                "version": l["version"], "fact_quantity": l["ordered_quantity"],
                "document_quantity": l["ordered_quantity"], "has_shipping_document": True,
                "grn_category": l.get("grn_category") or "PPM", "grn_context": l.get("grn_context") or {}})
    outbox()


# ── 5. Stock ────────────────────────────────────────────────────────────────────────────────────────


STOCK_TSAR = [
    ("MOLEX-430250800", "MX-2611", "Терминал Molex 43025-0800 (Micro-Fit)", "Комплектующие", "шт", "2500", "3A2"),
    ("PVAM-1.5-BL", "ПВ-0815", "Провод ПВАМ 1,5 белый", "Комплектующие", "м", "800", "1F6"),
    ("PVAM-1.5-BK", "ПВ-0815", "Провод ПВАМ 1,5 чёрный", "Комплектующие", "м", "650", "1F6"),
    ("SMA-J-RG316", "SMA-0902", "Разъём SMA вилка под RG-316", "Комплектующие", "шт", "60", "2C1"),
    ("TUT-3-1-9", "ТУТ-0710", "Термоусадка 3:1, 9 мм, чёрная", "Расходники", "м", "120", "4A1"),
]
STOCK_ZHUK = [
    ("GHR-04V-S", "JST-2601", "Клемма JST GHR-04V-S", "Комплектующие", "шт", "400", "1A1"),
    ("NYLON-200", "СТ-0611", "Стяжки нейлоновые 200х3.6 (пачка 100 шт)", "Расходники", "уп", "24", "2A3"),
    ("FLUX-FTS", "ФЛ-0501", "Флюс-гель ФТС, 10 мл", "Расходники", "шт", "18", "3B1"),
]


def stock_payload(wh, rows):
    """Body of «Внести позиции» (`POST /api/stock/batches`) for one warehouse; a test validates it against the API schema."""
    # Как «Внести позиции» на складе: категория ГРН у каждой строки (покупное — PPM, как по умолчанию на экране),
    # operation_id — один идентификатор на одну операцию ввода (повтор с теми же данными — та же операция, с другими — 409).
    # Идентификатор от склада и строк: повторный запуск посева даёт ту же операцию, а не вторую партию.
    operation = uuid.uuid5(uuid.NAMESPACE_URL, f"erp-demo-seed/stock/{wh}/" + "|".join(r[0] for r in rows))
    return {"operation_id": str(operation),
            "items": [dict(warehouse=wh, article=a, series=s, name=n, item_type=t, purpose="Склад", unit=u,
                           quantity=q, storage_location=loc, manufacturer="Demo", grn_category="PPM", grn_context={})
                      for a, s, n, t, u, q, loc in rows]}


@step("5. Stock")
def stock():
    sid, kuz = S["sidorova.wh"], S["kuznetsov.wh"]
    for c, wh, rows in ((sid, "ЦАР", STOCK_TSAR), (kuz, "ЖУК", STOCK_ZHUK)):
        r = c.ok("POST", "/api/stock/batches", json=stock_payload(wh, rows))
        if r:
            bump("stock_batches", len(r["lots"]))
    lots = {l["article"]: l for l in sid.ok("GET", "/api/stock")["lots"]}
    a = lots.get("SMA-J-RG316")
    if a:
        sid.ok("POST", f"/api/stock/batches/{a['id']}/move", "stock_moves",
               json={"version": a["version"], "storage_location": "2C4"})
    b = lots.get("TUT-3-1-9")
    if b:
        sid.ok("POST", f"/api/stock/batches/{b['id']}/writeoff", "stock_writeoffs", json={
            "version": b["version"], "quantity": "6", "purpose": "614К.1", "reason": "Брак при усадке, акт № 12"})
    m = next((l for l in kuz.ok("GET", "/api/stock")["lots"] if l["article"] == "NYLON-200"), None)
    if m:
        kuz.ok("POST", f"/api/stock/batches/{m['id']}/move", "stock_moves",
               json={"version": m["version"], "storage_location": "2A4"})


# ── 6. Techcards ────────────────────────────────────────────────────────────────────────────────────

FIX = json.load(open(f"{BACKEND}/tests/techcards/fixtures/current-etk.json", encoding="utf-8"))["files"]


def _branch_708(cfg):
    """708К.2 КБ1 as a «Сложная сборка» ETK: the generator's own labels on the operations, a branch X1 «I3» with its
    braid, ТТК sleeve and marking «I3», and the ПФ scheme kit → splice → branches → product (screens of the ПФ
    diagram, owner 17.10)."""
    ops = cfg["ops"]
    del ops[10]  # the second braid layer
    ops[10]["marks"] = [{"art": "Трубка маркировочная 4/2", "name": "Трубка маркировочная 4/2", "qty": 1,
                         "target": "X1", "text": "I3", "place": "в 40 мм от разъёма", "placeKind": "dist", "placeMm": "40"}]
    sleeve = {"tutArt": "ТТК 12/4", "tutName": "Трубка ТТК 12/4 клеевая", "tutCount": 1, "side": "A", "branch": "X1 «I3»"}
    ops[11:11] = [{**ops[2], **sleeve, "opKey": "onTubesA1"}, {**ops[4], **sleeve, "opKey": "heatShrA1"}]
    labels = [
        "Резка проводов ПВАМ — 14 отрезков", "Резка трубок ТТК 4,8/1,6 — 3 × 20 мм", "Надеть ТТК на сросток С1 — ТТК 4,8/1,6",
        "УЗ сварка сростка С1", "Усадка ТТК на сростке С1", "Опрессовка контактов X1 «I3» — 173681-1",
        "Монтаж контактов в разъём X1 «I3» — 174047-2", "Свивка X1 «I3» — 3 пары", "Намотка ленты X1 «I3» — Temflex 1300",
        "Надеть оплётку X1 «I3» — XS-3, 1000 мм", "Надеть маркировку X1 «I3» — «I3»", "Надеть ТТК X1 «I3» — ТТК 12/4",
        "Усадка ТТК на разъёме X1 «I3» — ТТК 12/4", "Опрессовка контактов X2 — 173681-1", "Монтаж контактов в разъём X2 — 174047-2",
        "Обмотка жгута лентой — 0171519"]
    for op, label in zip(ops, labels):
        op["label"] = label
    cfg["route"] = {"blocks": [
        {"key": "cut", "name": "Провода нарезаны", "ops": [1], "kit": True},
        {"key": "tubes", "name": "Трубки нарезаны", "ops": [2], "kit": True},
        {"key": "s1", "name": "Сросток С1", "ops": [3, 4, 5]},
        {"key": "x1", "name": "Ветвь X1 «I3», сторона А", "ops": [6, 7, 8, 9, 10, 11, 12, 13]},
        {"key": "x2", "name": "Ветвь X2, сторона Б", "ops": [14, 15]},
        {"key": "final", "ops": [16], "final": True}],
        "edges": [{"from": "cut", "to": "s1"}, {"from": "tubes", "to": "s1"}, {"from": "s1", "to": "x1"},
                  {"from": "s1", "to": "x2"}, {"from": "x1", "to": "final"}, {"from": "x2", "to": "final"}]}


def _simple_3(cfg):
    """999К.2 КБ1 (demo, invented): 3 ПФ blocks — cut wires (kit) → terminal block → product. The shape of the
    «simple product» mock of TC-E (docs/design/TC-MOCK route/01)."""
    cfg["route"] = {"blocks": [
        {"key": "cut", "name": "Нарезанные провода", "ops": [1, 2], "kit": True},
        {"key": "x1", "name": "Колодка X1 собрана", "ops": [3, 4]},
        {"key": "final", "ops": [5], "final": True}],
        "edges": [{"from": "cut", "to": "x1", "item": "3 провода"}, {"from": "x1", "to": "final"}]}


def _harness_17(cfg):
    """999К.3 КБ1 (demo, invented): 17 ПФ blocks — kit → 8 branches → 4 splices → 2 trunks → harness → product
    (TC-E mock route/05). The biggest fixture kit has 15 operations, so they are repeated up to 36 with their own
    labels; the route puts every operation in exactly one block."""
    base = cfg["ops"]
    ops = [json.loads(json.dumps(base[i % len(base)])) for i in range(36)]
    branches = ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4"]
    splices = ["С1", "С2", "С3", "С4"]
    labels = ["Резка и обжим 22 проводов", "Резка трубок и оплётки", "Печать меток A1–B4"]
    labels += [f"{what} {b}" for b in branches for what in ("Монтаж терминалов", "Метка")]
    labels += [f"{what} {c}" for c in splices for what in ("Опрессовка гильзы", "Усадка ТУТ на")]
    labels += ["Оплётка ствола A", "Усадка ТУТ на развилке A", "Оплётка ствола B", "Усадка ТУТ на развилке B",
               "Соединение стволов", "Обмотка лентой", "Проверка цепей", "Маркировка изделия", "Упаковка"]
    for op, label in zip(ops, labels):
        op["label"] = label
    cfg["ops"] = ops
    blocks = [{"key": "kit", "name": "Провода, трубки, метки", "ops": [1, 2, 3], "kit": True}]
    blocks += [{"key": f"b{i + 1}", "name": f"Ветвь {b}", "ops": [4 + i * 2, 5 + i * 2]} for i, b in enumerate(branches)]
    blocks += [{"key": f"s{i + 1}", "name": f"Сросток {c}", "ops": [20 + i * 2, 21 + i * 2]} for i, c in enumerate(splices)]
    blocks += [{"key": "ta", "name": "Ствол A", "ops": [28, 29]}, {"key": "tb", "name": "Ствол B", "ops": [30, 31]},
               {"key": "h", "name": "Жгут собран", "ops": [32, 33]},
               {"key": "final", "name": "Жгут ЖД-8", "ops": [34, 35, 36], "final": True}]
    edges = [{"from": "kit", "to": f"b{i}"} for i in range(1, 9)]
    edges += [{"from": f"b{i}", "to": f"s{(i + 1) // 2}"} for i in range(1, 9)]
    edges += [{"from": "s1", "to": "ta"}, {"from": "s2", "to": "ta"}, {"from": "s3", "to": "tb"}, {"from": "s4", "to": "tb"},
              {"from": "ta", "to": "h"}, {"from": "tb", "to": "h"}, {"from": "h", "to": "final"}]
    cfg["route"] = {"blocks": blocks, "edges": edges}


_WIRE_CUT = "Автомат резка + опрессовка — 4 провода, 2 ст."
# 999К.4 КБ1 (demo, invented texts): the SHAPE of a real shop card — 8 kit blocks with one operation each, 4 branches with
# 6–7 operations, 2 solder joints, a sleeve and the product; arrow items as long as on real cards (up to 36 characters,
# lists of wires by colour). Mirrors frontend/src/pfSchemeFixtures.ts PF_REAL_16 (T2R, 12.12): the scheme tests and the
# demo see the same card.
_REAL_16_BLOCKS = [
    ("k1", "Резка + обжим Б и Г — X7→X9", [_WIRE_CUT], "kit"),
    ("k2", "Резка + обжим ABC, зачистка — X5, X6", [_WIRE_CUT], "kit"),
    ("k3", "Резка + обжим DEF, зачистка — X8", [_WIRE_CUT], "kit"),
    ("k4", "Резка хвостов + лужение", ["Резка хвостов проводов с лужением концов — 6 отрезков, 2 ст."], "kit"),
    ("k5", "Резка + обжим T-QX5510, зачистка — X7, X9", [_WIRE_CUT], "kit"),
    ("tubes", "Резка трубок", ["Резка трубок — 5 шт"], "kit"),
    ("braid", "Резка оплётки", ["Резка оплётки ПЭТ-4 — 4 × 110…120 мм"], "kit"),
    ("mark", "Маркировка", ["Печать маркировки на трубке ТМ-6 — «D», «K2», «P»"], "kit"),
    ("a1", "Ветвь X5 «D», сторона А", ["Монтаж контактов в разъём X5 «D» — DF-04S-B4", "Надеть трубки и маркировку", "Опрессовка гильз",
                                     "Обжим экрана X5", "Усадка трубок на ветви", "Усадка маркировки «D»"], ""),
    ("a2", "Ветвь X6 «K2», сторона А", ["Монтаж контактов в разъём X6 «K2» — DF-06S-B4", "Свивка 2 пары", "Надеть трубки и маркировку",
                                      "Опрессовка гильз", "Обжим экрана X6", "Усадка трубок на ветви", "Усадка маркировки «K2»"], ""),
    ("a3", "Ветвь X7 «P», сторона А", ["Монтаж контактов в разъём X7 «P» — DF-04S-B4", "Свивка 2 пары", "Надеть трубки и маркировку",
                                     "Опрессовка гильз", "Обжим экрана X7", "Усадка трубок на ветви", "Усадка маркировки «P»"], ""),
    ("a4", "Ветвь X8 «M4», сторона А", ["Монтаж контактов в разъём X8 «M4» — DF-08S-B4", "Надеть трубки и маркировку", "Опрессовка гильз",
                                      "Обжим экрана X8", "Усадка трубок на ветви", "Усадка маркировки «M4»"], ""),
    ("s1", "Пайка С5, С6", ["Зачистка концов", "Пайка соединений", "Усадка трубок на пайке"], ""),
    ("s2", "Пайка С7, С8", ["Зачистка концов", "Пайка соединений", "Усадка трубок на пайке"], ""),
    ("hs", "ТУТ на месте В", ["Надеть ТУТ на жгут", "Усадка ТУТ на месте В"], ""),
    ("final", "Кабельная сборка ЖД-16-01", ["Монтаж контактов в разъём X1 «ПИТ» — DF-12P",
                                          "Проверка цепей по таблице — 24 цепи, 2 экрана"], "final"),
]
_REAL_16_EDGES = [
    ("k1", "a4", "МС 0,2 серый, синий, розовый — 3 шт"), ("k2", "a1", "МС 0,5 синий, оранжевый — 2 шт"),
    ("k2", "a2", "МС 0,12 жёлтый, синий — 2 шт"), ("k3", "a3", "МС 0,12 белый, серый — 2 шт"),
    ("k4", "s1", "МС 0,2 синий ×2, белый ×2 — 4 шт"), ("k4", "s2", "МС 0,12 белый, синий — 2 шт"),
    ("k5", "s1", "МС 0,2 синий ×2, белый, серый — 4 шт"),
    ("tubes", "a1", "ТТК 6/2 — 1 шт"), ("tubes", "a2", "ТТК 6/2 — 1 шт"), ("tubes", "a3", "ТТК 6/2 — 1 шт"),
    ("tubes", "a4", "ТТК 10/3 — 1 шт"), ("tubes", "s1", "ТТК 2/1 — 2 шт"), ("tubes", "s2", "ТТК 2/1 — 2 шт"),
    ("tubes", "hs", "ТТК 10/3 — 1 шт"),
    ("braid", "a1", "Оплётка ПЭТ-4 110 мм — 1 шт"), ("braid", "a2", "Оплётка ПЭТ-4 110 мм — 1 шт"),
    ("braid", "a3", "Оплётка ПЭТ-4 120 мм — 1 шт"), ("braid", "a4", "Оплётка ПЭТ-4 110 мм — 1 шт"),
    ("mark", "a1", "Маркировка «D» — 1 шт"), ("mark", "a2", "Маркировка «K2» — 1 шт"), ("mark", "a3", "Маркировка «P» — 1 шт"),
    ("mark", "a4", "Маркировка «M4» — 1 шт"),
    ("a1", "s1", "Ветвь X5 «D», сторона А"), ("a2", "s2", "Ветвь X6 «K2», сторона А"), ("a3", "s2", "Ветвь X7 «P», сторона А"),
    ("a4", "hs", "Ветвь X8 «M4», сторона А"), ("s1", "hs", "Пайка С5, С6"), ("s2", "hs", "Пайка С7, С8"), ("hs", "final", "ТУТ на месте В"),
]


def _real_route(blocks, edges):
    """A tweak that puts the given ПФ blocks over the fixture kit's operations (repeated as needed, each with its own
    label) and the given arrows with what they carry."""
    def tweak(cfg):
        labels = [label for _, _, ops, _ in blocks for label in ops]
        base = cfg["ops"]
        cfg["ops"] = [json.loads(json.dumps(base[i % len(base)])) for i in range(len(labels))]
        for op, label in zip(cfg["ops"], labels):
            op["label"] = label
        route, at = [], 1
        for key, name, ops, kind in blocks:
            block = {"key": key, "name": name, "ops": list(range(at, at + len(ops)))}
            if kind:
                block[kind] = True
            route.append(block)
            at += len(ops)
        cfg["route"] = {"blocks": route, "edges": [{"from": a, "to": b, "item": item} for a, b, item in edges]}
    return tweak


def _issue_card(eng, built):
    """«Выпустить ЭТК»: предупреждения сборки, которые не исправлены, принимаются как есть с причиной — так же, как кнопка
    «Выпустить с N предупреждениями» листа ЭТК (сервер не выпускает карту с непринятым предупреждением)."""
    document = built.get("document") if isinstance(built.get("document"), dict) else built
    warnings = [str(text).strip() for text in document.get("warnings") or [] if str(text).strip()]
    accepted = [{"key": text, "text": text, "reason": "Демо-данные: принято как есть"} for text in warnings]
    return eng.ok("POST", f"/api/techcards/projects/{built['id']}/issue", "techcards_issued",
                  json={"version": built["version"], **({"accepted_warnings": accepted} if accepted else {})})


def _card(eng, project, index, name, kit_file, qty, *, issue, tweak=None):
    cfg = json.loads(json.dumps(FIX[kit_file]["payload"]["config"]))
    cfg.update(projectNo=project, assemblyIndex=index, assemblyName=name, partQty=qty)
    if tweak:
        tweak(cfg)
    created = eng.ok("POST", "/api/techcards/projects", "techcards",
                     json={"project": project, "item_index": index, "product_name": name, "deadline": D(25)})
    if not created:
        return None
    built = eng.ok("POST", f"/api/techcards/projects/{created['id']}/build", "techcards_built",
                   json={"version": created["version"], "config": cfg})
    if not built:
        return created
    if issue:
        return _issue_card(eng, built) or built
    return built


@step("6. Techcards")
def techcards():
    eng = S["orlova.eng"]
    S["card1"] = _card(eng, "614К.1", "КБ1", "Жгут питания стойки", "kit-720К.1.2-КБ1.json", 100, issue=True)
    S["card2"] = _card(eng, "614К.1", "КБ2", "Жгут питания блока Molex 12P", "kit-720К.-КБ1.json", 40, issue=True)
    S["card3"] = _card(eng, "621К.2", "КБ1", "Кабель интерфейсный КСПВГ / DB-9", "kit-345К.2-КБ1.json", 25, issue=False)
    S["card708"] = _card(eng, "708К.2", "КБ1", "Кабель питания контроллера", "kit-708К.2-КБ1.json", 40, issue=True, tweak=_branch_708)
    # TC-E: the same ETK on 3 and 17 ПФ blocks (invented products), to see the scheme at all three sizes.
    S["card3pf"] = _card(eng, "999К.2", "КБ1", "Кабель К3, открытые концы (демо)", "kit-720К.-КБ1.json", 500, issue=True, tweak=_simple_3)
    S["card17pf"] = _card(eng, "999К.3", "КБ1", "Жгут ЖД-8 (демо)", "kit-708К.2-КБ1.json", 24, issue=True, tweak=_harness_17)
    # T2R: the shape of a real shop card — 8 kits in the first column, long arrow items (invented texts).
    S["card16real"] = _card(eng, "999К.4", "КБ1", "Жгут ЖД-16 (демо)", "kit-708К.2-КБ1.json", 500, issue=True,
                            tweak=_real_route(_REAL_16_BLOCKS, _REAL_16_EDGES))
    # Комплектации создаются из Google-расчёта; демо-комплектацию для генератора кладёт seed_kitset.py прямо в базу.
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed_kitset.py")],
                       cwd=BACKEND, env=dict(os.environ, ERP_DATABASE_URL=DB_URL, PYTHONUTF8="1"),
                       capture_output=True, text=True, encoding="utf-8")
    print("  kitset:", (r.stdout or r.stderr)[-300:].strip())


# ── 7. Production ───────────────────────────────────────────────────────────────────────────────────


def _scheme_tasks(m, sm, vk, ops):
    """Task on 708К.2 КБ1 (the 6-block card) in four ПФ states, for the scheme's production progress (TC-E):
    ПФ 1–2 done (40 of 40), ПФ 3 in work (18 of 40, Смирнова), ПФ 4 waits for it (assigned to Волков), ПФ 5–6 not
    assigned. Only the calls the rest of the seed uses: create, /share, work/start, work/submit."""
    card = S.get("card708")
    if not card:
        return
    made = m.ok("POST", "/api/production/tasks", "tasks", json={"techcard_id": card["id"], "quantity": 40, "deadline": D(15)})
    if not made:
        return
    task = made["task"]
    top = task["operations"]
    if len(top) < 6:
        print("  scheme tasks: the task has", len(top), "operations, expected 6 ПФ")
        return

    def share(index, who_name):
        nonlocal task
        fresh = next((t for t in (m.ok("GET", "/api/production/tasks") or {}).get("tasks", []) if t["id"] == task["id"]), task)
        r = m.ok("POST", f"/api/production/tasks/{task['id']}/operations/{top[index]['id']}/share", "shares", json={
            "version": fresh["version"], "operator_id": ops[who_name], "quantity": 40, "requested_start": None})
        if r:
            task = r["task"]
        return r

    def work(who, index, inputs, good):
        st = who.ok("POST", f"/api/production/tasks/{task['id']}/operations/{top[index]['id']}/work/start", "work_sessions",
                    json={"inputs": inputs, "materials": []})
        if not st:
            return None
        done = who.ok("POST", f"/api/production/work/{st['session']['id']}/submit", "boxes",
                      json={"good_quantity": str(good), "defect_quantity": "0"})
        return done["box"] if done else None

    boxes = []
    for index, (who, name) in enumerate(((sm, "Смирнова Елена"), (vk, "Волков Дмитрий"))):
        if share(index, name):
            boxes.append(work(who, index, [], 40))
    if len(boxes) == 2 and all(boxes) and share(2, "Смирнова Елена"):
        work(sm, 2, [b["number"] for b in boxes], 18)
    share(3, "Волков Дмитрий")


@step("7. Production")
def production():
    m, sm, vk, qc = S["ivanov.master"], S["smirnova.op"], S["volkov.op"], S["lebedeva.qc"]
    ops = {o["name"]: o["id"] for o in m.ok("GET", "/api/production/operators")["operators"]}
    m.call("PUT", "/api/production/calendar", json={
        "holidays": ["2026-11-04"],
        "shift": {"weekdays": [0, 1, 2, 3, 4], "start": "09:00", "finish": "18:00",
                  "breaks": [["13:00", "14:00"]], "effective_hours": "8"},
        "absences": [{"operator_id": ops["Волков Дмитрий"], "from_date": D(12), "to_date": D(16), "kind": "Отпуск"}]})
    card1, card2 = S.get("card1"), S.get("card2")
    if not card1:
        return
    t1 = m.ok("POST", "/api/production/tasks", "tasks", json={"techcard_id": card1["id"], "quantity": 100, "deadline": D(20)})
    t2 = m.ok("POST", "/api/production/tasks", "tasks", json={"techcard_id": card2["id"], "quantity": 40, "deadline": D(25)}) if card2 else None
    if not t1:
        return
    task = t1["task"]
    codes = list(dict.fromkeys(o["code"] for tt in (t1, t2) if tt for o in tt["task"]["operations"]))
    for name, stars in (("Смирнова Елена", 5), ("Волков Дмитрий", 4)):
        m.call("PUT", f"/api/production/skills/{ops[name]}", json={"skills": [
            {"operation_code": c, "allowed": True, "stars": stars, "coefficient": "1"} for c in codes]})
    pv = m.ok("POST", f"/api/production/tasks/{task['id']}/schedule",
              json={"version": task["version"], "replan": False, "max_crew": 2})
    if pv:
        ap = m.ok("POST", f"/api/production/tasks/{task['id']}/schedule/apply", "task_scheduled", json={
            "version": task["version"], "replan": False, "max_crew": 2,
            "transfer_batch": pv["variants"][0]["transfer_batch"]})
        if ap:
            task = ap["task"]
    # task 2: scheduled too, then driven through the whole route (op by op) up to ОТК / ГП. A box handed in is taken by
    # the next operation at once: the master's «confirm» step is gone since 13.10 (POST …/confirm answers 405).
    task2 = None
    if t2:
        tk2 = t2["task"]
        pv2 = m.ok("POST", f"/api/production/tasks/{tk2['id']}/schedule",
                   json={"version": tk2["version"], "replan": False, "max_crew": 2})
        if pv2:
            ap2 = m.ok("POST", f"/api/production/tasks/{tk2['id']}/schedule/apply", "task_scheduled", json={
                "version": tk2["version"], "replan": False, "max_crew": 2,
                "transfer_batch": pv2["variants"][0]["transfer_batch"]})
            if ap2:
                tk2 = ap2["task"]
        prev = None
        for i, op in enumerate(tk2["operations"]):
            who = sm if i % 2 == 0 else vk
            ws = who.ok("POST", f"/api/production/tasks/{tk2['id']}/operations/{op['id']}/work/start", "work_sessions",
                        json={"inputs": [prev["number"]] if prev else [], "materials": []})
            if not ws:
                break
            dn = who.ok("POST", f"/api/production/work/{ws['session']['id']}/submit", "boxes",
                        json={"good_quantity": "40", "defect_quantity": "0"})
            if not dn:
                break
            prev = dn["box"]
        S["last_box2"] = prev
        if prev:
            iid = None
            ins2 = qc.ok("POST", "/api/production/instruments", "instruments", json={
                "inventory_number": "ИНВ-0143", "name": "Штангенциркуль ШЦ-150", "instrument_type": "Линейный",
                "verification_number": "СП-2026/0418", "verified_at": D(-45), "verification_due": D(320)})
            iid = (ins2 or {}).get("instrument", {}).get("id")
            r = qc.ok("POST", f"/api/production/boxes/{prev['id']}/qc", "qc_inspections", json={
                "version": prev["version"], "accepted": 39, "rejected": 1,
                "defect_character": "Несоответствие длины", "defect_description": "Длина за пределами допуска",
                "instrument_ids": [iid] if iid else []})
            print("  qc:", bool(r))
            if r and r.get("box"):
                S["last_box2"] = r["box"]
    # execution on task 1 (the fitter's «Мои задания» of the stage-3 demo): op1 done by Смирнова in two boxes (97 good,
    # 3 scrap); Волков takes the 60-box into op2 and hands in 60 — op2 has handed part, 37 more wait in op1's box;
    # op3 is split: Смирнова 40, Волков 60 («ваша доля 40 из 100», «можно начать: 40 шт»); op4 waits for op3.
    first = task["operations"][0]
    st = sm.ok("POST", f"/api/production/tasks/{task['id']}/operations/{first['id']}/work/start", "work_sessions",
               json={"inputs": [], "materials": []})
    if st:
        done = sm.ok("POST", f"/api/production/work/{st['session']['id']}/submit", "boxes", json={
            "good_quantity": "60", "defect_quantity": "2", "defect_character": "Обрыв жилы",
            "defect_description": "Брак при резке, 2 шт"})
        if done:
            S["box1"] = done["box"]
            st2 = sm.ok("POST", f"/api/production/tasks/{task['id']}/operations/{first['id']}/work/start", "work_sessions",
                        json={"inputs": [], "materials": []})
            if st2:
                sm.ok("POST", f"/api/production/work/{st2['session']['id']}/submit", "boxes", json={
                    "good_quantity": "37", "defect_quantity": "1", "defect_character": "Повреждение изоляции",
                    "defect_description": "Царапина изоляции при укладке"})
    second = task["operations"][1]
    box = S.get("box1")
    if box:
        ws = vk.ok("POST", f"/api/production/tasks/{task['id']}/operations/{second['id']}/work/start", "work_sessions",
                   json={"inputs": [box["number"]], "materials": []})
        if ws:
            vk.ok("POST", f"/api/production/work/{ws['session']['id']}/submit", "boxes",
                  json={"good_quantity": "60", "defect_quantity": "0"})
    fresh = next((item for item in (m.ok("GET", "/api/production/tasks") or {}).get("tasks", []) if item["id"] == task["id"]), None)
    if fresh and len(fresh["operations"]) > 2:
        task = fresh
        third = task["operations"][2]
        shared = m.ok("POST", f"/api/production/tasks/{task['id']}/operations/{third['id']}/share", "shares", json={
            "version": task["version"], "operator_id": ops["Смирнова Елена"], "quantity": 40, "requested_start": None})
        if shared:
            task = shared["task"]
    defects = m.ok("GET", "/api/production/defects")
    rows = (defects or {}).get("defects") or []
    if rows:
        d = sorted(rows, key=lambda x: x["number"])[0]
        m.ok("POST", f"/api/production/defects/{d['id']}/decide", "defect_decisions",
             json={"version": d["version"], "disposition": "Списание", "act_reference": "АКТ-БР-014"})
    # Реестр проектов меняет только «Проекты: правка» (#1279) — мастер его не пишет, пишет руководитель.
    S["adm"].ok("PUT", "/api/production/plan/projects-snapshot", json={"projects": [
        {"project": "614К.1", "customer": "ООО «Стойка-Про»", "opened_on": D(-20), "deadline": D(25), "status": "В работе", "terminal": False},
        {"project": "621К.2", "customer": "АО «ПромАвтоматика»", "opened_on": D(-10), "deadline": D(40), "status": "Новый", "terminal": False},
        {"project": "708К.2", "customer": "ООО «Контроллер»", "opened_on": D(-30), "deadline": D(15), "status": "В работе", "terminal": False}]})
    for ev in (
        {"project": "614К.1", "kind": "deadline", "deadline": D(25)},
        {"project": "614К.1", "kind": "note", "text": "Клиент согласовал замену разъёма на Molex Micro-Fit"},
        {"project": "621К.2", "kind": "block", "blocker": "ОЖИД КОМПЛ", "text": "Ждём КСПВГ и DB-9 от поставщика"},
        {"project": "614К.1", "kind": "stage", "item_index": "КБ1", "value": "В работе"},
        {"project": "614К.1", "kind": "tcReview", "item_index": "КБ1", "value": "проверена"},
        # «КБ набрана» — отметка проекта, не этап (владелец 29.10); «ТК готова» оставлена по факту.
        {"project": "708К.2", "kind": "mark", "field": "kit_picked", "value": "да"},
    ):
        m.ok("POST", "/api/production/plan/events", "plan_events", json=ev)
    _scheme_tasks(m, sm, vk, ops)
    S["task1"] = task


# ── 7b. Marking pult (ОБ.101 / ОБ.102 on one Godex, a labels group with a sized ETK) ────────────────────────────────

LABEL_MATERIAL = "Этикетка 25×9 мм, лента Vell VL-S641"
GODEX = {"machine_id": "demo-godex-pc", "pc": "Цех-Godex", "printer": "Godex EZ2350i"}


def _sqlite_path():
    if not DB_URL.startswith("sqlite"):
        raise RuntimeError("Marking pult fixtures write straight into a local SQLite demo base")
    path = DB_URL.split(":///", 1)[1]
    path = path if os.path.isabs(path) else os.path.join(BACKEND, path)
    if not os.path.isfile(path):  # sqlite3.connect would silently create an empty file
        raise RuntimeError(f"Marking pult fixtures: SQLite-файл демо-базы не найден: {path}")
    return path


def _marking_card(eng, m):
    """716К.1 КБ1 — the FAKRA cable of the generator fixtures: tape labels PF (own «Этикетки» block), {№} mark, label size
    in the mark material and a wire diameter, issued and launched as a task → a «labels» cutting group."""
    import sqlite3
    fixture = os.path.join(BACKEND, "..", "frontend", "src", "__fixtures__", "fakra1116Configs.json")
    cfgs = {row["kb"]: row["config"] for row in json.load(open(fixture, encoding="utf-8"))}
    cfg = json.loads(json.dumps(cfgs["КБ1"]))
    cfg.update(projectNo="716К.1", assemblyIndex="КБ1", assemblyName="Кабель FAKRA камеры", partQty=12)
    numbered = "716К.1-{№:3}"
    cfg["coax"]["marks"][0]["text"] = numbered
    for op in cfg["ops"]:
        if op.get("markMaterial") == "tape":
            op["marks"][0]["text"] = numbered
    db = sqlite3.connect(_sqlite_path())
    # The server resolves a template by its stored id (a slug); the generator fixtures name it by the code.
    ids = dict(db.execute("SELECT code, id FROM techcard_operation_templates"))
    for op in cfg["ops"]:
        op["templateId"] = ids.get(op["templateId"], op["templateId"])
    created = eng.ok("POST", "/api/techcards/projects", "techcards", json={
        "project": "716К.1", "item_index": "КБ1", "product_name": "Кабель FAKRA камеры", "deadline": D(25)})
    built = created and eng.ok("POST", f"/api/techcards/projects/{created['id']}/build", "techcards_built",
                               json={"version": created["version"], "config": cfg})
    if not built:
        db.close()
        return None
    # What the generator does not write today: the label size in the mark material (the pult reads «W×H мм» from it)
    # and a wire with its outer diameter (БД.ПРОВ). Patched before the issue, so the issued revision carries both.
    keys = (created["id"], created["id"].replace("-", ""))
    row = db.execute("SELECT document FROM techcard_projects WHERE id IN (?, ?)", keys).fetchone()
    if row is None:
        db.close()
        raise RuntimeError("716К.1: карта не найдена в базе")
    document = json.loads(row[0])
    for op in document["operations"]:
        for mark in (op.get("fields") or {}).get("marks") or []:
            mark["material"] = LABEL_MATERIAL
        if op["type"] == "coaxCut":
            op["fields"]["wires"] = [{"name": "RTK 031", "art": "RTK 031", "qty": 1, "length": "4855", "pins": [],
                                      "outerDiameter": 2.9, "conductorDiameter": 0.81}]
    db.execute("UPDATE techcard_projects SET document = ? WHERE id IN (?, ?)",
               (json.dumps(document, ensure_ascii=False), *keys))
    db.commit()
    db.close()
    # The patch above changed the stored document: the version moved on, the warnings are the card's own.
    fresh = eng.ok("GET", f"/api/techcards/projects/{created['id']}") or built
    issued = _issue_card(eng, {**fresh, "id": created["id"], "version": fresh.get("version", built["version"])})
    card = issued or built
    made = m.ok("POST", "/api/production/tasks", "tasks", json={"techcard_id": card["id"], "quantity": 12, "deadline": D(20)})
    print("  716К.1 task:", (made or {}).get("task", {}).get("number"))
    return made


def _godex():
    """The print PC of the Godex: an agent and its printer in the registry. last_seen is set a month ahead — «на связи» is
    «seen within 3 minutes», and a demo that goes offline while you look at it shows nothing."""
    import sqlite3
    from datetime import datetime
    seen = str(datetime.now() + timedelta(days=30))
    db = sqlite3.connect(_sqlite_path())
    db.execute("DELETE FROM warehouse_scan_agents WHERE machine_id = ?", (GODEX["machine_id"],))
    db.execute("INSERT INTO warehouse_scan_agents (machine_id, pc_name, version, ip_seen, ip_lan, scanners, legacy,"
               " first_seen, last_seen) VALUES (?, ?, '2.11.0', '192.168.1.40', '192.168.1.40', '[]', 0, ?, ?)",
               (GODEX["machine_id"], GODEX["pc"], seen, seen))
    db.execute("INSERT INTO warehouse_agent_printers (machine_id, name, driver, port, kind, present, last_seen,"
               " queue_version, hold) VALUES (?, ?, 'Godex EZ2350i', 'USB001', 'gdi_png', 1, ?, 0, '')",
               (GODEX["machine_id"], GODEX["printer"], seen))
    db.commit()
    db.close()


@step("7b. Marking pult")
def marking_pult():
    if not BASE.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise RuntimeError("Marking pult fixtures: только локальный демо-API (127.0.0.1 / localhost)")
    _sqlite_path()  # refuses a non-SQLite or missing base before any HTTP write
    adm, eng, m = S["adm"], S["orlova.eng"], S["ivanov.master"]
    _marking_card(eng, m)
    _godex()
    base = "/api/production/marking"

    def machines():
        return {item["inventory_number"]: item for item in (adm.ok("GET", base + "/machines") or {}).get("machines", [])}

    # Правый край зоны — в печатной ширине Godex: этикетка 25 мм минус поля драйвера (~4,3 мм), иначе ERP отказывает.
    label = {"width_mm": 25, "height_mm": 9, "zones": [{"x": 1, "y": 1, "width": 19, "height": 7}], "blank_zones": [],
             "max_lines": 2, "max_font_mm": 4}
    for inventory, preset in (("ОБ.101", "92,5×20"), ("ОБ.102", "30×60")):
        machine = machines().get(inventory)
        if not machine:
            FAILS.append(f"[{CURRENT[0]}] marking: {inventory} нет в оборудовании")
            continue
        adm.ok("POST", f"{base}/machines/{machine['equipment_id']}/profiles", "marking_profiles",
               json={"name": "25×9", "geometry": label})
        for profile in machines()[inventory]["profiles"]:
            if profile["name"] in {"25×9", preset} and not profile["calibrated"]:
                adm.ok("PUT", f"{base}/profiles/{profile['id']}", "marking_calibrated", json={
                    "version": profile["version"], "calibrated": True, "geometry": profile["geometry"]})
        adm.ok("PUT", f"{base}/machines/{machine['equipment_id']}/binding", "marking_bindings", json={
            "version": 0, "machine_id": GODEX["machine_id"], "printer": GODEX["printer"]})
    # One manual batch for the journal of ОБ.101 («Свой текст»: no serials, journaled).
    machine = machines().get("ОБ.101") or {}
    profile = next((p for p in machine.get("profiles", []) if p["name"] == "25×9"), None)
    if profile:
        body = {"profile_id": profile["id"], "profile_version": profile["version"], "order": "listed", "trial": False,
                "lines": [{"text": "X1 питание", "quantity": 2}, {"text": "X2 сигнал", "quantity": 2}]}
        shown = adm.ok("POST", base + "/manual/preview", json=body)
        if shown:
            adm.ok("POST", base + "/manual/batches", "marking_manual_batches", json={
                **body, "manifest_hash": shown["manifest_hash"], "idempotency_key": "demo-manual-1"})


# ── 8. Fulfillment (issues) ─────────────────────────────────────────────────────────────────────────


@step("8. Fulfillment")
def fulfillment():
    sid, eng = S["sidorova.wh"], S["orlova.eng"]
    lots = {l["article"]: l for l in sid.ok("GET", "/api/stock")["lots"]}
    mgtf = next((l for a, l in lots.items() if a.startswith("Провод МГТФ")), None)
    jst = next((l for a, l in lots.items() if a.startswith("Клемма JST XH")), None)
    molex = lots.get("MOLEX-430250800")
    pvam = lots.get("PVAM-1.5-BL")
    print("  lots:", [a[:22] for a in lots])

    def make(purpose, lines, dl):
        r = eng.ok("POST", "/api/issues", "issues", json={"purpose": purpose, "deadline": D(dl), "lines": lines})
        return r["request"] if r else None

    def bind(req, pairs):
        for line, lot in zip(req["lines"], pairs):
            if lot is None:
                continue
            r = sid.ok("POST", f"/api/issues/{req['id']}/lines/{line['id']}/bind",
                       json={"version": req["version"], "lot_id": lot["id"]})
            if r:
                req = r["request"]
        return req

    def adv(req, path, **extra):
        r = sid.ok("POST", f"/api/issues/{req['id']}/{path}", json={"version": req["version"], **extra})
        return r["request"] if r else req

    r1 = make("614К.1 / КБ1", [
        {"article": "МГТФ", "name": "Провод МГТФ 0.35 мм² белый", "unit": "м", "requirement": "120"},
        {"article": "JST", "name": "Клемма JST XH 2.54 мм, 4 pin, розетка", "unit": "шт", "requirement": "100"}], 6)
    if r1:
        r1 = bind(r1, [mgtf, jst])
        r1 = adv(r1, "complete")
        r1 = adv(r1, "ready", handout_location="Полка выдачи 2")
        r1 = adv(r1, "issue", received_by={"name": "Смирнова Елена"})  # «Получил» обязателен
        print("  issue 1 status:", r1["status"])
    r2 = make("614К.1 / КБ2", [
        {"article": "MOLEX-430250800", "name": "Терминал Molex 43025-0800 (Micro-Fit)", "unit": "шт", "requirement": "80"}], 8)
    if r2:
        r2 = bind(r2, [molex])
        r2 = adv(r2, "complete")
        r2 = adv(r2, "ready", handout_location="Полка выдачи 3")
        print("  issue 2 status:", r2["status"])
    r3 = make("708К.2 / КБ1", [
        {"article": "ПВАМ", "name": "Провод ПВАМ 1,5 белый", "unit": "м", "requirement": "400"},
        {"article": "SMA", "name": "Разъём SMA вилка под RG-316", "unit": "шт", "requirement": "20"}], 12)
    if r3:
        r3 = bind(r3, [pvam, None])
        print("  issue 3 status:", r3["status"])
    make("621К.2 / КБ1", [
        {"article": "КСПВГ", "name": "Кабель КСПВГ 4х0.5", "unit": "м", "requirement": "300"},
        {"article": "DB9", "name": "Разъём DB-9 вилка на кабель", "unit": "шт", "requirement": "25"}], 18)


# ── 9. Shipping ─────────────────────────────────────────────────────────────────────────────────────


@step("9. Shipping")
def shipping():
    wh = S["adm"]
    m = S["ivanov.master"]
    wh.ok("POST", "/api/shipping/project-queue", "queue", json={"project": "614К.1", "customer": "ООО «Стойка-Про»", "assemblies": [
        {"item_index": "КБ1", "name": "Жгут питания стойки", "run": "100", "article": "ЖП-614-1"},
        {"item_index": "КБ2", "name": "Жгут питания блока Molex 12P", "run": "40", "article": "ЖП-614-2"}]})
    wh.ok("POST", "/api/shipping/goods", "goods", json={
        "project": "708К.2", "item_index": "КБ1", "customer": "ООО «Контроллер»", "article": "КП-708-1",
        "name": "Кабель питания контроллера", "ordered": "10", "unit": "шт"})
    goods = {g["item_index"]: g for g in wh.ok("GET", "/api/shipping/goods")["goods"] if g["project"] == "614К.1"}
    g1, g2 = goods.get("КБ1"), goods.get("КБ2")
    print("  good sample:", json.dumps(g1, ensure_ascii=False)[:300])
    handed = False
    box = S.get("last_box2")
    if box and g2 and box.get("status") == "Подтверждена":
        h = wh.ok("POST", "/api/shipping/finished-goods/accept", "acceptances",
                 json={"lines": [{"project": g2["project"], "item_index": g2["item_index"], "quantity": box["quantity"],
                                    "confirm_beyond_tasks": True}]})
        handed = bool(h)
        print("  acceptance:", handed)
    # Принимаем по КБ фактическое количество подтверждённой ОТК коробки (39 из 40), не весь заказ.
    # КБ1 остаётся в цеху; обе демонстрационные отгрузки — из принятой КБ2.
    goods = {g["item_index"]: g for g in wh.ok("GET", "/api/shipping/goods")["goods"] if g["project"] == "614К.1"}
    g2 = goods.get("КБ2")
    print("  КБ2 accepted:", (g2 or {}).get("accepted"))
    wh.ok("PUT", "/api/shipping/project-addressee", json={
        "project": "614К.1", "receiver": "ООО «Стойка-Про»", "shipping_point": "г. Тула, ул. Оружейная, 12",
        "contact": "Соколов А.", "phone": "+7 900 555-01-14", "terms": "ДОСТАВКА ТК", "carrier": "СДЭК",
        "upd_type": "ЭДО"})
    if g2 and handed:
        made = wh.ok("POST", "/api/shipping/shipments", "shipments", json={
            "customer": "ООО «Стойка-Про»", "receiver": "ООО «Стойка-Про»", "shipping_point": "г. Тула, ул. Оружейная, 12",
            "contact": "Соколов А.", "phone": "+7 900 555-01-14", "terms": "ДОСТАВКА ТК", "carrier": "СДЭК",
            "upd_type": "ЭДО", "lines": [{"good_id": g2["id"], "quantity": "20"}]})
        if made:
            sh = made["shipment"]
            print("  shipment 1:", sh["status"])
            # Отгрузить можно только с № УПД и треком ТК (правило владельца 29.10 / 20.11): впишем их перед отгрузкой.
            docs = wh.ok("PUT", f"/api/shipping/shipments/{sh['id']}/documents", json={
                "version": sh["version"], "upd_type": "ЭДО", "upd_number": "УПД-0614/1", "upd_date": D(-1),
                "track_number": "SDEK-1048822031"})
            if docs:
                sh = docs["shipment"]
            s2 = wh.ok("POST", f"/api/shipping/shipments/{sh['id']}/ship", "shipments_shipped", json={"version": sh["version"]})
            if s2:
                print("  shipment 1 ->", s2["shipment"]["status"])
        made = wh.ok("POST", "/api/shipping/shipments", "shipments", json={
            "customer": "ООО «Стойка-Про»", "receiver": "ООО «Стойка-Про»", "shipping_point": "г. Тула, ул. Оружейная, 12",
            "terms": "САМОВЫВОЗ", "upd_type": "БУМАГА", "lines": [{"good_id": g2["id"], "quantity": "15"}]})
        if made:
            print("  shipment 2:", made["shipment"]["status"])
    # Реестр изделий: КБ, которую склад принял и отгрузил по штукам, без заводских номеров (как КБ до 14.10 на проде).
    wh.ok("POST", "/api/shipping/goods", "goods", json={
        "project": "591К.3", "item_index": "КБ3", "customer": "ООО «Приборы»", "article": "КШ-591-3",
        "name": "Шлейф управления без номеров", "ordered": "200", "unit": "шт"})
    bare = next((g for g in wh.ok("GET", "/api/shipping/goods")["goods"] if g["project"] == "591К.3" and g["item_index"] == "КБ3"), None)
    if bare and wh.ok("POST", "/api/shipping/finished-goods/accept", "acceptances", json={"lines": [
            {"project": "591К.3", "item_index": "КБ3", "quantity": "200", "confirm_beyond_tasks": True}]}):
        bare = next(g for g in wh.ok("GET", "/api/shipping/goods")["goods"] if g["project"] == "591К.3" and g["item_index"] == "КБ3")
        made = wh.ok("POST", "/api/shipping/shipments", "shipments", json={
            "customer": "ООО «Приборы»", "receiver": "ООО «Приборы»", "shipping_point": "г. Москва, ул. Складская, 3",
            "contact": "Орлов П.", "phone": "+7 900 555-01-91", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО",
            "lines": [{"good_id": bare["id"], "quantity": "150"}]})
        if made:
            sh = made["shipment"]
            docs = wh.ok("PUT", f"/api/shipping/shipments/{sh['id']}/documents", json={
                "version": sh["version"], "upd_type": "ЭДО", "upd_number": "УПД-0591/1", "upd_date": D(-1), "track_number": "SAMOVYVOZ-1"})
            if docs:
                sh = docs["shipment"]
            done = wh.ok("POST", f"/api/shipping/shipments/{sh['id']}/ship", "shipments_shipped", json={"version": sh["version"]})
            print("  КБ без номеров 591К.3 КБ3 ->", (done or {}).get("shipment", {}).get("status"))


# ── 9b. Отгрузили не ту КБ ────────────────────────────────────────────────────

WRONG_ITEM_PROJECT = "900К.2"
WRONG_ITEM_KBS = {
    "КБ1": "Кабель питания блока управления, 3 м", "КБ2": "Кабель питания блока датчиков, 3 м", "КБ3": "Жгут панели индикации",
    "КБ4": "Жгут пульта оператора", "КБ5": "Жгут стойки питания, 5 жил", "КБ6": "Жгут стойки питания, 6 жил",
    "КБ7": "Жгут стойки питания, 7 жил", "КБ8": "Кабель заземления стойки", "КБ9": "Кабельная сборка RG-316 SMA вилка — N розетка, 1500 мм",
    "КБ10": "Кабельная сборка RG-316 SMA вилка — N розетка, 3000 мм", "КБ11": "Жгут вентиляторов", "КБ12": "Жгут подсветки",
    "КБ13": "Кабель интерфейсный RS-485", "КБ14": "Кабель интерфейсный Ethernet", "КБ15": "Жгут аварийной кнопки", "КБ16": "Перемычка корпусная",
}


def wrong_item_boxes() -> list[dict]:
    """Короба отправки: 58 шт, принятые как КБ7, лежат в коробах 5–8 вперемешку с КБ9 и КБ10."""
    boxes = [{"КБ5": 2, "КБ7": 2}, {"КБ1": 10, "КБ2": 10}, {"КБ3": 10, "КБ4": 10}, {"КБ6": 10, "КБ8": 10},
             {"КБ9": 5, "КБ7": 15}, {"КБ7": 15, "КБ9": 5}, {"КБ10": 4, "КБ7": 14}, {"КБ7": 14, "КБ10": 6},
             *({item: 5} for item in ("КБ11", "КБ11", "КБ12", "КБ12", "КБ13", "КБ13")), {"КБ14": 10}, {"КБ15": 10, "КБ16": 10}]
    return [{"kind": "Коробка", "dims": "60х40х40", "net": "8", "gross": "8,6",
             "items": [{"item_index": item, "quantity": str(quantity)} for item, quantity in box.items()]} for box in boxes]


@step("9b. Отгрузили не ту КБ")
def wrong_item():
    """«Исправить позицию…» (0272): 58 шт КБ5 приняли, упаковали и отгрузили как КБ7, отправка уже закрыта."""
    wh, project = S["adm"], WRONG_ITEM_PROJECT
    wh.ok("POST", "/api/shipping/project-queue", "queue", json={"project": project, "customer": "ООО «Пример»", "assemblies": [
        {"item_index": item, "name": name, "run": "60" if item in ("КБ5", "КБ7") else "40", "article": f"ЖП-900-{item[2:]}"}
        for item, name in WRONG_ITEM_KBS.items()]})
    card = wh.ok("PUT", "/api/shipping/project-addressee", json={
        "project": project, "version": 0, "receiver": "ООО «Пример»", "shipping_point": "г. Тверь, ул. Примерная, 1", "contact": "Иванова О.",
        "phone": "+7 900 555-01-90", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО"})

    def accept(day: int, items: dict) -> None:
        wh.ok("POST", "/api/shipping/finished-goods/accept", "acceptances", json={"received_at": D(day), "lines": [
            {"project": project, "item_index": item, "quantity": str(quantity), "confirm_beyond_tasks": True} for item, quantity in items.items()]})

    def pack(items: dict, into: dict | None) -> dict | None:
        goods = {good["item_index"]: good for good in wh.ok("GET", "/api/shipping/goods")["goods"] if good["project"] == project}
        made = wh.ok("POST", "/api/shipping/project-ship", "shipments", json={
            "project": project, "addressee_version": ((card or {}).get("addressee") or {}).get("version", 1), "confirm_beyond_order": True,
            "lines": [{"good_id": goods[item]["id"], "version": goods[item]["version"], "quantity": str(quantity)} for item, quantity in items.items()],
            **({"shipment_id": into["id"], "shipment_version": into["version"]} if into else {})})
        return (made or {}).get("shipment")

    first = {item: 10 for item in ("КБ1", "КБ2", "КБ3", "КБ4", "КБ6", "КБ8")}
    second = {item: 10 for item in WRONG_ITEM_KBS if item not in {"КБ5", "КБ7", *first}}
    accept(-6, {"КБ5": 2, "КБ7": 2, **first})
    shipment = pack({"КБ5": 2, "КБ7": 2, **first}, None)
    accept(-5, {"КБ7": 58})  # ошибка: это КБ5
    accept(-4, second)
    shipment = shipment and pack({"КБ7": 58, **second}, shipment)
    if not shipment:
        return
    for path, body in (("boxes", {"boxes": wrong_item_boxes()}),
                       ("documents", {"upd_type": "ЭДО", "upd_number": "УПД-0900/1", "upd_date": D(-1), "upd_url": "https://edo.example.test/upd-0900"})):
        answer = wh.ok("PUT", f"/api/shipping/shipments/{shipment['id']}/{path}", json={"version": shipment["version"], **body})
        shipment = answer["shipment"] if answer else shipment
    done = wh.ok("POST", f"/api/shipping/shipments/{shipment['id']}/ship", "shipments_shipped", json={"version": shipment["version"]})
    print("  отправка с чужой КБ ->", (done or {}).get("shipment", {}).get("status"))


# ── 9c. Заказчики ─────────────────────────────────────────────────────────────

CUSTOMERS_URL = "/api/shipping/customers"
# (заказчик, проект, данные доставки) — накопленное собирается само из карточек; все организации, адреса и люди выдуманы.
CUSTOMER_CARDS = [
    ("ООО «Берёзка»", "920К.1", {"shipping_point": "г. Тула, ул. Примерная, д. 5", "contact": "Берёзкин Олег", "phone": "+7 900 555-20-01", "carrier": "СДЭК"}),
    ("ООО «Берёзка»", "921К.1", {"shipping_point": "г. Тула, ул. Примерная, д. 5, склад 2, въезд со двора, звонить за час", "contact": "О. Берёзкин",
                                "phone": "+7 900 555-20-01", "carrier": "Деловые линии"}),
    ("ООО «Берёзка»", "921К.3", {"shipping_point": "г. Тула, ул. Примерная, д. 5", "contact": "Берёзкин Олег", "phone": "+7 900 555-20-01", "carrier": "СДЭК"}),
    ("ООО «Гвоздика Связь»", "922К.1", {"shipping_point": "г. Клин, Опытный пр-д, д. 14", "contact": "Гвоздиков Пётр", "phone": "+7 900 555-20-02", "carrier": "СДЭК"}),
    ("ООО «Гвоздика Связь»", "922К.2", {"shipping_point": "г. Клин, Опытный пр-д, д. 14", "contact": "Гвоздиков Пётр", "phone": "+7 900 555-20-03", "carrier": "СДЭК"}),
    ("ООО «Клевер Системс»", "923К.1", {"shipping_point": "г. Рязань, ул. Учебная, д. 40", "contact": "Клеверова Мария Викторовна", "phone": "+7 900 555-20-04", "terms": "САМОВЫВОЗ"}),
    ("ООО «Мимоза Инструментальные Измерительные Комплексы»", "924К.1", {"shipping_point": "г. Калуга, ул. Образцовая, д. 24, корп. 2, помещение 3",
                                "contact": "Мимозина Вера", "phone": "+7 900 555-20-05 доб. 114", "carrier": "Деловые линии"}),
    ("ООО «Мимоза Инструментальные Измерительные Комплексы»", "924К.2", {"shipping_point": "г. Калуга, ул. Образцовая, д. 24", "contact": "Мимозина В.",
                                "phone": "+7 900 555-20-05", "carrier": "Деловые линии"}),
    ("ООО «Фиалка»", "925К.1", {"shipping_point": "г. Тверь, наб. Показательная, д. 7", "contact": "Фиалкин Иван", "phone": "+7 900 555-20-06", "carrier": "Почта России"}),
    ("ООО «Ромашка»", "901К.1", {"shipping_point": "г. Тула, ул. Мира, д. 1", "contact": "Иванов Иван", "phone": "+7 900 555-20-07", "carrier": "СДЭК"}),
    ("ООО «Ромашка»", "901К.2", {"shipping_point": "г. Калуга, ул. Садовая, д. 24", "contact": "Петрова Анна Сергеевна", "phone": "+7 900 555-20-08", "carrier": "СДЭК"}),
]
# Названия, за которыми в справочнике никого нет: (проект, как написано). Тёзок «Ирис» двое, «Астра Приборы» — в архиве,
# у «Ромашки» в справочнике другой ИНН.
LOOSE_NAMES = [("926К.1", "Клевер завод"), ("926К.2", "Клевер завод"), ("927К.1", "ООО «Ирис»"), ("928К.1", "ООО «Астра Приборы»"),
               ("929К.1", "ИП Ландышев П. П., ИНН 500000000100"), ("929К.2", "ООО «Ромашка», ИНН 7700000048")]
# Как писали до проверок при вводе: теперь такое через экран не сохранить, а в накопленном оно осталось.
OLD_VALUES = [("address", "Самовывоз", "", 3), ("address", "тула примерная 5", "", 1), ("contact", "Берёзкин Олег Иванович", "уточнить", 1), ("carrier", "самовывоз", "", 1)]


def _old_values(customer_id: str) -> None:
    """Неразобранные значения в прежних написаниях — прямо в SQLite демо-базы."""
    import sqlite3
    now = f"{TODAY - timedelta(days=60)} 10:00:00.000000"
    with sqlite3.connect(_sqlite_path(), timeout=30) as db:
        for kind, value, extra, uses in OLD_VALUES:
            db.execute("INSERT INTO shipping_customer_uses (id, customer_id, kind, key, value, extra, uses, last_used_at, last_project, decided_by, version, sets_carrier) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '920К.1', '', 1, 0)",
                       (uuid.uuid4().hex, uuid.UUID(customer_id).hex, kind, f"{value.casefold()}|{extra}", value, extra, uses, now))
    bump("customer_old_values", len(OLD_VALUES))


def _customer_shipment(wh, project: str, name: str, card: dict, day: int) -> None:
    """Принятая и отгруженная КБ проекта: у заказчика появляется отправка."""
    if not wh.ok("POST", "/api/shipping/finished-goods/accept", "acceptances", json={"received_at": D(day), "lines": [
            {"project": project, "item_index": "КБ1", "quantity": "10", "confirm_beyond_tasks": True}]}):
        return
    good = next(item for item in wh.ok("GET", "/api/shipping/goods")["goods"] if item["project"] == project)
    made = wh.ok("POST", "/api/shipping/shipments", "shipments", json={
        "customer": name, "receiver": name, "shipping_point": card["shipping_point"], "contact": card["contact"], "phone": card["phone"],
        "terms": "САМОВЫВОЗ", "upd_type": "ЭДО", "lines": [{"good_id": good["id"], "quantity": "10"}]})
    for method, path, body in (("PUT", "documents", {"upd_type": "ЭДО", "upd_number": f"УПД-{project[:3]}/{project[-1]}", "upd_date": D(-1)}), ("POST", "ship", {})):
        if not made:
            return
        shipment = made["shipment"]
        made = wh.ok(method, f"/api/shipping/shipments/{shipment['id']}/{path}", json={"version": shipment["version"], **body})
    bump("customer_shipments")


@step("9c. Заказчики")
def customers():
    """Справочник заказчиков, как на проде: у большинства ничего не разобрано, есть пустые, архивный и два тёзки с разными ИНН —
    и названия на проектах, за которыми в справочнике никого нет."""
    wh = S["adm"]
    # Сам заказчик не заводится: карточки пишут накопленное только тем, кто уже есть в справочнике.
    for name in dict.fromkeys(name for name, _, _ in CUSTOMER_CARDS):
        wh.ok("POST", CUSTOMERS_URL, "customers", json={"name": name})
    for name, project, card in CUSTOMER_CARDS:
        wh.ok("POST", "/api/shipping/project-queue", "queue", json={"project": project, "customer": name, "assemblies": [
            {"item_index": "КБ1", "name": "Жгут питания прибора", "run": "10", "article": f"ЖП-{project[:3]}-{project[-1]}"}]})
        wh.ok("PUT", "/api/shipping/project-addressee", "customer_cards", json={
            "project": project, "version": 0, "receiver": name, "terms": "ДОСТАВКА ТК", "upd_type": "ЭДО", **card})
    for name, project, card in CUSTOMER_CARDS:
        if project in ("921К.3", "924К.1", "901К.1", "901К.2"):
            _customer_shipment(wh, project, name, card, -8)

    def known(name: str) -> dict:
        return next(row for row in wh.ok("GET", CUSTOMERS_URL)["customers"] if row["name"] == name)

    def send(customer: dict, method: str, path: str, **body) -> dict:
        answer = wh.ok(method, f"{CUSTOMERS_URL}/{customer['id']}{path}", "customer_commands", json=body)
        return answer["customer"] if answer else customer

    def new(name: str, **fields) -> dict:
        return wh.ok("POST", CUSTOMERS_URL, "customers", json={"name": name, **fields})["customer"]

    _old_values(known("ООО «Берёзка»")["id"])
    # Разобран целиком: реквизиты, два адреса, получатели, проверен.
    done = known("ООО «Ромашка»")
    done = send(done, "PUT", "", version=done["version"], inn="7700000016", kpp="770001001", default_terms="ДОСТАВКА ТК",
                comment="Работают до 17:00, документы — только через ЭДО")
    for value in done["unsorted"]:
        done = send(done, "POST", f"/values/{value['id']}/add", version=value["version"],
                    **({} if value["kind"] == "carrier" else {value["kind"]: {"main": True}}))
    main = done["address_records"][0]
    done = send(done, "PUT", f"/addresses/{main['id']}", version=main["version"], comment="Въезд со двора, пропуск заказать за день")
    person = done["contact_records"][0]
    done = send(done, "PUT", f"/contacts/{person['id']}", version=person["version"], address_id=main["id"])
    send(done, "PUT", "", version=done["version"], verified=True)
    # Тёзки: одно название, разные ИНН.
    for inn, place in (("7700000087", "г. Тверь, ул. Образцовая, д. 9"), ("7700000094", "г. Рязань, Опытный пер., д. 2")):
        send(new("ООО «Ирис»", inn=inn, default_carrier="СДЭК"), "POST", "/addresses", text=place, main=True)
    new("ООО «Лютик»")
    gone = new("ООО «Астра Приборы»", inn="7700000030", comment="Договор закрыт")
    send(gone, "POST", "/archive", version=gone["version"])
    for project, name in LOOSE_NAMES:
        wh.ok("POST", "/api/shipping/project-queue", "queue", json={"project": project, "customer": name, "assemblies": [
            {"item_index": "КБ1", "name": "Жгут питания прибора", "run": "10", "article": f"ЖП-{project[:3]}-{project[-1]}"}]})
    wh.ok("PUT", "/api/shipping/project-addressee", "customer_cards", json={
        "project": "926К.1", "version": 0, "receiver": "Клевер завод", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО"})


# ── 10. Notifications ───────────────────────────────────────────────────────────────────────────────


@step("10. Notifications")
def notifications():
    outbox()
    for login in ("preview", "petrov.buyer", "sidorova.wh", "ivanov.master", "orlova.eng"):
        c = S["adm"] if login == "preview" else S[login]
        r = c.ok("GET", "/api/notifications")
        n = len(r.get("notifications") or r.get("items") or []) if isinstance(r, dict) else "?"
        print(f"  notifications for {login}: {n}")


@step("11. Quality screen fixtures")
def quality_screen():
    """Keep a queued coax box and a representative registry in the throw-away local demo."""
    if not BASE.startswith(("http://127.0.0.1:", "http://localhost:")) or not DB_URL.startswith("sqlite"):
        raise RuntimeError("Quality fixtures require a local SQLite demo instance")
    qc, master, fitter, eng = S["lebedeva.qc"], S["ivanov.master"], S["smirnova.op"], S["orlova.eng"]
    instruments = (qc.ok("GET", "/api/production/instruments") or {}).get("instruments", [])
    existing = {item["inventory_number"]: item for item in instruments}
    names = ["Planar S50180 — анализатор цепей векторный", "Arinst VNA-DL — анализатор цепей",
             "Мультиметр цифровой Fluke 87V", "Мегаомметр цифровой Е6-32", "Измеритель сопротивления МИКО-21",
             "Линейка металлическая измерительная 500 мм", "Микрометр гладкий МК 25", "Калибр-пробка контрольный",
             "Динамометр электронный ДМЭ-100", "Штангенциркуль цифровой ШЦЦ-150"]
    for index, name in enumerate(names, 2):
        number = f"СИ.{index:03d}"
        if number in existing:
            continue
        saved = qc.ok("POST", "/api/production/instruments", "quality_instruments", json={
            "inventory_number": number, "name": name, "doc_designation": name,
            "instrument_type": "ВАЦ" if index < 4 else "Измерительный прибор", "serial_number": f"2026-{index:04d}",
            "verification_number": f"ПВ-2026/{index:04d}" if index < 8 else None,
            "verified_at": D(-30) if index < 8 else None, "verification_due": D(330) if index < 8 else None,
            "storage_location": "ОТК, ЦАР" if index % 2 == 0 else "ОТК, ЖУК",
            "status": "Действует" if index < 8 else "Поверка не подтверждена"})
        if saved:
            existing[number] = saved["instrument"]
    parent = existing.get("СИ.002")
    if not parent:
        return
    for index, name in enumerate([
            "Переход коаксиальный измерительный N (вилка) — SMA (розетка)",
            "Набор калибровочных мер полного сопротивления SMA 50 Ом", "Кабель измерительный фазостабильный SMA–SMA"], 1):
        number = f"ПР.{index:03d}"
        if number not in existing:
            saved = qc.ok("POST", "/api/production/instruments", "quality_accessories", json={
                "inventory_number": number, "name": name, "doc_designation": name, "kind": "Принадлежность",
                "parent_id": parent["id"], "quantity": index, "storage_location": "ОТК, ЦАР"})
            if saved:
                existing[number] = saved["instrument"]
    if not parent.get("files"):
        for kind, file_name in (("Паспорт", "Паспорт Planar.pdf"), ("Руководство", "Руководство Planar.pdf")):
            qc.ok("POST", f"/api/production/instruments/{parent['id']}/files", "quality_files", json={
                "kind": kind, "file_name": file_name,
                "content_base64": base64.b64encode(b"%PDF-1.4\n% Local demo document\n%%EOF\n").decode()})
    coax_tasks = (qc.ok("GET", "/api/production/vswr/tasks") or {}).get("tasks", [])
    # Сборка 716К.1 из шага 7b тоже в очереди КСВН: пропускаем только если уже есть задание этой фикстуры (591К.3).
    if any("591К.3" in json.dumps(task, ensure_ascii=False) for task in coax_tasks):
        return
    card = eng.ok("POST", "/api/techcards/projects", "quality_techcards", json={
        "project": "591К.3", "item_index": "КБ1", "product_name": "Кабельная сборка RG-316 SMA–SMA", "deadline": D(12)})
    if not card:
        return
    document = {
        "operations": [{"code": "CTRL_VSWR_coax", "type": "coaxVswr", "title": "Контроль КСВН", "side": ""}],
        "build_config": {"ops": [{"type": "coaxVswr", "opNumber": "CTRL_VSWR_coax", "tOp": 60, "tPrep": 0}],
                         "coax": {"cableLength": 500, "cableArt": "RG-316", "cableName": "RG-316",
                                  "sideA": {"article": "SMA-J-1", "type": "SMA-male"},
                                  "sideB": {"article": "SMA-P-2", "type": "SMA-female"}}},
        "kit": {"part_quantity": "8"},
        "coaxVswrNorm": {"status": "ok", "reason": "", "vswrMax": 1.35, "bandMhz": [1000, 3000],
                         "source": "ЭТК 591К.3.КБ1"}}
    built = eng.ok("PUT", f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": document})
    if not built:
        return
    issued = eng.ok("POST", f"/api/techcards/projects/{card['id']}/issue", json={"version": built["version"]})
    if not issued:
        return
    launched = master.ok("POST", "/api/production/tasks", "quality_tasks", json={"techcard_id": card["id"], "quantity": 8, "deadline": D(12)})
    if not launched:
        return
    task = launched["task"]
    operator = next(item for item in master.ok("GET", "/api/production/operators")["operators"] if item["name"] == "Смирнова Елена")
    current_skills = (master.ok("GET", "/api/production/skills") or {}).get("skills", [])
    skills = [{key: value for key, value in item.items() if key != "operator_id"} for item in current_skills
              if item["operator_id"] == operator["id"] and item["operation_code"] != "CTRL_VSWR_coax"]
    master.ok("PUT", f"/api/production/skills/{operator['id']}", json={"skills": [*skills,
        {"operation_code": "CTRL_VSWR_coax", "allowed": True, "stars": 5, "coefficient": "1"}]})
    schedule = master.ok("POST", f"/api/production/tasks/{task['id']}/schedule",
                         json={"version": task["version"], "replan": False, "max_crew": 1})
    if schedule:
        master.ok("POST", f"/api/production/tasks/{task['id']}/schedule/apply", json={
            "version": task["version"], "replan": False, "max_crew": 1,
            "transfer_batch": schedule["variants"][0]["transfer_batch"]})
    session = fitter.ok("POST", f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start",
                        json={"inputs": [], "materials": []})
    if session:
        fitter.ok("POST", f"/api/production/work/{session['session']['id']}/submit", "quality_queued_boxes",
                  json={"good_quantity": "8", "defect_quantity": "0"})
    # Сборка с разъёмами на обоих концах: норма требует концы А и Б, поэтому замер — двухпортовый .s2p (S11 и S22).
    # Однопортовый CSV давал «Брак: Не измерен конец Б» даже при КСВН 1,22 < 1,35 (разбор 19.11).
    for position, peak in ((1, 1.22), (2, 1.42)):
        rows = "\n".join(f"{mhz} {(vswr - 1) / (vswr + 1):.6f} 0 0.8 0 0.8 0 {(vswr - 1) / (vswr + 1):.6f} 0"
                         for mhz, vswr in ((1000, 1.1), (1800, peak), (3000, 1.2)))
        content = f"# MHz S RI R 50\n{rows}\n".encode("utf-8")
        qc.ok("POST", "/api/production/vswr", "quality_measurements", json={
            "task_id": task["id"], "position": position, "instrument_id": parent["id"],
            "file_name": f"Изделие {position}.s2p", "file_base64": base64.b64encode(content).decode(), "file_confirmed": True})


@step("11b. Canonical instrument legacy link (0217)")
def instrument_catalog_link():
    """Add one frozen legacy identity; the other demo instruments stay canonical-only."""
    if not BASE.startswith(("http://127.0.0.1:", "http://localhost:")) or not DB_URL.startswith("sqlite"):
        raise RuntimeError("Instrument fixtures require a local SQLite demo instance")
    import sqlite3
    from sqlalchemy.engine import make_url

    instruments = S["adm"].ok("GET", "/api/references/instruments")["instruments"]
    item = next((row for row in instruments if row["inventory_number"] == "СИ.002"), None)
    if item is None:
        raise RuntimeError("Run quality_screen before the instrument link fixture")
    unit_id = uuid.uuid5(uuid.NAMESPACE_URL, "erp-demo/0217/legacy-unit").hex
    model_id = uuid.uuid5(uuid.NAMESPACE_URL, "erp-demo/0217/model").hex
    with sqlite3.connect(make_url(DB_URL).database) as db:
        db.execute("PRAGMA foreign_keys = ON")
        if db.execute("SELECT 1 FROM equipment_instrument_bindings WHERE unit_id = ?", (unit_id,)).fetchone():
            return
        db.execute("INSERT INTO equipment_models (id, name, article, maker, role, role_confirmed) "
                   "VALUES (?, ?, '', 'Planar', 'operational', 1)", (model_id, "Анализатор цепей Planar"))
        db.execute("INSERT INTO equipment_units (id, model_id, catalog, ob_measuring_id) VALUES (?, ?, 'ob_measuring', ?)",
                   (unit_id, model_id, unit_id))
        db.execute("INSERT INTO equipment_measuring_units "
                   "(id, tab, equipment_model_id, display_text, normalized_search, source_sheet, sort_key, fields) "
                   "VALUES (?, 'ob_measuring', ?, ?, ?, 'Демо', 'СИ.002', ?)",
                   (unit_id, model_id, "Старый снимок Planar", "planar", json.dumps({"Наименование": "Старый снимок Planar"})))
        db.execute("INSERT INTO equipment_instrument_bindings (unit_id, instrument_id) VALUES (?, ?)",
                   (unit_id, uuid.UUID(item["id"]).hex))
    bump("instrument_legacy_links")
    print(f"  legacy equipment={uuid.UUID(unit_id)} -> instrument={item['id']}")


def main():
    root = os.path.abspath(os.path.join(BACKEND, "..")).replace("\\", "/")
    root = root.lower() if os.name == "nt" else root
    worker = re.search(r"(/\.claude/worktrees/agent-|/erp-wt-)[^/]*$", root)
    if worker and (not os.environ.get("DEMO_BASE") or urlsplit(BASE).port in (8021, 5176)):
        print("Рабочая папка исполнителя: задайте DEMO_BASE=http://127.0.0.1:<порт из брифа> — порты по умолчанию 8021/5176 заняты просмотром владельца", file=sys.stderr)
        return 1
    S["adm"] = Client()
    for fn in (staff, requests_, handoff, procurement, rfq, receiving, stock, techcards, production, marking_pult, fulfillment, shipping, wrong_item, customers, notifications, quality_screen, instrument_catalog_link):
        fn()
    print("\nCOUNTS:", json.dumps(COUNT, ensure_ascii=False))
    print(f"FAILURES ({len(FAILS)}):")
    for f in FAILS:
        print(" -", f)
    if FAILS:
        print("\nSEED FAILED in steps:", "; ".join(dict.fromkeys(f[1:f.index("]")] for f in FAILS)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
