"""Обход состояний брака коробки на 2 штуки (`qc_pieces`, ревью #1573): КАЖДОЕ достижимое командами состояние, а не
выбранные примеры. В каждом состоянии строка журнала, статус и коробка изделия, должное по коробкам
(`box_journal.owed`) и доска ОТК говорят одно; выполняются ровно те команды, что в таблице `TABLE` «решение × состояние
штуки» (таблица в `docs/architecture/production.md` — она же, сверяет `test_the_doc_table…`), остальные отказывают; из
каждого состояния достижимо конечное — КБ ничего не должны.

Состояние — последняя строка журнала каждой штуки: какой это брак по счёту (0 — коробки B, 1 — брак коробки R той же
штуки), решение по нему, слово (`piece_word`), сдана ли на склад ГП, — и лежат ли штуки в одном браке / одной коробке.
Шесть обходов: брак и новый брак коробки R (доработка → снова брак → доработка → принято, коробка R принята частично) — у
КБ партией и у смешанного КБ, где другое изделие уже на проверке ОТК; склад ГП; отмена задания в любой момент; задание
«Выполнено» (доработка его статус не меняет, а этап «Готово» КБ — только без должного по браку); попытка ОТК другого
изделия того же КБ в любой момент и его «Годен».
Узел обхода — копия файла базы: команда выполняется из него, а не повтором пути."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import shutil
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.application import ConcurrentProductionUpdate, cancel_task_in
from app.modules.production.domain import ProductionValidationError
from app.modules.production.execution import HandoffBoxCommand, handoff_box
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionQcDecisionRow, ProductionQcInspectionRow, ProductionSerialRow, ProductionTaskRow,
)
from app.modules.production.qc_items import (
    NO_VSWR, DecideItemCommand, RecordCheckCommand, ReviewCheck, decide_item, record_check,
)
from app.modules.production.qc_pieces import (
    CancelHandInCommand, HandInBoxReworkCommand, ReplaceBoxDecisionCommand, ScrapBoxReworkRestCommand,
    cancel_box_rework_hand_in, hand_in_box_rework, piece_word, pieces_version, replace_box_decision,
    scrap_box_rework_rest,
)
from app.modules.production.quality import DecideQcRejectionCommand, InspectBoxCommand, decide_qc_rejection, inspect_box
from app.modules.production.resource_claims import ResourceConflict
from app.modules.production.traceability import DefectDisposition
from app.modules.shipping.domain import FinishedGood
from tests.factories import Actor
from tests.production.test_api import MASTER_ID, production_api  # noqa: F401
from tests.production.test_qc_board_projects import _kb, _task, file_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _board, _hand
from tests.production.test_qc_rework_return import _ladder
from tests.workflows.test_coax_vswr_api import NOW, _as

REWORK, SCRAP, AS_IS = DefectDisposition.REWORK, DefectDisposition.SCRAP, DefectDisposition.USE_AS_IS
OWED = {"pending", "rework", "rechecking"}
REFUSED = (ProductionValidationError, ConcurrentProductionUpdate, ResourceConflict)
ACTOR = Actor(id=MASTER_ID, name="Мастер", department="Производство")
CHECKLIST = (ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="",
                         required=True),)
ITEM_WAITING, ITEM_OPEN, ITEM_ACCEPTED = "ждёт", "проверяется", "принято"

# Решение по браку → состояние штуки (`piece_word`) → команды; «*» — только пока ВСЕ штуки брака в этом состоянии.
# Пусто — команд нет. Единственный источник: обход сверяет с ним каждую команду, документ — дословно.
OLD_AS_IS = "как есть (до шага T2)"
TABLE = {
    None: {"pending": [f"решение «{item.value}»" for item in (REWORK, SCRAP, AS_IS)]},
    REWORK: {"rework": ["сдать", "списать остаток", f"исправить на «{SCRAP.value}»", f"исправить на «{AS_IS.value}»*"],
             "rechecking": ["приёмка R", "отменить сдачу"]},
    SCRAP: {"scrapped": [f"исправить на «{REWORK.value}»*", f"исправить на «{AS_IS.value}»*"],
            "rechecking": ["приёмка R"]},
    AS_IS: {},
    OLD_AS_IS: {"use_as_is": [f"исправить на «{REWORK.value}»*", f"исправить на «{SCRAP.value}»*"]},
}
COLUMNS = (("ждёт решения", ("pending", "use_as_is")), ("на доработке", ("rework",)), ("сдана в R", ("rechecking",)),
           ("списана", ("scrapped",)), ("принята, допущена, снова брак", ("accepted", "conceded", "rejected_again")))
DOC = Path(__file__).parents[3] / "docs" / "architecture" / "production.md"


def doc_table() -> list[str]:
    """`TABLE` строками markdown — ровно они стоят в `production.md`."""
    names = {None: "нет", OLD_AS_IS: OLD_AS_IS}
    return ["| Решение \\ штука | " + " | ".join(title for title, _words in COLUMNS) + " |", "|---" * (len(COLUMNS) + 1) + "|",
            *(f"| {names.get(decision) or decision.value} | " + " | ".join(
                "; ".join(command for word in words for command in cells.get(word, ())) or "—" for _title, words in COLUMNS)
              + " |" for decision, cells in TABLE.items())]


def allowed_by_table(decision, words: set[str], whole: bool) -> set[str]:
    """Команды брака со штуками в состояниях `words`; `whole` — ни одна штука не ушла в брак коробки R."""
    return {command.rstrip("*") for word in words for command in TABLE[decision].get(word, ())
            if not command.endswith("*") or (whole and words == {word})}


class Stand:
    """Один КБ на файловой базе: брак коробки B на 2 штуки и (в обходе с изделием) третья штука в своей коробке."""

    def __init__(self, client, tmp_path, *, goods: bool, item: bool, done: bool = False):
        self.client, self.folder, self.made, self.done = client, tmp_path / "walk", 0, done
        self.folder.mkdir()
        self.task = _task(client, "760К.1", "КБ1", quantity=3 if item else 2, vswr="none")
        self.engine = app.state.production_uow_factory().session_factory.kw["bind"]
        self.box_b = _hand(self.task, 2).id
        self.inspect(self.box_b, 0, 2)
        with self.uow() as uow:
            self.root = uow.session.scalar(select(ProductionQcInspectionRow.id))
            self.pieces = [piece.serial_id for piece in uow.qc.rejected_pieces_of(self.root)]
            self.item = next((serial.id for serial in uow.serials.list_for_task(UUID(self.task["id"]))
                              if serial.id not in self.pieces), None)
        if item:
            _hand(self.task, 1, minutes=1)
        if done:
            with self.uow() as uow:
                row = uow.session.get(ProductionTaskRow, UUID(self.task["id"]))
                row.status, row.finished_at, row.finished_by, row.finish_basis = "Выполнено", NOW, "Мастер", "stages"
                uow.commit()
        self.good = None
        if goods:
            good = FinishedGood.create(project=self.task["project"], item_index=self.task["item"], customer="", article="",
                                       name="Кабель", ordered=Decimal(2), unit="шт")
            with self.uow() as uow:
                uow.goods.add(good)
                uow.commit()
            self.good = good.id

    def uow(self):
        return app.state.production_uow_factory()

    # --- снимок базы: узел обхода --------------------------------------------------------------------------------

    def save(self):
        self.made += 1
        copy = self.folder / f"{self.made}.db"
        self.engine.dispose()   # закрыть соединения: файл целиком на диске, кэша страниц нет
        shutil.copyfile(self.engine.url.database, copy)
        return copy

    def load(self, copy) -> None:
        self.engine.dispose()
        shutil.copyfile(copy, self.engine.url.database)

    # --- чтение ----------------------------------------------------------------------------------------------------

    def read(self) -> SimpleNamespace:
        with self.uow() as uow:
            inspections = {row.id: row.box_id for row in uow.session.scalars(select(ProductionQcInspectionRow))}
            of_box = {box_id: inspection_id for inspection_id, box_id in inspections.items()}
            rows = defaultdict(dict)
            for piece in uow.qc.rejected_pieces([UUID(self.task["id"])]):
                rows[piece.inspection_id][piece.serial_id] = piece
            serials = {row.id: (row.status, row.current_box_id, row.factory_number or row.serial_number)
                       for row in uow.session.scalars(select(ProductionSerialRow))}
            versions = {row.id: row.version for row in uow.session.scalars(select(ProductionBoxRow))}
            review = max(uow.qc_reviews.for_serial(self.item), key=lambda r: r.attempt, default=None) if self.item else None
            task = uow.production.get(UUID(self.task["id"]))
            decisions = {key: uow.qc.decision_for(key) for key in inspections}
            journal = uow.qc.box_journal()
            by_items = [key for key in rows if uow.qc.rejected_by_items(key)]
        found = []
        for serial_id in self.pieces:
            depth, inspection = 0, self.root
            while rows[inspection][serial_id].outcome is not None and piece_word(
                    rows[inspection][serial_id]) == "rejected_again":   # снова брак — дальше его держит брак коробки R
                depth, inspection = depth + 1, of_box[rows[inspection][serial_id].rework_box_id]
            piece = rows[inspection][serial_id]
            status, box, number = serials[serial_id]
            found.append(SimpleNamespace(
                serial=serial_id, number=number, depth=depth, inspection=inspection, box_of_reject=inspections[inspection],
                disposition=piece.disposition, word=piece_word(piece), rework_box=piece.rework_box_id, status=status,
                box=box, goods=status == "Сдано на ГП"))
        return SimpleNamespace(
            pieces=found, versions=versions, review=review, cancelled=task.status.value == "Отменено", journal=journal,
            by_items=by_items, reject_version={key: pieces_version(decisions[key], rows[key].values()) for key in rows},
            item=None if self.item is None else ITEM_WAITING if review is None else (
                ITEM_ACCEPTED if serials[self.item][0] == "Принято ОТК" else ITEM_OPEN))

    @staticmethod
    def key(state) -> tuple:
        first, second = state.pieces
        shown = tuple(sorted((piece.depth, piece.disposition.value if piece.disposition else "", piece.word, piece.goods,
                              piece.status) for piece in state.pieces))
        return (shown, first.inspection == second.inspection,
                first.rework_box is not None and first.rework_box == second.rework_box, state.cancelled, state.item)

    # --- согласие --------------------------------------------------------------------------------------------------

    def check(self, state) -> set:
        """Журнал = статус и коробка изделия = должное по коробкам. → слова должных штук."""
        places = {"pending": ("Брак", "own"), "scrapped": ("Брак", "own"), "rework": ("На доработке", None),
                  "rechecking": ("В работе", "rework"), "accepted": ("Принято ОТК", "rework"),
                  "conceded": ("Принято ОТК", "rework"), "use_as_is": ("Брак", "own")}
        for piece in state.pieces:
            status, where = places[piece.word]
            box = {"own": piece.box_of_reject, "rework": piece.rework_box, None: None}[where]
            assert (piece.status, piece.box) == ("Сдано на ГП" if piece.goods else status, box), piece
        words = [piece.word for piece in state.pieces]
        owed = [word for word in words if word in OWED]
        assert dict(state.journal.owed) == ({self.box_b: len(owed)} if owed else {}), (words, state.journal)
        assert state.by_items == [], "брак, принятый числом, не становится решённым по изделиям"
        if self.done:
            assert _ladder(self.task)["made"] is not bool(owed), words
        return set(owed)

    def check_board(self, state) -> None:
        """Доска ОТК считает то же, что журнал."""
        words = [piece.word for piece in state.pieces]
        owed = [word for word in words if word in OWED]
        _as(QUALITY)
        project = next((row for row in _board(self.client)["projects"] if row["project"] == self.task["project"]), None)
        if state.cancelled:
            return   # отменённое задание доска ОТК не показывает
        waiting_item, accepted_item = state.item in (ITEM_WAITING, ITEM_OPEN), state.item == ITEM_ACCEPTED
        expected = {"rejected": words.count("pending"), "rework": words.count("rework"),
                    "waiting": words.count("rechecking") + waiting_item, "scrapped": words.count("scrapped"),
                    "accepted": words.count("accepted") + words.count("conceded") + accepted_item}
        if project is None:   # доска прячет проект, где ОТК делать нечего и приёмок не было
            assert not (expected["rejected"] or expected["rework"] or expected["waiting"] or expected["accepted"]), words
            return
        kb = _kb(project, "КБ1")
        assert {name: kb["counts"][name] for name in expected} == expected, (words, state.item)
        assert kb["done"] is (not owed and not waiting_item)

    # --- команды ---------------------------------------------------------------------------------------------------

    def inspect(self, box_id, accepted, rejected):
        with self.uow() as uow:
            version = uow.boxes.get(box_id).version
        return inspect_box(InspectBoxCommand(
            box_id=box_id, expected_version=version, accepted=accepted, rejected=rejected,
            defect_character="4.6.16 Маркировка" if rejected else "", defect_description="смазана" if rejected else "",
            instrument_ids=(), actor=ACTOR, now=NOW), self.uow())

    def commands(self, state, *, again: bool, goods: bool, cancel: bool, item: bool):
        """(команда, выполнится ли по таблице «решение × состояние штуки», вызов) — и те, что должны отказать."""
        now = NOW + timedelta(hours=1)
        for inspection in dict.fromkeys(piece.inspection for piece in state.pieces):
            version = state.reject_version[inspection]
            here = [piece for piece in state.pieces if piece.inspection == inspection]
            decision, words = here[0].disposition, {piece.word for piece in here}
            whole = inspection != self.root or len(here) == len(self.pieces)   # ни одна штука не ушла в брак коробки R
            may = allowed_by_table(OLD_AS_IS if "use_as_is" in words else decision, words, whole)
            at_rework = [piece.number for piece in here if piece.word == "rework"]
            for disposition in (REWORK, SCRAP, AS_IS):
                title = f"решение «{disposition.value}»"
                yield title, title in may, lambda i=inspection, v=version, d=disposition: (
                    decide_qc_rejection(DecideQcRejectionCommand(
                        inspection_id=i, disposition=d, act_reference="Акт", actor=ACTOR, now=now, version=v), self.uow()))
                title = f"исправить на «{disposition.value}»"
                yield title, title in may, (
                    lambda i=inspection, v=version, d=disposition: replace_box_decision(ReplaceBoxDecisionCommand(
                        inspection_id=i, disposition=d, act_reference="Акт 2", version=v, actor=ACTOR, now=now), self.uow()))
            yield "списать остаток", "списать остаток" in may, lambda i=inspection, n=len(at_rework): scrap_box_rework_rest(
                ScrapBoxReworkRestCommand(inspection_id=i, pieces=max(n, 1), reason="брак", actor=ACTOR, now=now), self.uow())
            for count in range(1, len(at_rework) + 1):   # в отменённом задании сдать нельзя
                yield f"сдать {count}", "сдать" in may and not state.cancelled, lambda i=inspection, v=version, n=tuple(
                        at_rework[:count]): (
                    hand_in_box_rework(HandInBoxReworkCommand(inspection_id=i, numbers=n, version=v, actor=ACTOR, now=now,
                                                              privileged=True), self.uow()))
        for box in dict.fromkeys(piece.rework_box for piece in state.pieces if piece.word == "rechecking"):
            inside = [piece for piece in state.pieces if piece.word == "rechecking" and piece.rework_box == box]
            may = allowed_by_table(inside[0].disposition, {"rechecking"}, False)
            yield "отменить сдачу", "отменить сдачу" in may, lambda b=box: cancel_box_rework_hand_in(
                CancelHandInCommand(box_id=b, expected_version=state.versions[b], reason="не те", actor=ACTOR, now=now,
                                    privileged=True), self.uow())
            for rejected in range(0, len(inside) + 1):
                if rejected and not (again and inside[0].depth == 0):
                    continue   # брак брака коробки R — та же машина; второй раз по кругу не идём
                yield f"приёмка R: брак {rejected} из {len(inside)}", "приёмка R" in may, (
                    lambda b=box, a=len(inside), r=rejected: self.inspect(b, a - r, r))
        if goods:
            for box in dict.fromkeys(piece.box for piece in state.pieces
                                     if piece.word in ("accepted", "conceded") and not piece.goods):
                yield "на склад ГП", True, lambda b=box: handoff_box(HandoffBoxCommand(
                    box_id=b, expected_version=state.versions[b], actor=ACTOR, now=now, finished_good_id=self.good), self.uow())
        if cancel and not state.cancelled:
            yield "отменить задание", True, self.cancel_task
        if item == "любой момент" and state.item == ITEM_WAITING:
            yield "попытка ОТК другого изделия", True, self.open_item
        if item == "любой момент" and state.item == ITEM_OPEN:
            yield "«Годен» другому изделию", True, lambda: decide_item(DecideItemCommand(
                serial_id=self.item, decision="accept", expected_version=state.review.version, checklist=CHECKLIST,
                etk_revision=None, actor=ACTOR, now=now, vswr=NO_VSWR), self.uow())

    def open_item(self):
        """Контролёр начал проверять другое изделие КБ: с этой минуты КБ смешанный."""
        record_check(RecordCheckCommand(
            serial_id=self.item, position=1, result="ok", value="", instrument_id=None, expected_version=0,
            checklist=CHECKLIST, etk_revision=None, actor=ACTOR, now=NOW + timedelta(hours=1)), self.uow())

    def cancel_task(self):
        with self.uow() as uow:
            uow.production.lock(UUID(self.task["id"]))
            cancel_task_in(uow.production.get(UUID(self.task["id"])), ACTOR, NOW, uow)
            uow.commit()


def test_the_doc_table_is_the_one_the_walk_checks():
    """Таблица «решение × состояние штуки → команды» в документе модуля — построчно `TABLE` этого обхода."""
    rows = [line.strip() for line in DOC.read_text(encoding="utf-8").splitlines()]
    begin = next((index for index, line in enumerate(rows) if line.startswith("| Решение \\ штука")), None)
    assert begin is not None, "в production.md нет таблицы команд брака коробки"
    assert rows[begin:begin + len(TABLE) + 2] == doc_table()
    assert not rows[begin + len(TABLE) + 2].startswith("|")


def test_an_old_use_as_is_can_only_be_replaced(file_api, tmp_path):  # noqa: F811
    """Решение «как есть», записанное до шага T2 (коробки C нет, штуки «Брак» в коробке B): выполняются ровно команды его
    строки таблицы."""
    client, _ = file_api
    stand = Stand(client, tmp_path, goods=False, item=False)
    with stand.uow() as uow:
        uow.session.add(ProductionQcDecisionRow(id=uuid4(), inspection_id=stand.root, disposition=AS_IS.value,
                                                decided_by="Мастер", decided_at=NOW, act_reference="Акт"))
        uow.commit()
    state = stand.read()
    assert {piece.word for piece in state.pieces} == {"use_as_is"} and not stand.check(state)
    copy, done = stand.save(), set()
    for title, allowed, command in stand.commands(state, again=False, goods=False, cancel=False, item=False):
        stand.load(copy)
        if allowed:
            command()
            stand.check(stand.read())
            done.add(title)
        else:
            with pytest.raises(REFUSED):
                command()
    assert done == {command.rstrip("*") for command in TABLE[OLD_AS_IS]["use_as_is"]}


@pytest.mark.parametrize(("name", "options"), [
    ("новый брак коробки R", {"again": True, "goods": False, "cancel": False, "item": ""}),
    ("новый брак R в смешанном КБ", {"again": True, "goods": False, "cancel": False, "item": "на проверке"}),
    ("склад ГП", {"again": False, "goods": True, "cancel": False, "item": ""}),
    ("отмена задания", {"again": False, "goods": False, "cancel": True, "item": ""}),
    ("задание «Выполнено»", {"again": False, "goods": False, "cancel": False, "item": "", "done": True}),
    ("попытка ОТК другого изделия", {"again": False, "goods": False, "cancel": False, "item": "любой момент"}),
])
def test_every_reachable_state_agrees_and_leads_to_an_end(file_api, tmp_path, name, options):  # noqa: F811
    client, _ = file_api
    options = dict(options)
    stand = Stand(client, tmp_path, goods=options["goods"], item=bool(options["item"]), done=options.pop("done", False))
    if options["item"] == "на проверке":
        stand.open_item()
    start = stand.read()
    owed = {stand.key(start): stand.check(start)}
    stand.check_board(start)
    ways: dict[tuple, dict[str, tuple]] = {}
    frontier = [(stand.key(start), stand.save())]
    while frontier:
        key, copy = frontier.pop()
        ways[key] = {}
        stand.load(copy)
        state = stand.read()
        for title, allowed, command in stand.commands(state, **options):
            try:
                command()
            except REFUSED as error:   # отказ ничего не записал: следующая команда — из того же состояния
                assert not allowed, f"«{title}» по таблице выполняется, а отказала в {key}: {error}"
                continue
            assert allowed, f"«{title}» по таблице отказывает, а выполнилась в {key}"
            after = stand.read()
            reached = stand.key(after)
            ways[key][title] = reached
            left = stand.check(after)   # каждый переход, а не только новое состояние
            if reached not in owed:
                stand.check_board(after)
                owed[reached] = left
                frontier.append((reached, stand.save()))
            stand.load(copy)
        copy.unlink()

    leads = {key for key, words in owed.items() if not words}   # конечные: КБ ничего не должны
    while True:
        more = {key for key, found in ways.items() if key not in leads and leads & set(found.values())}
        if not more:
            break
        leads |= more
    assert set(owed) == leads, f"тупики: {[(key, ways[key]) for key in set(owed) - leads]}"

    words = {tuple(piece[2] for piece in key[0]) for key in owed}
    titles = {title for found in ways.values() for title in found}
    assert {("rechecking", "rework"), ("rechecking", "scrapped"), ("conceded", "conceded")} <= {
        tuple(sorted(pair)) for pair in words}
    walked = {rule.rstrip("*") for decision in (None, REWORK, SCRAP) for rules in TABLE[decision].values() for rule in rules}
    assert {command for command in walked if not any(title.startswith(command) for title in titles)} == set()
    if options["again"]:
        assert "приёмка R: брак 1 из 2" in titles                       # коробка R принята частично
        assert any(piece[0] == 1 and piece[2] == "accepted" for key in owed for piece in key[0])   # круг до конца
        assert any(piece[0] == 1 and piece[2] == "scrapped" for key in owed for piece in key[0])
    if options["goods"]:
        assert any(piece[3] for key, left in owed.items() if left for piece in key[0])   # одна на складе, вторая должна
    if options["cancel"]:
        assert {word for key, left in owed.items() if key[3] for word in left} == OWED
    if options["item"]:
        assert {word for key, left in owed.items() if key[4] == ITEM_OPEN for word in left} == OWED
    if options["item"] == "любой момент":
        assert any(key[4] == ITEM_ACCEPTED and "rechecking" in left for key, left in owed.items())   # «Годен» при R в ОТК
    print(f"{name}: состояний {len(owed)}, переходов {sum(len(found) for found in ways.values())}")   # pytest -rP
