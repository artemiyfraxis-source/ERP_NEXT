"""Миграция 0284: у прежних проводов появляются ключ марки и ключ цвета — те же, что считает приложение, — и база сама не пускает вторую
строку одной марки и цвета; пара или строка без марки останавливают её с названием и без следа; откат убирает столбцы, строки целы, повторный
ход заполняет их так же; схема — как у модели. Замороженная копия ключа — та же функция, что в приложении сегодня: разошлись — нужна новая
миграция, которая заполнит столбцы заново. На PostgreSQL — то же, если задан ERP_TEST_POSTGRES_URL."""

from __future__ import annotations

import json
import os
from pathlib import Path
import random
import shutil
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from app.db_integrity import compare, take_snapshot
from app.modules.references.cables import cable_mark
from app.modules.references.domain import wire_row_keys
from app.modules.references.infrastructure import WireRecordRow
from tests.migrations.seed_any_revision import seed

AFTER, TABLE = "0284_wire_mark_colour_unique", "wire_records"


def _config(url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    return config


REVISION = ScriptDirectory.from_config(_config("sqlite://")).get_revision(AFTER)
MIGRATION, BEFORE = REVISION.module, REVISION.down_revision


def _create(admin, name: str, template: str = "") -> None:
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}" + (f" TEMPLATE {template}" if template else "")))


def _drop(admin, name: str) -> None:
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def seeded(request, tmp_path_factory):
    """→ make(): the address of a fresh copy of one database at the previous revision, a few rows in every table."""
    names, admin = [], None
    if request.param == "sqlite":
        folder = tmp_path_factory.mktemp("wires-0284")
        address = lambda name: f"sqlite+pysqlite:///{(folder / name).as_posix()}"  # noqa: E731
        copy = lambda name: shutil.copyfile(folder / "seeded", folder / name)  # noqa: E731
        first = "seeded"
    else:
        raw = os.environ.get("ERP_TEST_POSTGRES_URL")
        if raw is None:
            pytest.skip("ERP_TEST_POSTGRES_URL is not set (0284 not verified on PostgreSQL)")
        root = make_url(raw).set(drivername="postgresql+psycopg")
        if root.host not in {"localhost", "127.0.0.1", "::1"} or root.database != "erp_stock_test":
            pytest.fail("ERP_TEST_POSTGRES_URL requires PostgreSQL on loopback, database erp_stock_test", pytrace=False)
        admin = create_engine(root, isolation_level="AUTOCOMMIT", poolclass=NullPool)
        first = f"erp_0284_{uuid4().hex[:12]}"
        address = lambda name: root.set(database=name).render_as_string(hide_password=False)  # noqa: E731
        copy = lambda name: _create(admin, name, first)  # noqa: E731
        names.append(first)
        _create(admin, first)

    def make() -> str:
        names.append(name := f"erp_0284_{uuid4().hex[:12]}")
        copy(name)
        return address(name)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.delenv("ERP_DATABASE_URL", raising=False)
            command.upgrade(_config(address(first)), BEFORE)
        engine = create_engine(address(first), poolclass=NullPool)
        assert seed(engine).get(TABLE)
        engine.dispose()
        yield make
    finally:
        if admin is not None:
            for name in names:
                _drop(admin, name)
            admin.dispose()


@pytest.fixture
def base(seeded, monkeypatch):
    """(alembic config, engine) of a database at the previous revision."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = seeded()
    engine = create_engine(url, poolclass=NullPool)
    yield _config(url), engine
    engine.dispose()


def _id(engine, record_id: UUID) -> str:
    return str(record_id) if engine.dialect.name == "postgresql" else record_id.hex


def _insert(connection, engine, mark: str, color: str | None, *, display: str = "x", keys: tuple[str, str] | None = None, fields=None) -> UUID:
    record_id = uuid4()
    fields = {"Марка": mark, **({} if color is None else {"Цвет": color})} if fields is None else fields
    more = dict(zip(("mark_twin_key", "color_key"), keys or ()))
    row = {"id": _id(engine, record_id), "tab": "prov", "display_text": display, "normalized_search": "x", "source_sheet": "", "sort_key": "x",
           "fields": json.dumps(fields, ensure_ascii=False), **more}
    connection.execute(text("INSERT INTO reference_records (id, tab) VALUES (:id, 'prov')"), {"id": row["id"]})
    connection.execute(text(f"INSERT INTO {TABLE} ({', '.join(row)}) VALUES ({', '.join(':' + name for name in row)})"), row)
    return record_id


def _plant(engine, *rows, archived: tuple[int, ...] = ()) -> list[UUID]:
    """(марка, цвет) → строки, как их держит прежняя ревизия; `archived` — какие из них в архиве."""
    with engine.begin() as connection:
        ids = [_insert(connection, engine, *row) for row in rows]
        for place in archived:
            connection.execute(text("INSERT INTO reference_entries (id, kind, key, normalized_key, value, position) VALUES (:id, 'record_archive', :key, :key, 'дубль', 0)"),
                               {"id": _id(engine, uuid4()), "key": str(ids[place])})
    return ids


def _keys(engine) -> dict[UUID, tuple[str, str]]:
    with engine.connect() as connection:
        return {UUID(str(row[0])): (row[1], row[2]) for row in connection.execute(text(f"SELECT id, mark_twin_key, color_key FROM {TABLE}"))}


def _rows(engine) -> list:
    with engine.connect() as connection:
        return sorted(((str(row.id), row.tab, row.display_text, row.sort_key, json.dumps(row.fields), row.edited_in_erp) for row in connection.execute(
            text(f"SELECT id, tab, display_text, sort_key, fields, edited_in_erp FROM {TABLE}"))))


ROWS = (
    ("АУД 0,5", "синий"), ("АУД 0,5", "Жёлто-зелёный"), ("АУД 0,5", None), ("АУД 0,75", "синий"),
    ("МГТФ 2×0,5", "красный"), ("НВ-4  0.20", " Белый  с  чёрным "), ("Т" * 400, "ц" * 400),
)
SPELLINGS = (
    "", " ", "-", "АУД 0,5", "АУД 0.5", "ауд 0,5", "АУД  0,5", " АУД\t0,5 ", "АУД-0,5", "2×0,5", "2х0,5", "2x0.5", "2 х 0,5", "3x(2×0,5)", "RG-58 C/U", "МГТФ×2",
    "1,5,2", "1, 5", "ЁЛКА", "ёлка", "елка", "Straße", "İ", "жёлто-зелёный", "Желто-Зеленый", "желто - зеленый", "Белый  с  чёрным", "Т" * 200, "Т" * 201, "т" * 400,
)


def test_the_frozen_keys_are_todays_keys_of_the_application():
    rng = random.Random(284)
    texts = [*SPELLINGS, *("".join(rng.choices("0123456789,.xх×XХ -–()АаЁёRg\t", k=rng.randint(1, 14))) for _ in range(20_000))]
    for mark, color in zip(texts, reversed(texts)):
        for fields, display in (({"Марка": mark, "Цвет": color}, "АУД 9,9"), ({"Марка": "", "Цвет": color}, mark), ({"Цвет": None}, mark), ({}, mark)):
            here = cable_mark(SimpleNamespace(fields=fields, display_text=display))
            assert MIGRATION._mark(fields, display) == here
            assert MIGRATION._keys(fields, here) == wire_row_keys(fields, here), (fields, display)
    assert max(len(MIGRATION._keys({}, mark)[0]) for mark in texts) == 200
    of = lambda mark, color="": MIGRATION._keys({"Цвет": color}, mark)  # noqa: E731
    assert of("АУД 0,5", "Жёлтый") == of("АУД 0.5", " желтый ") == of("ауд  0,5", "ЖЕЛТЫЙ") == ("ауд0.5", "желтый")
    assert of("ёлка") != of("елка") and of("АУД 0,5") != of("АУД 05")  # «ё» складывает только цвет


def test_the_rows_get_the_keys_of_the_application_and_stay_as_they_were(base, capsys):
    config, engine = base
    ids = _plant(engine, *ROWS, archived=(3,))
    with engine.begin() as connection:  # без «Марки» строку зовут по `display_text`, как в приложении
        ids.append(_insert(connection, engine, "", None, display="ПВ-3 1,5", fields={"Марка": "", "AWG": "16"}))
    rows, before = _rows(engine), take_snapshot(engine)
    command.upgrade(config, AFTER)
    after = take_snapshot(engine)
    assert _rows(engine) == rows and after["tables"] == before["tables"]
    assert [line for line in compare(before, after) if "а последняя миграция" not in line] == []
    keys = _keys(engine)
    assert [keys[record_id] for record_id in ids[:6]] == [
        ("ауд0.5", "синий"), ("ауд0.5", "желто-зеленый"), ("ауд0.5", ""), ("ауд0.75", "синий"), ("мгтф2x0.5", "красный"), ("нв40.20", "белый с черным")]
    assert [len(key) for key in keys[ids[6]]] == [200, 200] and keys[ids[7]] == ("пв31.5", "")
    assert f"0284: {TABLE}: строк {len(rows)}, без марки 0, пар одной марки и цвета 0" in capsys.readouterr().out

    command.downgrade(config, BEFORE)
    assert _rows(engine) == rows and not {"mark_twin_key", "color_key"} & {column["name"] for column in inspect(engine).get_columns(TABLE)}
    assert take_snapshot(engine)["tables"] == before["tables"]
    command.upgrade(config, AFTER)
    assert _keys(engine) == keys and _rows(engine) == rows


@pytest.mark.parametrize(("one", "other", "archived"), [
    (("АУД 0,5", "синий"), ("АУД 0.5", "Синий"), ()),
    (("АУД 0,5", "жёлтый"), ("ауд  0,5", "Желтый"), ()),
    (("АУД 0,5", None), ("АУД-0,5", ""), ()),
    (("МГТФ 2×0,5", "белый"), ("МГТФ 2x0.5", "белый"), (0,)),  # архивная строка тоже занимает марку и цвет
])
def test_a_pair_stops_it_named_and_nothing_is_written(base, one, other, archived):
    config, engine = base
    ids = _plant(engine, one, other, ("АУД 0,75", "синий"), archived=archived)
    rows = _rows(engine)
    with pytest.raises(RuntimeError, match="0284: в «Монтажных проводах» у одной марки и цвета несколько строк") as stopped:
        command.upgrade(config, AFTER)
    said = str(stopped.value)
    assert all(f"«{mark}» " + (f"цвета «{color}»" if color else "без цвета") + f" ({record_id})" in said for (mark, color), record_id in zip((one, other), ids))
    assert "0,75" not in said and "ничего не изменено" in said
    assert _rows(engine) == rows and "mark_twin_key" not in {column["name"] for column in inspect(engine).get_columns(TABLE)}


def test_a_row_without_a_mark_stops_it_too(base):
    config, engine = base
    with engine.begin() as connection:
        nameless = _insert(connection, engine, " - ", "синий", display=" ")
    with pytest.raises(RuntimeError, match=f"строки без марки — {nameless}"):
        command.upgrade(config, AFTER)
    assert "mark_twin_key" not in {column["name"] for column in inspect(engine).get_columns(TABLE)}


def test_the_base_refuses_a_second_row_past_the_application(base):
    config, engine = base
    one, two = _plant(engine, ("АУД 0,5", "синий"), ("АУД 0,5", "белый"))
    command.upgrade(config, AFTER)

    def refused(run) -> None:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            run(connection)
    refused(lambda connection: _insert(connection, engine, "АУД 0.5", "Синий", keys=("ауд0.5", "синий")))
    refused(lambda connection: _insert(connection, engine, "", "синий", keys=("", "синий")))
    refused(lambda connection: _insert(connection, engine, "АУД 0.5", "красный"))  # без ключей
    refused(lambda connection: connection.execute(text(f"UPDATE {TABLE} SET color_key = 'синий' WHERE id = :id"), {"id": _id(engine, two)}))
    with engine.begin() as connection:
        blank = _insert(connection, engine, "АУД 0,5", None, keys=("ауд0.5", ""))
    refused(lambda connection: _insert(connection, engine, "АУД 0,5", None, keys=("ауд0.5", "")))  # «без цвета» тоже одно
    keys = _keys(engine)
    assert (keys[one], keys[two], keys[blank]) == (("ауд0.5", "синий"), ("ауд0.5", "белый"), ("ауд0.5", ""))


def test_the_integrity_check_counts_the_wires_whose_keys_are_not_their_own(base):
    """SQL мимо приложения сменил «Цвет» или «Марку» — ключ остался старым, и UNIQUE пустил бы вторую такую строку: снимок
    `app.db_integrity` (репетиция обновления и ночная сверка) называет её. До 0284 столбцов нет — и счёта нет."""
    config, engine = base
    ids = _plant(engine, ("АУД 0,5", "синий"), ("АУД 0,75", "белый"), ("АУД 1,0", None))
    assert "wire_keys_mismatch" not in take_snapshot(engine)["counts"]
    command.upgrade(config, AFTER)
    good = take_snapshot(engine)
    assert good["counts"]["wire_keys_mismatch"] == 0 and "wire_keys_mismatch" not in good["details"]
    with engine.begin() as connection:
        for record_id, fields in zip(ids, ({"Марка": "АУД 0,5", "Цвет": "красный"}, {"Марка": "АУД 0,35", "Цвет": "белый"}, {"Марка": "ауд 1.0", "Поставщик": "Паритет"})):
            connection.execute(text(f"UPDATE {TABLE} SET fields = :fields WHERE id = :id"),
                               {"fields": json.dumps(fields, ensure_ascii=False), "id": _id(engine, record_id)})
    bad = take_snapshot(engine)
    assert bad["counts"]["wire_keys_mismatch"] == 2  # третья — та же марка в другом написании: ключ прежний
    named = json.loads(json.dumps(bad, ensure_ascii=False))["details"]["wire_keys_mismatch"]
    assert sorted(named, key=lambda item: item["mark"]) == [
        {"mark": "АУД 0,35", "stored": ["ауд0.75", "белый"], "expected": ["ауд0.35", "белый"]},
        {"mark": "АУД 0,5", "stored": ["ауд0.5", "синий"], "expected": ["ауд0.5", "красный"]}]
    assert [line for line in compare(good, bad) if "Стало хуже" in line and "монтажные провода" in line]


def test_the_schema_is_the_models(base):
    config, engine = base
    old = {check["name"] for check in inspect(engine).get_check_constraints(TABLE)}
    keys = inspect(engine).get_foreign_keys(TABLE)
    command.upgrade(config, AFTER)
    inspector, model = inspect(engine), WireRecordRow.__table__
    assert {column["name"]: (column["type"].compile(engine.dialect), column["nullable"]) for column in inspector.get_columns(TABLE) if column["name"].endswith("_key")
            and column["name"] in ("mark_twin_key", "color_key")} == {
        name: (model.c[name].type.compile(engine.dialect), model.c[name].nullable) for name in ("mark_twin_key", "color_key")}
    assert {check["name"] for check in inspector.get_check_constraints(TABLE)} == old | {MIGRATION.CHECK} == {
        str(item.name) for item in model.constraints if str(item.name).startswith("ck_")}
    assert [(item["name"], item["column_names"]) for item in inspector.get_unique_constraints(TABLE)] == [
        (str(item.name), list(item.columns.keys())) for item in model.constraints if str(item.name).startswith("uq_")]
    assert inspector.get_foreign_keys(TABLE) == keys and [key["options"].get("deferrable") for key in keys] == [True]
    assert {index["name"] for index in inspector.get_indexes(TABLE) if not index.get("duplicates_constraint")} == {index.name for index in model.indexes}
    assert MIGRATION.DESTRUCTIVE is False
