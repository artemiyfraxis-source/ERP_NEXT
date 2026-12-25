"""Миграция 0276 («одна деталь — одна действующая строка»): ключи заполнены по обеим таблицам так же, как их ведёт приложение; две действующие строки одной
детали останавливают её с обоими артикулами и без следа в базе; архивные ей не мешают; откат убирает таблицу, повторный ход заполняет её так же; схема — как у
моделей. Замороженная копия ключа в миграции — та же функция, что в приложении сегодня: разошлись — нужна новая миграция, которая заполнит таблицу заново."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

import app.main  # noqa: F401 — вся схема моделей
from app.db_integrity import compare, take_snapshot
from app.modules.references.infrastructure import TerminalArticleKeyRow, terminal_key_drift
from app.modules.references.technology import TerminalRecord, part_keys
from app.shared.persistence import create_schema
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.references.one_wire_norms import other_sign
from tests.shared.test_article_fraction import ARTICLES, _random_articles

BACKEND = Path(__file__).resolve().parents[2]
AFTER, TABLE = "0276_terminal_article_keys", "terminal_article_keys"


def _url(path: Path) -> str:
    return f"sqlite+pysqlite:///{path.as_posix()}"


def _config(path: Path) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", _url(path))
    return config


REVISION = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER)
MIGRATION, BEFORE = REVISION.module, REVISION.down_revision


def _with_engine(path: Path, action):
    engine = create_engine(_url(path))
    try:
        return action(engine)
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def seeded_before(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("terminal-keys") / "before.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    inserted = _with_engine(path, seed)
    assert inserted.get("terminal_records") and inserted.get("lug_records")
    return path


@pytest.fixture()
def database(seeded_before, tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(seeded_before, path)
    return path


def _plant(path: Path, *rows: tuple[str, dict], archived: tuple[int, ...] = ()) -> list[UUID]:
    """(таблица, поля) → строки справочника, как их держит прежняя ревизия; `archived` — какие из них в архиве."""
    ids = [uuid4() for _row in rows]

    def write(engine):
        with engine.begin() as connection:
            for place, (record_id, (tab, fields)) in enumerate(zip(ids, rows)):
                connection.execute(text("INSERT INTO reference_records (id, tab) VALUES (:id, :tab)"), {"id": record_id.hex, "tab": tab})
                connection.execute(text(
                    f"INSERT INTO {'lug_records' if tab == 'lug' else 'terminal_records'} (id, tab, display_text, normalized_search, source_sheet, sort_key, fields)"
                    " VALUES (:id, :tab, 'x', 'x', '', 'x', :fields)"), {"id": record_id.hex, "tab": tab, "fields": json.dumps(fields, ensure_ascii=False)})
                if place in archived:
                    connection.execute(text("INSERT INTO reference_entries (id, kind, key, normalized_key, value, position) VALUES (:id, 'record_archive', :key, :key, 'дубль', 0)"),
                                       {"id": uuid4().hex, "key": str(record_id)})
    _with_engine(path, write)
    return ids


def _keys(path: Path) -> dict[UUID, dict[str, bool]]:
    def read(engine):
        found: dict[UUID, dict[str, bool]] = {}
        with Session(engine) as session:
            for row in session.scalars(select(TerminalArticleKeyRow)):
                found.setdefault(row.record_id, {})[row.key] = row.live
        return found
    return _with_engine(path, read)


ROWS = (
    ("ter", {"terArticle": "43030-0001"}),
    ("ter", {"terArticle": "430300001", "terArticleBag": "43030-0007"}),  # дубль первой: первая в архиве
    ("lug", {"terArticle": "НВИ 2,5-4"}),
    ("ter", {"terArticle": "SPH-002T-P0.5S", "Артикул контакта (BAG)": "SPH-002T-P0.5L"}),  # строка старше ключей карточки: BAG — только в колонке листа
    ("ter", {"Артикул  контакта\n(REEL)": "нет ключа", "Серия": "XH"}),  # без артикула — без ключа
    ("ter", {"terArticle": "X1"}),  # короче, чем ищет карта
    ("lug", {"terArticle": "45.7373.8006"}),
    ("lug", {"terArticle": "т" * 300}),
)


def test_the_frozen_key_is_todays_key_of_the_application():
    spellings = [*ARTICLES, *filter(None, map(other_sign, ARTICLES)), *_random_articles(20_000)]
    spellings += [spelling.replace(".", " . ") for spelling in spellings] + [spelling.replace(",", ", ") for spelling in spellings]
    spellings += ["", " ", "X1", "т" * 300, "ABC 100,5", "ABC 1005", "НВИ .5-4", "НВИ ,5-4", "(Male),22-26AWG", "12.10.2026"]
    assert [spelling for spelling in spellings if MIGRATION._part_keys(spelling) != part_keys(spelling)] == []
    for fields in (*(row for _tab, row in ROWS), {"terArticle": " A-1 ", "terArticleBag": " B-1 "}, {"terArticle": "A-1", "terArticleBag": "", "Bag": "B-1"},
                   {"terArticle": "A-1", "Артикул для заказа (BAG)": "B-1"}, {"terArticle": "A-1", "Артикул (BAG)": "B-1", "bag": "C-1"}, {"terArticle": None, "bag": None}, {}):
        record = TerminalRecord.from_fields(fields)
        assert MIGRATION._articles(fields) == [article.strip() for article in (record.article or "", record.article_bag) if article.strip()], fields


def test_upgrade_fills_the_keys_as_the_application_keeps_them_and_touches_no_row(database, capsys):
    ids = _plant(database, *ROWS, archived=(0,))
    before = _with_engine(database, take_snapshot)
    command.upgrade(_config(database), AFTER)
    after = _with_engine(database, take_snapshot)
    assert [line for line in compare(before, after) if "а последняя миграция" not in line] == []
    assert {table: count for table, count in after["tables"].items() if table != TABLE} == before["tables"]
    keys = _keys(database)
    assert [keys.get(record_id) for record_id in ids] == [
        {"430300001": False}, {"430300001": True, "430300007": True}, {key: True for key in part_keys("НВИ 2,5-4")},
        {key: True for article in ("SPH-002T-P0.5S", "SPH-002T-P0.5L") for key in part_keys(article)}, None, None,
        {key: True for key in part_keys("45.7373.8006")}, {key: True for key in part_keys("т" * 300)}]
    assert len(keys[ids[2]]) == len(keys[ids[6]]) == 2 and max(map(len, keys[ids[7]])) == 200
    assert _with_engine(database, lambda engine: terminal_key_drift(Session(engine))) == []
    out = capsys.readouterr().out
    assert "0276: terminal_records: строк " in out and "0276: lug_records: строк " in out and f"в архиве {sum(not live for row in keys.values() for live in row.values())};" in out
    assert "архивных строк рядом с действующей под одним ключом: 1\n" in out  # «43030-0001»


@pytest.mark.parametrize(("rows", "named"), [
    ((("ter", {"terArticle": "43030-0001"}), ("ter", {"terArticle": "430300001"})), "«43030-0001» (Терминалы) и «430300001» (Терминалы)"),
    ((("lug", {"terArticle": "НВИ 2,5-4"}), ("lug", {"terArticle": "НВИ 2.5-4"})), "«НВИ 2,5-4» (Наконечники) и «НВИ 2.5-4» (Наконечники)"),
    ((("ter", {"terArticle": "НВИ 2.5-4"}), ("lug", {"terArticle": "НВИ 2.5-4"})), "«НВИ 2.5-4» (Наконечники) и «НВИ 2.5-4» (Терминалы)"),  # одна деталь в двух таблицах
    ((("ter", {"terArticle": "REEL-1", "terArticleBag": "BAG-7"}), ("ter", {"terArticle": "REEL-2", "Артикул контакта (BAG)": "BAG 7"})), "«BAG 7» (Терминалы) и «BAG-7» (Терминалы)"),
    ((("ter", {"terArticle": "REEL-1", "terArticleBag": "39000039"}), ("ter", {"terArticle": "39-00-0039"})), "«39-00-0039» (Терминалы) и «39000039» (Терминалы)"),
])
def test_two_live_rows_of_one_part_stop_it_with_both_named_and_nothing_written(database, rows, named):
    _plant(database, *rows, ("ter", {"terArticle": "DUPLICATE-9"}), ("ter", {"terArticle": "DUPLICATE 9"}), archived=(3,))
    same = _with_engine(database, evidence)
    with pytest.raises(RuntimeError, match="0276: у одной детали несколько действующих строк") as stopped:
        command.upgrade(_config(database), AFTER)
    assert named in str(stopped.value) and "DUPLICATE" not in str(stopped.value) and "в архив" in str(stopped.value)
    assert _with_engine(database, evidence) == same
    assert _with_engine(database, lambda engine: TABLE in inspect(engine).get_table_names()) is False


def test_downgrade_drops_the_table_and_the_next_upgrade_fills_it_the_same(database):
    _plant(database, *ROWS, archived=(0,))
    same = _with_engine(database, evidence)
    command.upgrade(_config(database), AFTER)
    keys = _keys(database)
    command.downgrade(_config(database), BEFORE)
    assert _with_engine(database, evidence) == same
    command.upgrade(_config(database), AFTER)
    assert _keys(database) == keys


def test_the_integrity_check_counts_the_rows_whose_keys_are_not_their_own(database):
    """Снимок `app.db_integrity` до и после обновления: ключи, разошедшиеся с артикулами, и ключи без строки — «стало хуже» с именем; пара «в архиве + действует» —
    только сведения. До 0276 таблицы нет — и счёта нет."""
    ids = _plant(database, *ROWS, archived=(0,))
    assert "terminal_keys_mismatch" not in _with_engine(database, take_snapshot)["counts"]
    command.upgrade(_config(database), AFTER)
    good = _with_engine(database, take_snapshot)
    assert good["counts"]["terminal_keys_mismatch"] == 0 and "terminal_keys_mismatch" not in good["details"]
    assert good["details"]["terminal_archived_pairs"] == [{"archived": "43030-0001", "other": "430300001", "other_is_live": True}]
    assert "terminal_archived_pairs" not in good["counts"]

    def past_the_application(engine):
        with engine.begin() as connection:
            connection.execute(text("UPDATE lug_records SET fields = :fields WHERE id = :id"), {"id": ids[2].hex, "fields": json.dumps({"terArticle": "ДРУГОЙ-1"})})
            connection.execute(text("DELETE FROM terminal_records WHERE id = :id"), {"id": ids[3].hex})
            connection.execute(text(f"UPDATE {TABLE} SET live = 1 WHERE record_id = :id"), {"id": ids[6].hex})  # как и было: не расхождение
    _with_engine(database, past_the_application)
    bad = _with_engine(database, take_snapshot)
    assert bad["counts"]["terminal_keys_mismatch"] == 2
    assert sorted(item["article"] for item in bad["details"]["terminal_keys_mismatch"]) == sorted(["ДРУГОЙ-1", f"строки нет: {ids[3]}"])
    json.dumps(bad, ensure_ascii=False)  # снимок пишется в файл
    assert [line for line in compare(good, bad) if "Стало хуже" in line] == [
        "Стало хуже — терминалы и наконечники, чьи ключи детали не равны ключам их артикулов, и ключи без строки: было 0, стало 2."]


def test_the_index_refuses_whoever_writes_past_the_application(database):
    from sqlalchemy.exc import IntegrityError
    one, two = _plant(database, ("ter", {"terArticle": "PAST-1"}), ("lug", {"terArticle": "PAST-2"}))
    command.upgrade(_config(database), AFTER)

    def write(engine):
        put = lambda record_id, key, live: text(f"INSERT INTO {TABLE} (record_id, key, live) VALUES ('{record_id.hex}', '{key}', {live})")  # noqa: E731
        for statement in (put(two, "past1", 1), text(f"UPDATE {TABLE} SET key = 'past1' WHERE record_id = '{two.hex}'"), put(two, "x1", 1), put(two, "y" * 201, 1)):
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(statement)
        with engine.begin() as connection:
            connection.execute(put(two, "past1", 0))  # an archived row may share the part of a live one
    _with_engine(database, write)
    assert _keys(database)[one] == {"past1": True}


def test_the_migrated_schema_is_the_models_schema(database, tmp_path):
    command.upgrade(_config(database), AFTER)
    fresh = tmp_path / "models.db"
    _with_engine(fresh, create_schema)

    def shape(engine):
        inspector = inspect(engine)
        with engine.connect() as connection:
            indexes = sorted(" ".join(sql.split()) for sql in connection.scalars(text(f"SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = '{TABLE}' AND sql IS NOT NULL")))
        return {
            "columns": [(column["name"], str(column["type"]), column["nullable"], column["primary_key"]) for column in inspector.get_columns(TABLE)],
            "keys": [(key["name"], key["constrained_columns"], key["referred_table"], key["referred_columns"], key["options"].get("ondelete")) for key in inspector.get_foreign_keys(TABLE)],
            "checks": [(item["name"], " ".join(item["sqltext"].split())) for item in inspector.get_check_constraints(TABLE)], "indexes": indexes}
    migrated = _with_engine(database, shape)
    assert migrated == _with_engine(fresh, shape)
    assert [sql for sql in migrated["indexes"] if "UNIQUE" in sql and sql.endswith("WHERE live")]
