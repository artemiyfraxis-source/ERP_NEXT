"""Выданные документы печатают время, с которым выданы: стенные часы хранятся рядом с моментом (решение 22.12.2026).

Пояс ERP сменился (#1567), и лист, который строится заново из момента, показал бы другое время, а у ночных событий и другую
дату: тот же номер ревизии ЭТК — с другим штампом. Здесь у каждого выданного документа появляется штамп — стенные часы
(`timestamp without time zone`), с которыми он выдан. Экраны и печать читают штамп; колонки-моменты остаются для порядка и
сравнений.

- `techcard_revisions.issued_local` — от `occurred_at`; NOT NULL.
- `techcard_projects.issued_local` — от `issued_at`; CHECK: штамп есть ровно тогда, когда карта выдана.
- `td_issues.approved_local` — от `approved_at`; CHECK так же. Дата аннулирования нигде не печатается — штампа ей не нужно.
- `production_passport_documents`, `production_batch_passport_documents`: `issued_local` — от `issued_at`; `decided_local` —
  решение ОТК, как оно напечатано на листе; оба NOT NULL. Решение: замер (`measurement_id`); попытка ОТК («review:<id>») —
  последний замер изделия, если изделие мерили до выдачи (лист сборки), иначе время решения; коробка («box:<id>») — её
  приёмка; выборка партии — день выдачи. Паспорт на партию печатает последнее решение ОТК среди изделий, вошедших в него:
  годных и допущенных «как есть» до выдачи, без забракованных, возвращённых на доработку и негодных по КСВН
  (`_batch_decision`); сколько паспортов это правило не объяснило — в журнале миграции.
- `production_instrument_files`: `measured_local` и `calibrated_local` файлов замера .s2p — из заголовка файла, как их
  печатал паспорт СИ (дата замера и номер документа, время калибровки); CHECK: у .s2p штамп замера есть всегда.

Всё, что лежит в базе к этой миграции, выдал сервер, работавший по прежнему поясу, поэтому штамп старой строки — часы этого
пояса. Он назван только здесь. Миграция должна выйти вместе с #1567 (или раньше первого документа, выданного после него).
SQLite хранит моменты без пояса — это и есть стенные часы, они переносятся как есть.

Паспорта менять запрещено триггерами (0226, 0236). Они снимаются, штампы записываются, триггеры возвращаются тем же текстом —
одной транзакцией; в конце миграция сверяет определения «до» и «после» и отказывает, если триггера нет или он другой. PDF,
SHA-256 и остальные колонки не меняются (сверка числа строк и суммы отпечатков).

DESTRUCTIVE = False. Откат снимает только новые колонки.
"""

from __future__ import annotations

from datetime import date, datetime, time
import logging
import re
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa

revision = "0271_issued_local_stamps"
down_revision = "0269_qc_rejected_pieces"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

OLD_ZONE = "Europe/Moscow"   # пояс, по которому ERP выдавала документы до этой миграции
REVISIONS, CARDS, ISSUES = "techcard_revisions", "techcard_projects", "td_issues"
FILES = "production_instrument_files"
PASSPORTS, BATCHES = "production_passport_documents", "production_batch_passport_documents"
TRIGGERS = {PASSPORTS: "trg_production_passport_immutable", BATCHES: "trg_production_batch_passport_immutable"}
CHECKS = {
    CARDS: ("ck_techcard_projects_issued_local", "(issued_at IS NULL) = (issued_local IS NULL)"),
    ISSUES: ("ck_td_issues_approved_local", "(approved_at IS NULL) = (approved_local IS NULL)"),
    FILES: ("ck_production_instrument_files_measured_local", "lower(file_name) NOT LIKE '%.s2p' OR measured_local IS NOT NULL"),
}


def _postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _wall(column: str) -> str:
    """SQL: стенные часы прежнего пояса для момента колонки."""
    return f"{column} AT TIME ZONE '{OLD_ZONE}'" if _postgres() else column


def _old_wall(moment: datetime) -> datetime:
    """То же для уже прочитанного момента; SQLite отдаёт стенные часы без пояса — они и есть."""
    return moment.astimezone(ZoneInfo(OLD_ZONE)).replace(tzinfo=None) if moment.tzinfo is not None else moment


def _count(table: str, where: str = "1 = 1") -> int:
    return int(op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} WHERE {where}")).scalar() or 0)


# --- триггеры неизменности паспортов ---------------------------------------------------------------------------------


def _trigger(table: str) -> str:
    """Определение триггера таблицы, как его отдаёт база; нет, выключен или не один — отказ."""
    query = ("SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
             "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() AND c.relname = :table "
             "AND t.tgname = :name AND NOT t.tgisinternal AND t.tgenabled = 'O'" if _postgres() else
             "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :table AND name = :name")
    found = op.get_bind().execute(sa.text(query), {"table": table, "name": TRIGGERS[table]}).scalars().all()
    if len(found) != 1:
        raise RuntimeError(f"0271: у {table} нет действующего триггера {TRIGGERS[table]} — выданный паспорт можно было бы изменить")
    return found[0]


def _drop_trigger(table: str) -> None:
    op.execute(f"DROP TRIGGER {TRIGGERS[table]}" + (f" ON {table}" if _postgres() else ""))


def _restore_trigger(table: str, definition: str) -> None:
    # Текст — как есть: в сообщении триггера SQLite могут быть двоеточия, это не параметры.
    op.get_bind().exec_driver_sql(definition)
    after = _trigger(table)
    if after != definition:
        raise RuntimeError(f"0271: триггер {TRIGGERS[table]} вернулся другим: {after!r} вместо {definition!r}")


def _prints(table: str) -> tuple[int, list]:
    """Строк и содержимое архива — всё, кроме новых колонок, без самих PDF (их держит sha256)."""
    rows = op.get_bind().execute(sa.text(
        f"SELECT id, version, basis_key, sha256, length(pdf), issued_at, issued_by FROM {table} ORDER BY id")).all()
    return len(rows), rows


# --- файл замера СИ: замороженная копия разбора заголовка (instrument_characterization на 22.12.2026) ------------------


def _text(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def _date(text: str) -> date | None:
    for match in re.finditer(
            r"(?<!\d)(\d{4})[-.](\d{2})[-.](\d{2})(?!\d)|(?<!\d)(\d{2})[.](\d{2})[.](\d{2}|\d{4})(?!\d)", text):
        parts = match.groups()
        try:
            if parts[0]:
                return date(int(parts[0]), int(parts[1]), int(parts[2]))
            year = int(parts[5])
            return date(year + 2000 if year < 100 else year, int(parts[4]), int(parts[3]))
        except ValueError:
            continue
    return None


def _iso(text: str) -> datetime | None:
    """Штамп заголовка: с поясом — часы прежнего пояса, без пояса — как записан."""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return moment.astimezone(ZoneInfo(OLD_ZONE)).replace(tzinfo=None) if moment.tzinfo else moment
    except (ValueError, OverflowError):
        return None


def _midnight(day: date | None) -> datetime | None:
    return datetime.combine(day, time.min) if day else None


def _file_stamps(name: str, content: bytes, uploaded: datetime) -> tuple[datetime, datetime | None]:
    comments = [line.strip()[1:].strip() for line in _text(content).splitlines() if line.strip().startswith("!")]
    captured = calibrated = None
    for comment in comments:
        match = re.search(r"(?:^|[;\s])captured=(\d{4}-\d{2}-\d{2}T[^;\s]{1,40})(?:$|[;\s])", comment, re.I)
        if match and (captured := _iso(match[1]) or _midnight(_date(match[1]))):
            break
    for comment in comments[:100]:
        match = re.search(r"(?:calibration=| at )(\d{4}-\d{2}-\d{2}T[0-9:.+Z-]{5,32})", comment[:2000])
        if match and (calibrated := _iso(match[1])):
            break
    measured = captured or _midnight(_date("\n".join(comments))) or _midnight(_date(name)) or uploaded
    return measured, calibrated


def _stamp_files() -> int:
    bind = op.get_bind()
    files = sa.table(FILES, sa.column("id", sa.Uuid()), sa.column("file_name", sa.String()), sa.column("content", sa.LargeBinary()),
                     sa.column("uploaded_at", sa.DateTime(timezone=True)), sa.column("measured_local", sa.DateTime()),
                     sa.column("calibrated_local", sa.DateTime()))
    ids = bind.execute(sa.select(files.c.id).where(sa.func.lower(files.c.file_name).like("%.s2p"))).scalars().all()
    for file_id in ids:   # по одному: файл — до 20 МБ
        name, content, uploaded = bind.execute(
            sa.select(files.c.file_name, files.c.content, files.c.uploaded_at).where(files.c.id == file_id)).one()
        measured, calibrated = _file_stamps(name, bytes(content or b""), _old_wall(uploaded))
        bind.execute(files.update().where(files.c.id == file_id).values(measured_local=measured, calibrated_local=calibrated))
    return len(ids)


# --- решение ОТК на листе паспорта ------------------------------------------------------------------------------------


def _is_basis(column: str, prefix: str) -> str:
    """SQL: id строки — тот, что в основании «<prefix><id>[#r<n>]» (сравнение текстом: SQLite хранит uuid 32 знаками)."""
    text = f"substr(d.basis_key, {len(prefix) + 1}, 36)"
    return f"CAST({column} AS text) = {text}" if _postgres() else f"{column} = replace({text}, '-', '')"


def _decided_sql() -> str:
    # Лист сборки, принятой по попытке ОТК («использовать как есть»), печатает её замер, а не время решения.
    measured = (f"SELECT {_wall('m.measured_at')} FROM production_vswr_measurements m WHERE m.serial_id = d.serial_id "
                "AND m.measured_at <= d.issued_at ORDER BY m.attempt DESC LIMIT 1")
    return f"""CASE
        WHEN d.measurement_id IS NOT NULL THEN
            (SELECT {_wall('m.measured_at')} FROM production_vswr_measurements m WHERE m.id = d.measurement_id)
        WHEN d.basis_key LIKE 'review:%' THEN COALESCE(({measured}),
            (SELECT {_wall('r.decided_at')} FROM production_qc_reviews r WHERE {_is_basis('r.id', 'review:')}))
        WHEN d.basis_key LIKE 'box:%' THEN COALESCE(({measured}),
            (SELECT {_wall('q.inspected_at')} FROM production_qc_inspections q WHERE {_is_basis('q.box_id', 'box:')}))
        END"""


def _within(number: str, first: str, last: str) -> bool:
    """Заводской номер между первым и последним номером паспорта на партию (замороженная копия `item_passport._within`)."""
    def split(value: str) -> tuple[str, int | None]:
        head, _, tail = value.rpartition(".")
        return head, int(tail) if tail.isdigit() else None
    (head, k), (low_head, low), (high_head, high) = split(number), split(first), split(last)
    if k is None or low is None or high is None or not head == low_head == high_head:
        return number in (first, last)
    return low <= k <= high


def _batch_decision(paper) -> tuple[datetime | None, bool]:
    """(решение ОТК на листе паспорта на партию, объясняется ли оно правилом листа).

    Основание партии — отпечаток состава, не ссылка, поэтому состав восстанавливается правилом листа (`batch_passport_data` на
    22.12.2026) на день выдачи: номер изделия — в диапазоне паспорта; его последняя попытка ОТК, открытая до выдачи, —
    «Годен» или «Брак», допущенный «как есть» тоже до выдачи; изделие с негодным своим замером КСВН в паспорт не входит; при
    «Контроле ОТК» каждое изделие входят только принятые «партией ОТК». Какой вариант верен, говорит число изделий в самом
    паспорте. Ни один не подошёл (например, КСВН требовала ЭТК, а изделие не мерили) — берётся последнее решение среди
    годных, а паспорт считается необъяснённым: миграция пишет в журнал, сколько таких. Решения нет (приняты коробкой) — None."""
    bind = op.get_bind()

    def read(table: str, where, **columns) -> list:
        source = sa.table(table, *(sa.column(name, kind) for name, kind in columns.items()))
        return bind.execute(sa.select(*source.c).where(where(source.c))).all()
    moment, uid = sa.DateTime(timezone=True), sa.Uuid()
    serials = {row.id: row for row in read("production_serials", lambda c: c.task_id == paper.task_id, id=uid, task_id=uid,
                                           factory_number=sa.String(), status=sa.String(), current_box_id=uid)
               if _within(row.factory_number or "", paper.first_factory_number, paper.last_factory_number)}
    ids, issued = list(serials), paper.issued_at
    latest: dict = {}
    for row in read("production_qc_reviews", lambda c: c.serial_id.in_(ids), serial_id=uid, attempt=sa.Integer(), state=sa.String(),
                    disposition=sa.String(), reason=sa.Text(), opened_at=moment, decided_at=moment, disposed_at=moment):
        if row.opened_at <= issued and (row.serial_id not in latest or row.attempt > latest[row.serial_id].attempt):
            latest[row.serial_id] = row
    measured: dict = {}
    for row in read("production_vswr_measurements", lambda c: c.serial_id.in_(ids), serial_id=uid, attempt=sa.Integer(),
                    measured_at=moment, verdict=sa.String(), loss_verdict=sa.String(), verdict_manual=sa.Boolean(), file_meta=sa.JSON()):
        if row.measured_at <= issued and (row.serial_id not in measured or row.attempt > measured[row.serial_id].attempt):
            measured[row.serial_id] = row

    def accepted(row) -> bool:
        if row.decided_at is None or row.decided_at > issued:
            return False
        conceded = row.disposition == "Использовать как есть" and row.disposed_at is not None and row.disposed_at <= issued
        return row.state == "accepted" or row.state == "rejected" and conceded

    def unfit(serial_id) -> bool:
        """Свой замер изделия есть, но не годен или остался за прежней попыткой ОТК (`qc_items.stands`, `vswr.readiness`)."""
        row, review = measured.get(serial_id), latest.get(serial_id)
        if row is None:
            return False
        held = not row.verdict_manual and bool((row.file_meta or {}).get("confirmation_required"))
        stale = review is not None and review.attempt > 1 and row.measured_at <= review.opened_at
        return stale or row.verdict != "pass" or row.loss_verdict == "fail" or held
    good = [row for row in latest.values() if accepted(row)]
    boxed = [key for key, row in serials.items() if key not in latest and (
        row.status == "Принято ОТК" or row.status == "Сдано на ГП" and row.current_box_id is not None)]
    by_batch = [row for row in good if row.state == "accepted" and (row.reason or "").startswith("Принято партией ОТК")]
    found = set()
    for rows, plain in ((good, boxed), (by_batch, [])):
        for skip in (lambda _key: False, unfit):
            carried = [row for row in rows if not skip(row.serial_id)]
            if len(carried) + sum(not skip(key) for key in plain) == paper.quantity:
                found.add(max((row.decided_at for row in carried), default=None))
    if len(found) == 1:
        return found.pop(), True
    return max((row.decided_at for row in good), default=None), False


def _stamp_batches() -> None:
    bind = op.get_bind()
    papers = sa.table(BATCHES, *(sa.column(name, kind) for name, kind in (
        ("id", sa.Uuid()), ("task_id", sa.Uuid()), ("quantity", sa.Integer()), ("first_factory_number", sa.String()),
        ("last_factory_number", sa.String()), ("issued_at", sa.DateTime(timezone=True)), ("decided_local", sa.DateTime()))))
    unexplained = total = 0
    for paper in bind.execute(sa.select(*(column for column in papers.c if column.name != "decided_local"))).all():
        decided, explained = _batch_decision(paper)
        total, unexplained = total + 1, unexplained + (not explained)
        if decided is not None:
            bind.execute(papers.update().where(papers.c.id == paper.id).values(decided_local=_old_wall(decided)))
    if unexplained:
        logger.warning("0271: паспортов на партию %s, из них решение ОТК не объясняется правилом листа — %s: записано последнее "
                       "решение среди годных изделий, сверьте эти паспорта с бумагой до перевыпуска", total, unexplained)


def _stamp_passports(table: str) -> None:
    # Выборка партии и основание, которого больше нет в базе: на листе — день выдачи.
    decided = f"COALESCE({_decided_sql()}, {_wall('d.issued_at')})" if table == PASSPORTS else _wall("d.issued_at")
    op.get_bind().execute(sa.text(f"UPDATE {table} AS d SET issued_local = {_wall('d.issued_at')}, decided_local = {decided}"))
    if table == BATCHES:
        _stamp_batches()


# --- миграция ---------------------------------------------------------------------------------------------------------


def _add(table: str, *columns: str) -> None:
    with op.batch_alter_table(table) as batch:
        for column in columns:
            batch.add_column(sa.Column(column, sa.DateTime(), nullable=True))


def upgrade() -> None:
    before = {table: _count(table) for table in (REVISIONS, CARDS, ISSUES, FILES)}

    _add(REVISIONS, "issued_local")
    op.execute(f"UPDATE {REVISIONS} SET issued_local = {_wall('occurred_at')}")
    with op.batch_alter_table(REVISIONS) as batch:
        batch.alter_column("issued_local", existing_type=sa.DateTime(), nullable=False)

    for table, moment, stamp in ((CARDS, "issued_at", "issued_local"), (ISSUES, "approved_at", "approved_local")):
        _add(table, stamp)
        op.execute(f"UPDATE {table} SET {stamp} = {_wall(moment)} WHERE {moment} IS NOT NULL")
    _add(FILES, "measured_local", "calibrated_local")
    measured = _stamp_files()
    for table, (name, rule) in CHECKS.items():
        with op.batch_alter_table(table) as batch:
            batch.create_check_constraint(name, rule)

    for table in TRIGGERS:
        definition, archived = _trigger(table), _prints(table)
        _drop_trigger(table)
        _add(table, "issued_local", "decided_local")
        _stamp_passports(table)
        with op.batch_alter_table(table) as batch:
            batch.alter_column("issued_local", existing_type=sa.DateTime(), nullable=False)
            batch.alter_column("decided_local", existing_type=sa.DateTime(), nullable=False)
        _restore_trigger(table, definition)
        if _prints(table) != archived:
            raise RuntimeError(f"0271: выданные паспорта {table} изменились")
        before[table] = archived[0]

    after = {table: _count(table) for table in before}
    logger.info("0271: строк до %s, после %s; файлов замера со штампом %s", before, after, measured)
    if before != after:
        raise RuntimeError(f"0271: число строк изменилось: {before} → {after}")


def downgrade() -> None:
    for table in TRIGGERS:
        definition = _trigger(table)
        _drop_trigger(table)
        with op.batch_alter_table(table) as batch:
            batch.drop_column("decided_local")
            batch.drop_column("issued_local")
        _restore_trigger(table, definition)
    for table, (name, _rule) in CHECKS.items():
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name, type_="check")
    for table, columns in ((FILES, ("calibrated_local", "measured_local")), (ISSUES, ("approved_local",)),
                           (CARDS, ("issued_local",)), (REVISIONS, ("issued_local",))):
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column)
