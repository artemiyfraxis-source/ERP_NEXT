"""Миграция 0286 («один терминал — один ключ при любом тире и русской букве», REF-W06): `terminal_article_keys` заполнена заново по правилу приложения, строки
справочников не тронуты; две действующие строки, ставшие одной деталью, останавливают её с названиями и без следа в базе; архивные ей не мешают; откат
возвращает ключи 0276, повторный ход — ключи 0286. Замороженная копия ключа — та же функция, что в приложении сегодня: разошлись — нужна новая миграция,
которая заполнит таблицу заново. На PostgreSQL — то же, если задан ERP_TEST_POSTGRES_URL. Артикулы выдуманы."""

from __future__ import annotations

import json
import os
from pathlib import Path
import random
import re
import shutil
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import app.main  # noqa: F401 — вся схема моделей
from app.db_integrity import compare, take_snapshot
from app.modules.references.infrastructure import TerminalArticleKeyRow, terminal_key_drift
from app.modules.references.technology import TerminalRecord, part_keys
from tests.migrations.seed_any_revision import seed
from tests.references.one_wire_norms import other_sign
from tests.shared.test_article_fraction import ARTICLES, _random_articles

AFTER, TABLE = "0286_terminal_keys_folded", "terminal_article_keys"
DASHES, CYRILLIC, LATIN = "‐‑‒–—―−", "АВЕКМНОРСТХУавекмнорстху", "ABEKMHOPCTXYabekmhopctxy"


def _config(url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    return config


SCRIPTS = ScriptDirectory.from_config(_config("sqlite://"))
REVISION = SCRIPTS.get_revision(AFTER)
MIGRATION, BEFORE = REVISION.module, REVISION.down_revision


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def seeded(request, tmp_path_factory):
    """→ make(): the address of a fresh copy of one database at the previous revision, a few rows in every table."""
    names, admin = [], None
    if request.param == "sqlite":
        folder = tmp_path_factory.mktemp("terminals-0286")
        address = lambda name: f"sqlite+pysqlite:///{(folder / name).as_posix()}"  # noqa: E731
        copy = lambda name: shutil.copyfile(folder / "seeded", folder / name)  # noqa: E731
        first = "seeded"
    else:
        raw = os.environ.get("ERP_TEST_POSTGRES_URL")
        if raw is None:
            pytest.skip("ERP_TEST_POSTGRES_URL is not set (0286 not verified on PostgreSQL)")
        root = make_url(raw).set(drivername="postgresql+psycopg")
        if root.host not in {"localhost", "127.0.0.1", "::1"} or root.database != "erp_stock_test":
            pytest.fail("ERP_TEST_POSTGRES_URL requires PostgreSQL on loopback, database erp_stock_test", pytrace=False)
        admin = create_engine(root, isolation_level="AUTOCOMMIT", poolclass=NullPool)

        def run(sql: str) -> None:
            with admin.connect() as connection:
                connection.execute(text(sql))
        first = f"erp_0286_{uuid4().hex[:12]}"
        address = lambda name: root.set(database=name).render_as_string(hide_password=False)  # noqa: E731
        copy = lambda name: run(f"CREATE DATABASE {name} TEMPLATE {first}")  # noqa: E731
        names.append(first)
        run(f"CREATE DATABASE {first}")

    def make() -> str:
        names.append(name := f"erp_0286_{uuid4().hex[:12]}")
        copy(name)
        return address(name)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.delenv("ERP_DATABASE_URL", raising=False)
            command.upgrade(_config(address(first)), BEFORE)
        engine = create_engine(address(first), poolclass=NullPool)
        inserted = seed(engine)
        assert inserted.get("terminal_records") and inserted.get("lug_records") and inserted.get(TABLE)
        engine.dispose()
        yield make
    finally:
        if admin is not None:
            for name in names:
                run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            admin.dispose()


@pytest.fixture
def base(seeded, monkeypatch):
    """(alembic config, engine) of a database at the previous revision."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = seeded()
    engine = create_engine(url, poolclass=NullPool)
    yield _config(url), engine
    engine.dispose()


def _plant(engine, *rows: tuple[str, dict], archived: tuple[int, ...] = (), part_keys_of=MIGRATION._part_keys_0276) -> list[UUID]:
    """(таблица, поля) → строки справочника с ключами 0276, как их держит прежняя ревизия; `archived` — какие из них в архиве."""
    ids = [uuid4() for _row in rows]
    of = str if engine.dialect.name == "postgresql" else lambda record_id: record_id.hex
    with engine.begin() as connection:
        for place, (record_id, (tab, fields)) in enumerate(zip(ids, rows)):
            connection.execute(text("INSERT INTO reference_records (id, tab) VALUES (:id, :tab)"), {"id": of(record_id), "tab": tab})
            connection.execute(text(
                f"INSERT INTO {'lug_records' if tab == 'lug' else 'terminal_records'} (id, tab, display_text, normalized_search, source_sheet, sort_key, fields)"
                " VALUES (:id, :tab, 'x', 'x', '', 'x', :fields)"), {"id": of(record_id), "tab": tab, "fields": json.dumps(fields, ensure_ascii=False)})
            for key in {key for article in MIGRATION._articles(fields) for key in part_keys_of(article)}:
                connection.execute(text(f"INSERT INTO {TABLE} (record_id, key, live) VALUES (:id, :key, :live)"), {"id": of(record_id), "key": key, "live": place not in archived})
            if place in archived:
                connection.execute(text("INSERT INTO reference_entries (id, kind, key, normalized_key, value, position) VALUES (:id, 'record_archive', :key, :key, 'дубль', 0)"),
                                   {"id": of(uuid4()), "key": str(record_id)})
    return ids


def _keys(engine) -> dict[UUID, dict[str, bool]]:
    found: dict[UUID, dict[str, bool]] = {}
    with Session(engine) as session:
        for row in session.scalars(select(TerminalArticleKeyRow)):
            found.setdefault(row.record_id, {})[row.key] = row.live
    return found


def _stored(engine) -> dict[str, list]:
    """Every row of the tables the migration reads or writes, and the revision."""
    with engine.connect() as connection:
        return {name: sorted(map(repr, connection.execute(text(f"SELECT * FROM {name}"))))
                for name in ("terminal_records", "lug_records", "reference_records", "reference_entries", TABLE, "alembic_version")}


def _drift(engine) -> list:
    with Session(engine) as session:
        return terminal_key_drift(session)


ROWS = (
    ("ter", {"terArticle": "QTX–001T–P0.5"}),  # другое тире
    ("ter", {"terArticle": "QСН-7", "terArticleBag": "QСН−8"}),  # русские «С» и «Н», в BAG ещё и минус
    ("ter", {"terArticle": "QCH-7"}),  # архивная: теперь рядом с действующей
    ("lug", {"terArticle": "НВИ 2,5-4"}),
    ("lug", {"terArticle": "ТМ-55"}),
    ("ter", {"terArticle": "QRS-20", "Артикул контакта (BAG)": "QRS-20Б"}),  # строка старше ключей карточки: BAG — только в колонке листа
    ("ter", {"terArticle": "X1"}),
    ("ter", {"Серия": "XH"}),
)
FOLDED = [{"qtx001tp0щжщ5": True}, {"qch7": True, "qch8": True}, {"qch7": False}, {"нви2щжжщ5жщж4": True, "нви2щжщ5жщж4": True}, {"тм55": True},
          {"qrs20": True, "qrs20б": True}, None, None]
AS_WRITTEN = [{"qtx–001t–p0щжщ5": True}, {"qсн7": True, "qсн−8": True}, *FOLDED[2:]]


def test_the_frozen_key_is_todays_key_of_the_application():
    spellings = [*ARTICLES, *filter(None, map(other_sign, ARTICLES)), *_random_articles(20_000)]
    spellings += [spelling.replace(".", " . ") for spelling in spellings] + [spelling.replace(",", ", ") for spelling in spellings]
    spellings += ["", " ", "X1", "т" * 300, "ABC 100,5", "ABC 1005", "НВИ .5-4", "НВИ ,5-4", "(Male),22-26AWG", "12.10.2026", "———", f"Q{'т' * 300}"]
    rng = random.Random(286)
    other = {**{letter: twin for one, two in ((CYRILLIC, LATIN), (LATIN, CYRILLIC)) for letter, twin in zip(one, two)}}

    def retyped(article: str) -> str:
        return "".join(rng.choice(DASHES) if letter == "-" and rng.random() < 0.5 else other[letter] if letter in other and rng.random() < 0.3 else letter for letter in article)
    spellings += [retyped(spelling) for spelling in spellings]
    assert [spelling for spelling in spellings if MIGRATION._part_keys(spelling) != part_keys(spelling)] == []
    before = SCRIPTS.get_revision("0276_terminal_article_keys").module
    assert [spelling for spelling in spellings if MIGRATION._part_keys_0276(spelling) != before._part_keys(spelling)] == []  # what the downgrade writes
    for fields in (*(row for _tab, row in ROWS), {"terArticle": " A-1 ", "terArticleBag": " B-1 "}, {"terArticle": "A-1", "terArticleBag": "", "Bag": "B-1"},
                   {"Артикул  контакта\n(REEL)": "нет ключа"}, {"terArticle": "A-1", "Артикул для заказа (BAG)": "B-1"}, {"terArticle": "A-1", "Артикул (BAG)": "B-1", "bag": "C-1"},
                   {"terArticle": None, "bag": None}, {}):
        record = TerminalRecord.from_fields(fields)
        assert MIGRATION._articles(fields) == [article.strip() for article in (record.article or "", record.article_bag) if article.strip()], fields


def test_the_keys_are_filled_anew_the_rows_stay_and_the_way_back_and_again_gives_the_same(base, capsys):
    config, engine = base
    ids = _plant(engine, *ROWS, archived=(2,))
    was, before = _stored(engine), take_snapshot(engine)
    assert before["counts"]["terminal_keys_mismatch"] == 2 and [_keys(engine).get(record_id) for record_id in ids] == AS_WRITTEN
    command.upgrade(config, AFTER)
    after = take_snapshot(engine)
    assert [line for line in compare(before, after) if "а последняя миграция" not in line] == []
    assert after["tables"] == before["tables"] and after["counts"]["terminal_keys_mismatch"] == 0 and _drift(engine) == []
    assert after["details"]["terminal_archived_pairs"] == [{"archived": "QCH-7", "other": "QСН-7", "other_is_live": True}]
    keys, now = _keys(engine), _stored(engine)
    assert [keys.get(record_id) for record_id in ids] == FOLDED
    assert {name for name in was if was[name] != now[name]} == {TABLE, "alembic_version"}
    total = sum(map(len, keys.values()))
    said = capsys.readouterr().out
    assert f"0286: ключей было {total}, стало {total} (" in said and "строк с другими ключами: 2; архивных строк рядом с действующей под одним ключом: 1\n" in said

    command.downgrade(config, BEFORE)
    assert _stored(engine) == was  # the keys of 0276 to the last one
    command.upgrade(config, AFTER)
    assert _stored(engine) == now


def test_a_base_without_such_articles_is_left_as_it_was(base):
    config, engine = base
    _plant(engine, *ROWS[3:])
    was = _stored(engine)
    command.upgrade(config, AFTER)
    now = _stored(engine)
    assert {name for name in was if was[name] != now[name]} == {"alembic_version"} and _drift(engine) == []


@pytest.mark.parametrize(("rows", "named"), [
    ((("ter", {"terArticle": "QTX-001T-P0.5"}), ("ter", {"terArticle": "QTX–001T–P0,5"})), "«QTX-001T-P0.5» (Терминалы) и «QTX–001T–P0,5» (Терминалы; тире не дефис)"),
    ((("lug", {"terArticle": "QCH-7"}), ("lug", {"terArticle": "QСН-7"})), "«QCH-7» (Наконечники) и «QСН-7» (Наконечники; русские буквы «СН»)"),
    ((("ter", {"terArticle": "QCH-7"}), ("lug", {"terArticle": "QСН—7"})), "«QCH-7» (Терминалы) и «QСН—7» (Наконечники; тире не дефис, русские буквы «СН»)"),  # в двух таблицах
    ((("ter", {"terArticle": "REEL-1", "terArticleBag": "QMM-7"}), ("ter", {"terArticle": "REEL-2", "Артикул контакта (BAG)": "QMM‑7"})),
     "«QMM-7» (Терминалы) и «QMM‑7» (Терминалы; тире не дефис)"),
])
def test_two_live_rows_of_one_part_stop_it_with_both_named_and_nothing_written(base, rows, named):
    config, engine = base
    _plant(engine, *rows, ("ter", {"terArticle": "QZZ–9"}), ("ter", {"terArticle": "QZZ-9"}), archived=(3,))
    was = _stored(engine)
    with pytest.raises(RuntimeError, match="0286: у одной детали несколько действующих строк") as stopped:
        command.upgrade(config, AFTER)
    assert named in str(stopped.value) and "QZZ" not in str(stopped.value) and "в архив" in str(stopped.value) and "ничего не изменено" in str(stopped.value)
    assert _stored(engine) == was


def test_ten_pairs_are_named_and_the_rest_counted(base):
    config, engine = base
    _plant(engine, *(("ter", {"terArticle": f"QPR{dash}{number}"}) for number in range(10, 23) for dash in "-–"))
    with pytest.raises(RuntimeError) as stopped:
        command.upgrade(config, AFTER)
    assert str(stopped.value).count(" и «QPR") == 10 and " и ещё 3. " in str(stopped.value)


@pytest.mark.parametrize(("rows", "archived", "named"), [
    ((("ter", {"terArticle": "QMM-3", "terArticleBag": "QMM—3"}),), (), "«QMM-3» (Терминалы): REEL и BAG «QMM—3» — один артикул"),
    ((("lug", {"terArticle": "QСМ-3", "Артикул контакта (BAG)": "QCM-3"}),), (), "«QСМ-3» (Наконечники; русские буквы «СМ»): REEL и BAG «QCM-3» — один артикул"),
    ((("ter", {"terArticle": "Q–9"}),), (), "«Q–9» (Терминалы; тире не дефис): у «Q–9» ключ короче трёх знаков"),
    ((("ter", {"terArticle": "QMM-3", "terArticleBag": "Q–9"}),), (0,), "«QMM-3» (Терминалы, архив): у «Q–9» ключ короче трёх знаков"),
], ids=["REEL и BAG", "REEL и BAG, буквы", "короткий", "короткий BAG в архиве"])
def test_fewer_keys_than_there_are_stop_it_with_the_row_named_and_nothing_written(base, rows, archived, named):
    """The integrity check of the update would read the fall as lost rows, after the migration and with no row named: the migration says it first."""
    config, engine = base
    [one] = _plant(engine, *rows, archived=archived)
    _plant(engine, *ROWS[3:])
    was, total = _stored(engine), len(_stored(engine)[TABLE])
    with pytest.raises(RuntimeError, match="0286: строк ключей стало бы меньше") as stopped:
        command.upgrade(config, AFTER)
    said = str(stopped.value)
    assert f"({total} → {total - 1}) — {named}." in said and "НВИ" not in said and "повторите обновление; ничего не изменено" in said
    assert _stored(engine) == was
    # the cell is put right, as the application would keep its keys: the update passes, no row of keys is lost
    of = str(one) if engine.dialect.name == "postgresql" else one.hex
    with engine.begin() as connection:
        connection.execute(text(f"DELETE FROM {TABLE} WHERE record_id = :id"), {"id": of})
        connection.execute(text(f"UPDATE {'lug_records' if rows[0][0] == 'lug' else 'terminal_records'} SET fields = '{{}}' WHERE id = :id"), {"id": of})
    before = take_snapshot(engine)
    command.upgrade(config, AFTER)
    assert [line for line in compare(before, take_snapshot(engine)) if "а последняя миграция" not in line] == []


def test_keys_that_no_row_or_another_article_left_are_named_too(base):
    """A terminal deleted or renamed by SQL past the ERP: its old keys are in the count."""
    config, engine = base
    gone, renamed = _plant(engine, ("ter", {"terArticle": "QTX-1"}), ("lug", {"terArticle": "НВИ 2,5-4"}))
    of = str if engine.dialect.name == "postgresql" else lambda record_id: record_id.hex
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM terminal_records WHERE id = :id"), {"id": of(gone)})
        connection.execute(text("UPDATE lug_records SET fields = :fields WHERE id = :id"), {"id": of(renamed), "fields": json.dumps({"terArticle": "QRS-20"})})
    was = _stored(engine)
    with pytest.raises(RuntimeError) as stopped:
        command.upgrade(config, AFTER)
    assert f"— «QRS-20» (Наконечники): ключи записаны мимо ERP; ключи без строки {gone}." in str(stopped.value) and _stored(engine) == was


def test_ten_rows_of_fewer_keys_are_named_beside_the_pairs(base):
    config, engine = base
    _plant(engine, *(("ter", {"terArticle": f"QPR-{number}", "terArticleBag": f"QPR–{number}"}) for number in range(10, 22)), ("ter", {"terArticle": "QZZ-1"}), ("lug", {"terArticle": "QZZ–1"}))
    was = _stored(engine)
    with pytest.raises(RuntimeError) as stopped:
        command.upgrade(config, AFTER)
    said = str(stopped.value)
    assert said.count("— один артикул") == 10 and " и ещё 2. " in said and "«QZZ-1» (Терминалы) и «QZZ–1» (Наконечники; тире не дефис). Перенесите" in said
    assert _stored(engine) == was


def test_the_way_back_stops_at_two_rows_that_have_a_key_only_there(base):
    """«Q–9» and «Q–9/» have no key under 0286, so the base takes both; the rule of 0276 gives them one."""
    config, engine = base
    command.upgrade(config, AFTER)
    _plant(engine, ("ter", {"terArticle": "Q–9"}), ("lug", {"terArticle": "Q–9/"}), part_keys_of=MIGRATION._part_keys)
    assert _drift(engine) == []
    was = _stored(engine)
    with pytest.raises(RuntimeError, match="0286: у одной детали несколько действующих строк") as stopped:
        command.downgrade(config, BEFORE)
    assert "«Q–9» (Терминалы; тире не дефис) и «Q–9/» (Наконечники; тире не дефис)" in str(stopped.value) and "повторите откат; ничего не изменено" in str(stopped.value)
    assert _stored(engine) == was


def test_the_index_and_the_schema_are_the_ones_of_0276(base):
    config, engine = base
    one, two = _plant(engine, ("ter", {"terArticle": "QTX–1"}), ("lug", {"terArticle": "QTX–2"}))

    def shape() -> tuple:
        inspector = inspect(engine)
        return tuple(re.sub(r" at 0x\w+", "", repr(ask(TABLE))) for ask in (inspector.get_columns, inspector.get_indexes, inspector.get_check_constraints, inspector.get_foreign_keys, inspector.get_pk_constraint))
    was = shape()
    command.upgrade(config, AFTER)
    assert shape() == was and _keys(engine)[one] == {"qtx1": True}
    with pytest.raises(IntegrityError), Session(engine) as session:
        session.add(TerminalArticleKeyRow(record_id=two, key="qtx1", live=True))
        session.commit()
    assert MIGRATION.DESTRUCTIVE is False
