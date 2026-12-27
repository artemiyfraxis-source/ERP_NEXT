"""«Проекты» глазами менеджера (UX-проход 09.12.2026, макеты manager 01/02): срок, сколько осталось рабочих дней, сколько
изготовлено и отгружено, когда придут комплектующие — то, что раньше было разложено по плану, приёмке и складу ГП.

Только чтение. Факты те же, что у производственного плана и доски приёмки (`kitset_facts`, `project_deadline`,
`work_days_left`, сводка снабжения), так что числа совпадают с теми разделами."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.modules.production.plan import (
    PROJECT_TERMINALS, KbProgress, ProjectStage, SupplySummary, normalize_project_number, project_terminal, summarize_journal, work_days_left,
)
from app.modules.fulfillment.application import kit_requests_of
from app.modules.fulfillment.domain import item_index_key, project_of
from app.modules.procurement.domain import project_key
from app.modules.production.qc_pieces import BoxJournal, BoxRejectCounts, box_reject_counts
from app.modules.production.traceability import TAKEABLE_BOX
from app.modules.techcards.kitsets import Kitset, nothing_to_pick
from app.workflows.production_plan import final_pieces, project_deadline
from app.workflows.project_deadlines import burning

logger = logging.getLogger(__name__)

ZERO = Decimal("0")

# Где делается шаг «Дальше» (UX: действие строки живёт в строке): экран открывает это место, если читателю раздел открыт.
# ship, send, run и close делаются в самой карточке проекта: заявка на отгрузку, отправка на комплектацию, тираж КБ и закрытие.
STEP_PLACES = ("tc", "kit", "shop", "qc", "stock", "ship", "send", "run", "close")

# Слова главной кнопки карточки и её «Дальше» — одни (обход 26.12.2026).
REQUEST_SHIPMENT = "Заявка на отгрузку"
SEND_TO_KITTING = "Отправить на комплектацию"
ISSUE_TECHCARD = "Выпустить ТК"
CLOSE_PROJECT = "Закрыть проект"
REMAINDER = "Остаток {}: доделать или закрыть"
SET_RUN = "Задать тираж "
CLOSED_STAGES = ("Отгружено", *PROJECT_TERMINALS)

Action = tuple[str, str]


def _ladder(stage: str, *, tc_ready: bool, kit_picked: bool, ordered: Decimal, made: Decimal, shipped: Decimal) -> Action:
    """Шаг по этапу проекта (низшему этапу его КБ), а не по одной сумме: сделанное, но ещё не принятое на склад ГП, — шаг ОТК
    или приёмки, а не «Изготовить»."""
    left = max(made - shipped, ZERO)
    to_ship = (f"Отгрузить {_number(left)} шт" if left > 0 else "Отгрузить", "stock")
    if stage in ("Новый", "В работе") and not tc_ready:
        return ISSUE_TECHCARD, "tc"
    if stage == "Новый":
        return ("Набрать комплект", "kit") if not kit_picked else ("Запустить в цех", "shop")
    if stage == "В работе":
        rest = max(ordered - made, ZERO)
        return (f"Изготовить {_number(rest)} шт" if rest > 0 else "Изготовить"), "shop"
    return {
        "Готово": ("Сдать в ОТК", "shop"),
        "ОТК": ("Проверить в ОТК", "qc"),
        "ОТК пройден": ("Принять на склад ГП", "stock"),
        "Принято складом": to_ship,
        "Упаковано": to_ship,
    }.get(stage, ("", ""))


def next_actions(stage: str, *, terminal: bool, tc_ready: bool, kit_picked: bool, ordered: Decimal, made: Decimal,
                 shipped: Decimal, no_run: Sequence[str] = (), remainder: bool = False, make_rest: bool = False,
                 to_send: bool = False, to_ship: bool = False) -> tuple[Action, ...]:
    """«Дальше» проекта — (слова, где он делается): то, что держит его завершение. Место: tc — техкарта проекта, kit —
    комплектация, shop — цех (ресурсное планирование), qc — ОТК, stock — склад ГП и отгрузка, ship — заявка на отгрузку, send —
    отправка на комплектацию, run — тираж КБ в карточке, close — закрытие проекта. Шагов нет — пусто; два шага — когда их делают разные люди сразу.

    По порядку (решения координатора 27.12.2026):
    1. весь тираж уехал — закрыть, какой бы этап ни стоял и что бы сверх тиража ни лежало на складе;
    2. весь тираж на складе ГП — отгрузить; ``to_ship`` (карточка того, кто оформляет отгрузку, и есть неупакованное) — теми же
       словами, что её кнопка: «Заявка на отгрузку». Пока делать ещё есть что, отгрузка части шаг проекта не заменяет;
       «весь тираж» — только когда он задан у каждой КБ (``no_run`` — КБ без тиража): иначе сначала «Задать тираж КБ2», и
       выпуск ТК этому не мешает;
    3. ``remainder`` / ``make_rest`` (`rest_of_run`) — этап зовёт в ОТК, а сдавать нечего: сделанное уехало — остаток решает человек;
       недостающее списано ОТК — его изготовить;
    4. ``to_send`` (`unsent_kbs`) — отправка на комплектацию идёт параллельно шагу этапа, поэтому названы оба, она первой;
       «Набрать комплект» при этом нечего: набирать ещё не отправили."""
    if terminal or stage in CLOSED_STAGES:
        return ()
    step = _ladder(stage, tc_ready=tc_ready, kit_picked=kit_picked, ordered=ordered, made=made, shipped=shipped)
    if no_run and 0 < ordered <= made:
        return ((SET_RUN + _some(no_run), "run"), *((step,) if step[1] == "tc" else ()))
    if not no_run and 0 < ordered <= shipped:
        return ((CLOSE_PROJECT, "close"),)
    if not no_run and to_ship and made >= ordered:
        return ((REQUEST_SHIPMENT, "ship"),)
    if 0 < ordered <= made:
        return ((f"Отгрузить {_number(made - shipped)} шт", "stock"),)
    if remainder:
        return ((REMAINDER.format(_number(ordered - made)), "close"),)
    if make_rest:
        return ((f"Изготовить {_number(ordered - made)} шт", "shop"),)
    if to_send and not kit_picked:
        return ((SEND_TO_KITTING, "send"), *((step,) if step[0] and step[1] != "kit" else ()))
    return (step,) if step[0] else ()


def _some(names: Sequence[str]) -> str:
    """До трёх КБ — поимённо, дальше числом: строка списка не растягивается."""
    return ", ".join(names[:3]) + (f" и ещё {len(names) - 3}" if len(names) > 3 else "")


def next_action(stage: str, **facts: Any) -> Action:
    """Шаги `next_actions` одной строкой и место первого."""
    steps = next_actions(stage, **facts)
    return " · ".join(text for text, _place in steps), steps[0][1] if steps else ""


def next_step(stage: str, **facts: Any) -> str:
    """Текст «Дальше» (`next_action` без места)."""
    return next_action(stage, **facts)[0]


def work_over(stage: str, *, terminal: bool, all_shipped: bool) -> bool:
    """Работы по проекту больше нет: отменён, этап «Отгружено» или весь тираж уехал (`ProjectFacts.all_shipped`). Одно правило для списка «Проекты» («Горят»,
    «Без срока», «Без техкарты», «ТК не проверены», «Ждут комплект») и главной («Сроки горят», «Задать дедлайн», «Выпустить ЭТК»,
    «Собрать ЭТК проекта»)."""
    return terminal or stage in CLOSED_STAGES or all_shipped


@dataclass(frozen=True)
class KbGoods:
    """КБ набора и её готовая продукция: тираж, принято на склад ГП (из них от цеха — без переданного из запаса), уехало."""

    key: str
    run: Decimal
    accepted: Decimal
    from_shop: Decimal
    sent: Decimal


@dataclass(frozen=True)
class KbPieces:
    """Штуки одной КБ в цехе и у ОТК: сдано цехом; из них списано; забраковано и ещё не решено или на доработке; запущено и не
    сдано (в том числе замена списанного)."""

    handed: Decimal = ZERO
    written_off: Decimal = ZERO
    undecided: Decimal = ZERO
    in_work: Decimal = ZERO


def waits_for_qc(facts: ProjectFacts, stage: ProjectStage) -> bool:
    """Этап говорит «дело за ОТК или приёмкой», а тираж не добран: только таким проектам нужны штуки цеха (`rest_of_run`)."""
    return stage.status in ("Готово", "ОТК", "ОТК пройден") and any(kb.accepted < kb.run for kb in facts.kbs)


def rest_of_run(facts: ProjectFacts, stage: ProjectStage, read: Callable[[], Mapping[str, KbPieces]]) -> dict[str, bool]:
    """Чем закончить тираж, когда этап («Готово», «ОТК», «ОТК пройден») говорит «дело за ОТК», а сдавать, проверять и принимать уже
    нечего, — доводы `next_actions`:

    * ``remainder`` — «Остаток N: доделать или закрыть»: этап «Готово», всё принятое на склад ГП уехало, каждая отстающая КБ уже
      отгружалась, ни цех, ни ОТК больше ничего не сдали, замену списанному не запускали;
    * ``make_rest`` — «Изготовить N шт»: у отстающей КБ списан брак, а остальное решить человеку рано (замена в работе, склад не
      пуст, КБ ещё не отгружали) или этап — не «Готово».

    Списанному от ОТК ничего не нужно. Ждущая решения, на доработке, проверенная и не принятая на склад штука — шаг ОТК или
    приёмки: он и остаётся. ``read`` (`shop_pieces`) читается, только когда проект ждёт ОТК (`waits_for_qc`)."""
    if not waits_for_qc(facts, stage):
        return {}
    behind = [kb for kb in facts.kbs if kb.accepted < kb.run]
    pieces = read()
    status = {_kb_key(kit.item_index): kit.status for kit in stage.kits}
    written_off = False
    shipped_all = all(kb.sent >= kb.accepted for kb in facts.kbs) and all(kb.accepted for kb in behind)
    for kb in behind:
        own = pieces.get(kb.key, KbPieces())
        if own.undecided or own.handed - own.written_off > kb.from_shop:
            return {}
        if own.written_off:
            written_off = True
        elif status.get(kb.key) in ("ОТК", "ОТК пройден") or not kb.accepted:
            return {}
    replacing = written_off and any(pieces.get(kb.key, KbPieces()).in_work for kb in behind)
    if stage.status == "Готово" and shipped_all and not replacing:
        return {"remainder": True}
    return {"make_rest": written_off}


def read_rejects(uow, tasks: Iterable) -> dict[Any, BoxRejectCounts]:
    """Брак коробок ОТК по заданиям — тот же читатель, что у доски ОТК и у колонки «Брак» (`read_defects`)."""
    return box_reject_counts(uow, [task.id for task in tasks])


def shop_by_project(tasks: Iterable, delivered: Mapping[str, Any], rejects: Mapping[Any, BoxRejectCounts], *, boxes: Iterable,
                    inspected: Iterable, journal: BoxJournal) -> Callable[[str, ProjectStage], dict[str, KbPieces]]:
    """`shop_pieces` любого проекта из одного чтения на всех: задания, сданное и коробки раскладываются по проектам один раз."""
    tasks_of: dict[str, list] = {}
    boxes_of: dict[str, list] = {}
    delivered_of: dict[str, dict[str, Any]] = {}
    project_of_task = {}
    for task in tasks:
        canon = project_of_task[task.id] = normalize_project_number(task.project)
        tasks_of.setdefault(canon, []).append(task)
    for box in boxes:
        if box.task_id in project_of_task:
            boxes_of.setdefault(project_of_task[box.task_id], []).append(box)
    for key, item in delivered.items():
        delivered_of.setdefault(item.project, {})[key] = item

    def pieces(project: str, stage: ProjectStage) -> dict[str, KbPieces]:
        canon = normalize_project_number(project)
        return shop_pieces(stage, tasks=tasks_of.get(canon, ()), delivered=delivered_of.get(canon, {}), rejects=rejects,
                           boxes=boxes_of.get(canon, ()), inspected=inspected, journal=journal)
    return pieces


def shop_pieces(
    stage: ProjectStage, *, tasks: Iterable, delivered: Mapping[str, Any], rejects: Mapping[Any, BoxRejectCounts],
    boxes: Iterable = (), inspected: Iterable = (), journal: BoxJournal = BoxJournal(),
) -> dict[str, KbPieces]:
    """{КБ (`_kb_key`): штуки цеха и ОТК} одного проекта. «Сдано» — наибольшее из трёх счётов: сдано заданиями и площадками
    (`finished_goods.read_delivered`), коробки последней операции в очереди ОТК и проверенные, количества, внесённые вручную
    («Готово», «На ОТК», «ОТК прошло»). Списанное и нерешённое — журнал брака коробки (`qc_pieces.box_reject_counts`, как доска
    ОТК): брак, решённый по изделиям, попадает в него с приёмкой их коробки."""
    live = {task.id: task for task in tasks if getattr(task.status, "value", task.status) != "Отменено"}
    handed: dict[str, Decimal] = {}

    def put(key: str, pieces: Decimal) -> None:
        handed[key] = max(handed.get(key, ZERO), pieces)

    by_task: dict[str, Decimal] = {}  # № задания → сдано им
    for item in delivered.values():
        put(_kb_key(item.item_index), item.delivered)
        by_task.update((share.number, share.delivered) for share in item.tasks)
    checked, boxed = frozenset(inspected), {}
    for task_id, pieces in final_pieces(live, boxes, lambda box: box.status in TAKEABLE_BOX or box.id in checked,
                                        box_journal=journal, settled=True).items():
        task = live[task_id]
        key, pieces = _kb_key(task.item), Decimal(task.quantity) if pieces is None else pieces
        boxed[key] = boxed.get(key, ZERO) + pieces
        by_task[task.number] = max(by_task.get(task.number, ZERO), pieces)
    for key, pieces in boxed.items():
        put(key, pieces)
    for kit in stage.kits:
        if kit.progress is not None:
            put(_kb_key(kit.item_index), Decimal(max(kit.progress.done or 0, kit.progress.qc or 0, kit.progress.passed or 0)))
    in_work: dict[str, Decimal] = {}
    written_off: dict[str, int] = {}
    undecided: dict[str, int] = {}
    for task in live.values():
        key, reject = _kb_key(task.item), rejects.get(task.id, BoxRejectCounts())
        # Закрытое задание больше ничего не сделает: в работе — только запущенное и не сданное.
        left = ZERO if getattr(task.status, "value", task.status) == "Выполнено" else task.quantity - by_task.get(task.number, ZERO)
        in_work[key] = in_work.get(key, ZERO) + max(left, ZERO)
        written_off[key] = written_off.get(key, 0) + reject.written_off
        undecided[key] = undecided.get(key, 0) + reject.pending + reject.rework + reject.rechecking
    return {key: KbPieces(
        handed=handed.get(key, ZERO), written_off=Decimal(written_off.get(key, 0)), undecided=Decimal(undecided.get(key, 0)),
        in_work=in_work.get(key, ZERO),
    ) for key in {*handed, *in_work}}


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
    # КБ набора с тиражом: по ним решается «Остаток» (`rest_of_run`).
    kbs: tuple[KbGoods, ...] = ()
    # Живые КБ, которым тираж не задан: в суммах их нет, поэтому «весь тираж» без них сказать нельзя.
    no_run: tuple[str, ...] = ()

    @property
    def all_made(self) -> bool:
        """Весь тираж каждой КБ принят на склад ГП: делать больше нечего."""
        return not self.no_run and 0 < self.ordered <= self.made

    @property
    def all_shipped(self) -> bool:
        return not self.no_run and 0 < self.ordered <= self.shipped

    def work_over(self, stage: str) -> bool:
        return work_over(stage, terminal=self.terminal, all_shipped=self.all_shipped)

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

    def next_actions(self, stage: ProjectStage, *, tc_ready: bool, kit_picked: bool, to_send: bool = False,
                     remainder: bool = False, make_rest: bool = False, ships: bool = False) -> tuple[Action, ...]:
        """``ships`` — карточка человека, который оформляет отгрузку: у него кнопка «Заявка на отгрузку»."""
        return next_actions(stage.status, terminal=self.terminal, tc_ready=tc_ready, kit_picked=kit_picked,
                            ordered=self.ordered, made=self.made, shipped=self.shipped, no_run=self.no_run, remainder=remainder, make_rest=make_rest,
                            to_send=to_send, to_ship=ships and self.waiting_pack > 0)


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


def shipped_above_run(kitset: Kitset, goods: Iterable) -> Decimal:
    """Сколько штук КБ набора уехало сверх их тиража."""
    sent: dict[str, Decimal] = {}
    for good in goods:
        key = _kb_key(good.item_index)
        sent[key] = sent.get(key, ZERO) + good.sent
    return sum((max(sent.get(_kb_key(assembly.index), ZERO) - assembly.run, ZERO)
                for assembly in kitset.live_assemblies if assembly.run > 0), ZERO)


def _kb_goods(kitset: Kitset, goods: Iterable) -> tuple[KbGoods, ...]:
    by_kb: dict[str, list] = {}
    for good in goods:
        by_kb.setdefault(_kb_key(good.item_index), []).append(good)
    return tuple(
        KbGoods(
            key=key, run=assembly.run, accepted=sum((good.accepted for good in own), ZERO),
            from_shop=sum((good.accepted - getattr(good, "transferred", ZERO) for good in own), ZERO),
            sent=sum((good.sent for good in own), ZERO),
        )
        for assembly in kitset.live_assemblies if assembly.run > 0
        for key in (_kb_key(assembly.index),) for own in (by_kb.get(key, []),)
    )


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
        no_run = tuple(assembly.index for assembly in kitset.live_assemblies if assembly.run <= 0)
        done = terminal or (not no_run and 0 < ordered <= shipped)
        result[kitset.project] = ProjectFacts(
            deadline=deadline,
            work_days_left=None if done else work_days_left(deadline, today, holidays, weekdays),
            ordered=ordered, made=made, shipped=shipped,
            blocker_text=entry.blocker.text if entry is not None and entry.blocker is not None else "",
            kit_eta=_eta(supply.get(canon)),
            terminal=terminal,
            over_shipped=shipped_above_run(kitset, own_goods),
            waiting_pack=waiting_to_pack(kitset, own_goods),
            kbs=_kb_goods(kitset, own_goods), no_run=no_run,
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
