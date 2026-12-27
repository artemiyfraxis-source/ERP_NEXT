"""«Проекты» глазами менеджера (UX-проход 09.12.2026, макеты manager 01/02): срок, сколько осталось рабочих дней, сколько
изготовлено и отгружено, когда придут комплектующие — то, что раньше было разложено по плану, приёмке и складу ГП.

Только чтение. Факты те же, что у производственного плана и доски приёмки (`kitset_facts`, `project_deadline`,
`work_days_left`, сводка снабжения), так что числа совпадают с теми разделами."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.modules.production.plan import (
    KbProgress, ProjectStage, SupplySummary, normalize_project_number, project_terminal, summarize_journal, work_days_left,
)
from app.modules.fulfillment.application import kit_requests_of
from app.modules.fulfillment.domain import item_index_key, project_of
from app.modules.procurement.domain import project_key
from app.modules.production.qc_pieces import box_reject_counts
from app.modules.techcards.kitsets import Kitset, nothing_to_pick
from app.workflows.production_plan import project_deadline
from app.workflows.project_deadlines import burning

logger = logging.getLogger(__name__)

ZERO = Decimal("0")

# Где делается шаг «Дальше» (UX: действие строки живёт в строке): экран открывает это место, если читателю раздел открыт.
# ship, send и close делаются в самой карточке проекта: заявка на отгрузку, отправка на комплектацию и закрытие.
STEP_PLACES = ("tc", "kit", "shop", "qc", "stock", "ship", "send", "close")

# Слова главной кнопки карточки и её «Дальше» — одни (обход 26.12.2026): на карточке один следующий шаг.
REQUEST_SHIPMENT = "Заявка на отгрузку"
SEND_TO_KITTING = "Отправить на комплектацию"
CLOSE_PROJECT = "Закрыть проект"
REMAINDER = "Остаток {}: доделать или закрыть"


def next_action(stage: str, *, terminal: bool, tc_ready: bool, kit_picked: bool, ordered: Decimal, made: Decimal,
                shipped: Decimal, by_hand: bool = False, to_send: bool = False, to_ship: bool = False) -> tuple[str, str]:
    """(«Дальше», где он делается) строки проекта — по лестнице этапов (`KIT_STAGES`, этап проекта = низший этап его
    КБ), а не по одной сумме: сделанное, но ещё не принятое на склад ГП, — шаг ОТК или приёмки, а не «Изготовить».
    Место: tc — техкарта проекта, kit — комплектация, shop — цех (ресурсное планирование), qc — ОТК, stock — склад ГП и
    отгрузка, ship — заявка на отгрузку, send — отправка на комплектацию, close — закрытие проекта; пустое — шага нет.

    Отгружен весь тираж — остаётся закрыть проект, какой бы этап ни стоял (обход 26.12.2026). Сделанное всё уехало,
    а тираж не добран: этап «Готово» и дальше, поставленный руками (``by_hand``), говорит, что цех закончил, — остаток
    решает человек; сам этап при этом не меняется. ``to_send`` — есть КБ, которую ещё не отправили на комплектацию
    (`unsent_kbs`), ``to_ship`` — на складе ГП лежит неупакованное: то же и в том же порядке предлагает главная кнопка карточки."""
    if terminal or stage in ("Отменён", "Отгружено"):
        return "", ""
    if to_ship:
        return REQUEST_SHIPMENT, "ship"
    if ordered > 0 and shipped >= ordered:
        return CLOSE_PROJECT, "close"
    left = max(made - shipped, ZERO)
    finished_by_hand = by_hand and stage in ("Готово", "ОТК", "ОТК пройден")
    if 0 < made < ordered and not left and (finished_by_hand or stage in ("Принято складом", "Упаковано")):
        return REMAINDER.format(_number(ordered - made)), "close"
    if to_send and not kit_picked and not 0 < ordered <= made:
        return SEND_TO_KITTING, "send"
    to_ship = (f"Отгрузить {_number(left)} шт" if left > 0 else "Отгрузить", "stock")
    if stage == "Новый":
        if not tc_ready:
            return "Выпустить ТК", "tc"
        return ("Набрать комплект", "kit") if not kit_picked else ("Запустить в цех", "shop")
    if stage == "В работе":
        if not tc_ready:
            return "Выпустить ТК", "tc"
        rest = max(ordered - made, ZERO)
        return (f"Изготовить {_number(rest)} шт" if rest > 0 else "Изготовить"), "shop"
    return {
        "Готово": ("Сдать в ОТК", "shop"),
        "ОТК": ("Проверить в ОТК", "qc"),
        "ОТК пройден": ("Принять на склад ГП", "stock"),
        "Принято складом": to_ship,
        "Упаковано": to_ship,
    }.get(stage, ("", ""))


def next_step(stage: str, *, terminal: bool, tc_ready: bool, kit_picked: bool, ordered: Decimal, made: Decimal,
              shipped: Decimal, by_hand: bool = False, to_send: bool = False) -> str:
    """Текст «Дальше» (`next_action` без места)."""
    return next_action(stage, terminal=terminal, tc_ready=tc_ready, kit_picked=kit_picked,
                       ordered=ordered, made=made, shipped=shipped, by_hand=by_hand, to_send=to_send)[0]


def held_by_hand(stage: ProjectStage) -> bool:
    """Этап проекта — низший этап его КБ. Все КБ, которые его держат, поставлены на него руками: фактов под ним нет."""
    holding = [kit for kit in stage.kits if kit.status == stage.status]
    return all(kit.manual for kit in holding) if holding else stage.manual


def requests_by_project(requests: Iterable) -> dict[str, list]:
    """Заявки по ключу проекта: список проектов не перебирает все заявки ERP на каждую строку."""
    result: dict[str, list] = {}
    for request in requests:
        result.setdefault(project_key(project_of(request.purpose)), []).append(request)
    return result


def unsent_kbs(kitset: Kitset, stage: ProjectStage, requests: Mapping[str, list] | None) -> tuple[str, ...]:
    """КБ, которые ждут «Отправить на комплектацию», — правило главной кнопки карточки: живой заявки нет, набирать есть что,
    по лестнице этапов КБ не набрана. ``requests`` — `requests_by_project`; None — комплектации в ERP нет, отправлять некуда."""
    if requests is None:
        return ()
    waiting = kit_requests_of(requests.get(project_key(kitset.project), ()), kitset.project)
    picked = {_kb_key(kit.item_index) for kit in stage.kits if kit.kit}
    return tuple(
        assembly.index for assembly in kitset.live_assemblies
        if _kb_key(assembly.index) not in picked and _kb_key(assembly.index) not in waiting
        and assembly.components and not nothing_to_pick(assembly)
    )


@dataclass(frozen=True)
class ProjectFacts:
    """Строка списка проектов сверх этапа: срок, остаток рабочих дней, тираж / изготовлено / отгружено, приход."""

    deadline: date | None
    work_days_left: int | None
    ordered: Decimal
    made: Decimal
    shipped: Decimal
    blocker_text: str
    kit_eta: date | None
    terminal: bool
    # Уехало сверх тиража (по КБ набора): «Отгружено 70 из 70» само не скажет, что отправили 300.
    over_shipped: Decimal = ZERO
    # Лежит на складе ГП и не отобрано в отправку («Ждёт упаковки» строк КБ, всего).
    waiting_pack: Decimal = ZERO

    @property
    def all_shipped(self) -> bool:
        return self.ordered > 0 and self.shipped >= self.ordered

    @property
    def burning(self) -> bool:
        return not self.terminal and burning(self.work_days_left)

    def payload(self) -> dict[str, Any]:
        return {
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "work_days_left": self.work_days_left, "burning": self.burning,
            "ordered": _number(self.ordered), "made": _number(self.made), "shipped": _number(self.shipped),
            "blocker_text": self.blocker_text,
            "kit_eta": self.kit_eta.isoformat() if self.kit_eta else None,
            "terminal": self.terminal, "over_shipped": _number(self.over_shipped),
        }

    def next_action(self, stage: ProjectStage, *, tc_ready: bool, kit_picked: bool, to_send: bool = False,
                    ships: bool = False) -> tuple[str, str]:
        """``ships`` — человек оформляет отгрузку: у него главная кнопка при непустом складе ГП — «Заявка на отгрузку»."""
        return next_action(stage.status, terminal=self.terminal, tc_ready=tc_ready, kit_picked=kit_picked,
                           ordered=self.ordered, made=self.made, shipped=self.shipped,
                           by_hand=held_by_hand(stage), to_send=to_send, to_ship=ships and self.waiting_pack > 0)


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _eta(summary: SupplySummary | None) -> date | None:
    """Приход комплектующих: ожидаемая дата сводки снабжения, пока не всё на складе (как колонка плана)."""
    if summary is None or not summary.eta or summary.total <= summary.stock:
        return None
    try:
        return datetime.strptime(summary.eta, "%d.%m.%Y").date()
    except ValueError:
        return None


def _kb_key(value: object) -> str:
    return item_index_key(str(value or ""))


def made_and_shipped(kitset: Kitset, goods: Iterable) -> tuple[Decimal, Decimal, Decimal]:
    """Тираж, изготовлено и отгружено по одним и тем же КБ — КБ набора: по каждой не больше её тиража. ГП других КБ
    проекта (передачи из запаса, КБ вне набора) «Сделано» выше «Тиража» не поднимают."""
    by_kb: dict[str, list] = {}
    for good in goods:
        by_kb.setdefault(_kb_key(good.item_index), []).append(good)
    ordered = made = shipped = ZERO
    for assembly in kitset.live_assemblies:
        if assembly.run <= 0:
            continue
        kb_goods = by_kb.get(_kb_key(assembly.index), [])
        ordered += assembly.run
        made += min(sum((good.accepted for good in kb_goods), ZERO), assembly.run)
        shipped += min(sum((good.sent for good in kb_goods), ZERO), assembly.run)
    return ordered, made, shipped


def all_shipped(kitset: Kitset, goods: Iterable) -> bool:
    """Весь тираж проекта уехал заказчику: срок ему больше не горит (список «Проекты», главная)."""
    ordered, _made, shipped = made_and_shipped(kitset, goods)
    return ordered > 0 and shipped >= ordered


def shipped_above_run(kitset: Kitset, goods: Iterable) -> Decimal:
    """Сколько штук КБ набора уехало сверх их тиража."""
    sent: dict[str, Decimal] = {}
    for good in goods:
        key = _kb_key(good.item_index)
        sent[key] = sent.get(key, ZERO) + good.sent
    return sum((max(sent.get(_kb_key(assembly.index), ZERO) - assembly.run, ZERO)
                for assembly in kitset.live_assemblies if assembly.run > 0), ZERO)


def waiting_to_pack(kitset: Kitset, goods: Iterable) -> Decimal:
    """Принято на склад ГП и не отобрано в отправку, по КБ набора — сумма колонки «Ждёт упаковки»."""
    waiting = {_kb_key(assembly.index): ZERO for assembly in kitset.live_assemblies}
    for good in goods:
        key = _kb_key(good.item_index)
        if key in waiting:
            waiting[key] += good.accepted - getattr(good, "shipped", good.sent)
    return sum((max(value, ZERO) for value in waiting.values()), ZERO)


def project_facts(
    kitsets: Iterable[Kitset], *, events, snapshots, cards, goods, today: date,
    holidays=frozenset(), weekdays=(0, 1, 2, 3, 4), supply: Mapping[str, SupplySummary] | None = None,
) -> dict[str, ProjectFacts]:
    """{№ проекта карточки: факты строки}. Срок — тот же порядок, что у плана: журнал → реестр → срок техкарт;
    отменён — запись журнала «Статус проекта» сильнее реестра (как у плана)."""
    journal = summarize_journal(events)
    by_snapshot = {normalize_project_number(item.project): item for item in snapshots}
    cards_by_project: dict[str, list] = {}
    for card in cards:
        cards_by_project.setdefault(normalize_project_number(card.project), []).append(card)
    goods_by_project: dict[str, list] = {}
    for good in goods:
        goods_by_project.setdefault(normalize_project_number(good.project), []).append(good)
    supply = supply or {}
    result = {}
    for kitset in kitsets:
        canon = normalize_project_number(kitset.project)
        entry = journal.get(canon)
        snapshot = by_snapshot.get(canon)
        deadline = project_deadline(entry, snapshot, cards_by_project.get(canon, []))
        terminal = bool(project_terminal(snapshot, entry)) or bool(
            (entry is None or entry.status is None) and snapshot is not None and snapshot.terminal
        )
        own_goods = goods_by_project.get(canon, [])
        ordered, made, shipped = made_and_shipped(kitset, own_goods)
        # Весь тираж уехал — срок выполнен: «осталось» считать нечему, как у закрытого.
        done = terminal or 0 < ordered <= shipped
        result[kitset.project] = ProjectFacts(
            deadline=deadline,
            work_days_left=None if done else work_days_left(deadline, today, holidays, weekdays),
            ordered=ordered, made=made, shipped=shipped,
            blocker_text=entry.blocker.text if entry is not None and entry.blocker is not None else "",
            kit_eta=_eta(supply.get(canon)),
            terminal=terminal,
            over_shipped=shipped_above_run(kitset, own_goods),
            waiting_pack=waiting_to_pack(kitset, own_goods),
        )
    return result


def read_supply(requests_uow, procurement_uow, project: str) -> dict[str, SupplySummary]:
    """Сводка снабжения ОДНОГО проекта (строка фактов карточки) — та же, что колонка «Комплектующие» плана: заявки и
    строки закупки только этого проекта по индексу ключа (ревью #1330: без чтения всех заявок ERP); сбой — пусто."""
    from app.workflows.production_plan import _supply  # одна сводка на план и карточку

    try:
        requests = () if requests_uow is None else _read(requests_uow, lambda uow: tuple(uow.requests.for_project(project)))
        lines = () if procurement_uow is None else _read(procurement_uow, lambda uow: tuple(uow.procurement.for_project(
            project, tuple(request.id for request in requests),
        )))
        return _supply(requests, lines)
    except Exception:  # noqa: BLE001
        logger.warning("project card: supply unreadable", exc_info=True)
        return {}


def _read(factory, reader):
    with factory() as uow:
        return reader(uow)

# ── «Где сейчас» карточки проекта (макет manager 02) ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class NowRights:
    """Какие числа читателю можно показать: только то, что он может открыть сам (цех, ОТК, отгрузка, комплектация)."""

    work: bool = False
    quality: bool = False
    shipping: bool = False
    kitting: bool = False


@dataclass(frozen=True)
class KbNow:
    index: str
    name: str
    run: Decimal
    kit: str = ""
    kit_request: str = ""
    # Подсказка к слову комплектации: закрытый остаток — даже когда ручная отметка говорит «набрана».
    kit_note: str = ""
    in_work: Decimal | None = None
    task_id: str = ""
    tasks: int = 0
    defects: int | None = None
    accepted: Decimal | None = None
    waiting_pack: Decimal | None = None
    packed: Decimal | None = None
    sent: Decimal | None = None

    def payload(self) -> dict[str, Any]:
        def number(value: Decimal | None) -> str | None:
            return None if value is None else _number(value)
        return {
            "index": self.index, "name": self.name, "run": _number(self.run),
            "kit": self.kit, "kit_request": self.kit_request, "kit_note": self.kit_note,
            "in_work": number(self.in_work), "task_id": self.task_id or None, "tasks": self.tasks,
            "defects": self.defects,
            "accepted": number(self.accepted), "waiting_pack": number(self.waiting_pack),
            "packed": number(self.packed), "sent": number(self.sent),
        }


# Слова колонки «Комплектация» строки КБ — слово лестницы этапов (чип шапки «КБ набрана»): одно состояние — одно слово
# (UX 09.12, §5). Набрана ли КБ, решает лестница (`KitStageNow.kit`: заявка набрана, ручная отметка или этап «В работе»
# и дальше); до набора — где заявка. Комплект с закрытым остатком («Закрыть остаток») выдан не весь: лестница его КБ
# набранной не считает, и строка говорит это прямо, а не «выдана».
KIT_PICKED = "набрана"
KIT_NOT_SENT = "не отправлена"
KIT_REMAINDER_CLOSED = "остаток закрыт"  # слово доски «Комплектация и выдача»
KIT_WORDS = {"Новая": "отправлена", "Недоукомплектован": "набирается"}


KIT_PICKED_MANUAL = "набрана · отмечено вручную"
KIT_REMAINDER_NOTE = "Комплект выдан не полностью — остаток закрыт"


def kit_word(request: Any, *, picked: bool, manual: bool = False) -> str:
    """Слово колонки «Комплектация» для КБ: заявка на комплектацию (или None) и набрана ли КБ по лестнице этапов.
    ``manual`` — ручная отметка проекта «КБ набрана»: она побеждает и в чипе шапки, и в строке (ревью #1343) — строка
    говорит «набрана · отмечено вручную», а закрытый остаток остаётся в подсказке (`kit_note`)."""
    if manual:
        return KIT_PICKED_MANUAL
    if request is not None and getattr(request, "remainder_closed", None) is not None:
        return KIT_REMAINDER_CLOSED
    if picked:
        return KIT_PICKED
    if request is None:
        return KIT_NOT_SENT
    status = str(getattr(getattr(request, "status", None), "value", "") or "")
    return KIT_WORDS.get(status, "набирается")


def kb_rows(
    kitset: Kitset, *, rights: NowRights, tasks: Iterable = (), delivered: Mapping[str, Any] | None = None,
    defects: Mapping[str, int] | None = None, goods: Iterable = (), kit_requests: Mapping[str, Any] | None = None,
    kit_picked: Mapping[str, bool] | None = None, kit_manual: bool = False,
    progress: Mapping[str, KbProgress] | None = None,
) -> list[KbNow]:
    """Строка на каждую КБ набора. «В работе» — запущено в цех или отмечено «Начато» (``progress`` — количества, внесённые
    вручную; из двух чисел большее, не больше тиража) и ещё не принято на склад ГП (в цеху, в ОТК, ждёт приёмки); «Сдано на ГП» — принято на склад; из него «Ждёт упаковки» / «Упаковано» / «Отгружено» (уехало).
    Без права на раздел число не считается (None): карточка не раскрывает того, что человек не откроет сам.
    ``kit_picked`` — набрана ли КБ по лестнице этапов (ключ `_kb_key`): то же слово, что у чипа «КБ набрана» шапки."""
    kit_picked = kit_picked or {}
    delivered = delivered or {}
    defects = defects or {}
    kit_requests = kit_requests or {}
    progress = progress or {}
    live_by_kb: dict[str, list] = {}
    for task in tasks:
        if getattr(task.status, "value", task.status) == "Отменено":
            continue
        live_by_kb.setdefault(_kb_key(task.item), []).append(task)
    goods_by_kb: dict[str, list] = {}
    for good in goods:
        goods_by_kb.setdefault(_kb_key(good.item_index), []).append(good)
    rows = []
    for assembly in kitset.live_assemblies:
        key = _kb_key(assembly.index)
        kb_goods = goods_by_kb.get(key, [])
        accepted = sum((good.accepted for good in kb_goods), ZERO)
        picked = sum((good.shipped for good in kb_goods), ZERO)
        sent = sum((good.sent for good in kb_goods), ZERO)
        live = live_by_kb.get(key, [])
        launched = next((item.run for item in delivered.values() if _kb_key(item.item_index) == key), ZERO)
        running = [task for task in live if getattr(task.status, "value", task.status) == "Запущено"]
        request = kit_requests.get(key)
        started = min(Decimal((progress[key].started if key in progress else 0) or 0), assembly.run)
        rows.append(KbNow(
            index=assembly.index, name=assembly.name, run=assembly.run,
            kit=kit_word(request, picked=bool(kit_picked.get(key)), manual=kit_manual) if rights.kitting else "",
            kit_note=KIT_REMAINDER_NOTE if rights.kitting and getattr(request, "remainder_closed", None) is not None else "",
            kit_request=str(getattr(request, "number", "") or "") if rights.kitting and request is not None else "",
            in_work=max(max(launched, started) - accepted, ZERO) if rights.work else None,
            task_id=str((running or live)[0].id) if rights.work and (running or live) else "",
            tasks=len(live) if rights.work else 0,
            defects=defects.get(key, 0) if rights.quality else None,
            accepted=accepted if rights.shipping else None,
            waiting_pack=max(accepted - picked, ZERO) if rights.shipping else None,
            packed=max(picked - sent, ZERO) if rights.shipping else None,
            sent=sent if rights.shipping else None,
        ))
    return rows


def read_defects(production_uow: Callable[[], Any] | None, tasks: Iterable) -> dict[str, int]:
    """Брак ОТК по КБ: брак коробок по журналу (0269, `qc_pieces.box_reject_counts` — тот же читатель, что у доски ОТК):
    ждёт решения и выбыл; штуки на доработке — не брак. Плюс изделия, чья последняя проверка — «Брак» (ждёт решения
    или списано и ещё не в коробке). Два запроса на весь проект, а не запрос на каждое задание."""
    live = [task for task in tasks if getattr(task.status, "value", task.status) != "Отменено"]
    if production_uow is None or not live:
        return {}
    result: dict[str, int] = {}
    with production_uow() as uow:
        kb_of_task = {task.id: _kb_key(task.item) for task in live}
        for task_id, counts in box_reject_counts(uow, list(kb_of_task)).items():
            if counts.defects:
                result[kb_of_task[task_id]] = result.get(kb_of_task[task_id], 0) + counts.defects
        for task_id, rejected in uow.qc_reviews.rejected_by_task(list(kb_of_task)).items():
            if rejected:
                result[kb_of_task[task_id]] = result.get(kb_of_task[task_id], 0) + rejected
    return result
