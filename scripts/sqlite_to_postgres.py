"""Move a whole local ERP database (SQLite, e.g. the owner's real.db) into the server's PostgreSQL.

Owner 01.10.2026: the local ERP held data that is not in Google (project 719К.2 with its ТК, hand-fixed lots,
requests), so the server starts from a copy of it instead of a fresh Google import.
    python ../scripts/sqlite_to_postgres.py --sqlite /app/data/import/real.db --source-zone <zone>          # report only
    python ../scripts/sqlite_to_postgres.py --sqlite /app/data/import/real.db --source-zone <zone> --yes    # replace data
`--source-zone` (IANA name) — the zone of the clock that wrote the SQLite file: SQLite keeps no zone, so the script can't
guess it. A base written before 22.12.2026 — the zone the ERP ran in then (Europe/Moscow); later — the shop zone
(`ERP_SHOP_TZ`, Europe/Berlin). A base that lived through the change holds both: moments before it load 1–2 h off.
The target is ERP_DATABASE_URL (PostgreSQL). Both databases must be at the same Alembic revision: upgrade the
SQLite copy first (`ERP_DATABASE_URL=sqlite:///<copy> alembic upgrade head`; deploy/move-local-db.ps1 does it).
With --yes every PostgreSQL table is emptied and refilled in ONE transaction — foreign keys are DEFERRABLE on
PostgreSQL (migrations/env.py), so table order does not matter — and the row counts are compared before COMMIT:
any difference rolls everything back. Sequences are moved past the copied ids afterwards.
A server that already has issued ЭТК or ТД is refused: they are kept five years (owner 26.10.2026). So is a server where
people have worked: its journal and the rows behind the passports are deleted by nobody (migrations 0273, 0274), this script
included. Such a server needs a new empty database.
    python ../scripts/sqlite_to_postgres.py --check                                    # may this server be replaced at all?
--check only reads and takes no lock: deploy/move-local-db.ps1 asks it while everything still runs.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Run by path: the server image has no PYTHONPATH, and `app` is not next to this file.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "backend"))

from sqlalchemy import MetaData, create_engine, func, select, text
from sqlalchemy import types as sqltypes

BATCH = 500
SKIP = {"alembic_version"}


def source_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise argparse.ArgumentTypeError(f"{name!r}: нужно имя пояса IANA, например Europe/Berlin") from error


def converter(column, zone: ZoneInfo):
    """SQLite stores booleans as 0/1, dates and JSON as text: turn them into what the PostgreSQL column takes. `zone` —
    the zone of the naive moments in the file."""
    kind = column.type
    if isinstance(kind, sqltypes.Boolean):
        return lambda v: None if v is None else bool(v)
    if isinstance(kind, sqltypes.JSON):
        return lambda v: json.loads(v) if isinstance(v, (str, bytes)) else v
    if isinstance(kind, sqltypes.DateTime):
        aware = bool(getattr(kind, "timezone", False))

        def to_datetime(v):
            if v is None or isinstance(v, datetime):
                return v
            value = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            # SQLAlchemy drops tzinfo when writing SQLite. Everything people do is stamped with the server's own clock, so
            # a naive value is the wall time of `zone`. (Import stamps were UTC; they shift by the zone's offset.)
            return value.replace(tzinfo=zone) if aware and value.tzinfo is None else value

        return to_datetime
    if isinstance(kind, sqltypes.Date):
        return lambda v: v if v is None or isinstance(v, date) else date.fromisoformat(str(v)[:10])
    if isinstance(kind, sqltypes.Time):
        return lambda v: v if v is None or isinstance(v, time) else time.fromisoformat(str(v))
    if isinstance(kind, sqltypes.Numeric) and not isinstance(kind, sqltypes.Float):
        return lambda v: v if v is None or isinstance(v, Decimal) else Decimal(str(v))
    if isinstance(kind, sqltypes.Integer):
        return lambda v: v if v is None or isinstance(v, int) else int(v)
    if isinstance(kind, (sqltypes.String, sqltypes.Uuid)):
        return lambda v: v if v is None or isinstance(v, str) else str(v)
    return lambda v: v


def refuse_to_drop_documents(conn) -> None:
    """Issued ЭТК and ТД are never emptied. What is issued — by the rule of «Удалить проект…»: a draft of either is not."""
    from app.modules.techcards.infrastructure import ProjectTechcardRow, TdIssueRow, TechcardRevisionRow, etk_issued, td_issued

    def count(row, *where) -> int:
        return conn.execute(select(func.count()).select_from(row).where(*where)).scalar_one()

    cards, revisions = count(ProjectTechcardRow, etk_issued()), count(TechcardRevisionRow)
    issues = count(TdIssueRow, td_issued())
    if cards or revisions or issues:
        raise SystemExit(f"На сервере есть документы, которые хранят 5 лет: выданных ЭТК {cards}, ревизий ЭТК {revisions}, "
                         f"выпусков ТД {issues}. Замена данных стёрла бы их — ничего не записано.")


def guarded_tables(conn) -> set[str]:
    """The tables whose TRUNCATE the base itself refuses, even when they are empty (migrations 0273 and 0274): read from its catalogue."""
    return set(conn.execute(text(
        "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "WHERE NOT t.tgisinternal AND t.tgtype & 32 <> 0 AND pg_table_is_visible(c.oid)")).scalars())  # 32 — on TRUNCATE


def refuse_to_drop_evidence(conn) -> None:
    """The journal and the evidence rows stay where they were written: a base that has them is not emptied."""
    rows = {name: conn.execute(text(f'SELECT count(*) FROM "{name}"')).scalar_one() for name in sorted(guarded_tables(conn))}
    if found := ", ".join(f"{name} {count}" for name, count in rows.items() if count):
        raise SystemExit(f"На сервере уже есть журнал действий и записи под паспортами: {found}. Их база не отдаёт: "
                         "перенос возможен только в новую пустую базу — ничего не записано.")


def referred_by(tables, names: set[str]) -> set[str]:
    """What `names` refer to, directly or through other tables: a TRUNCATE … CASCADE of any of these would reach `names`."""
    found = set(names)
    while more := {key.column.table.name for table in tables if table.name in found for key in table.foreign_keys} - found:
        found |= more
    return found - names


def quoted(table) -> str:
    return f'"{table.name}"'


def revision(rows) -> str:
    return ",".join(sorted(r[0] for r in rows))


def server_engine():
    """The target, always PostgreSQL. None — it is not, and the reason is printed."""
    url = os.environ.get("ERP_DATABASE_URL", "")
    if url.startswith("postgresql"):
        return create_engine(url)
    print(f"ERP_DATABASE_URL is not PostgreSQL: {url!r}", file=sys.stderr)
    return None


def check() -> int:
    engine = server_engine()
    if engine is None:
        return 2
    with engine.connect() as conn:
        refuse_to_drop_documents(conn)
        refuse_to_drop_evidence(conn)
    print("На сервере нет ни выданных документов, ни журнала действий — его данные можно заменить.")
    return 0


def main() -> int:
    if sys.argv[1:] == ["--check"]:
        return check()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sqlite", required=True)
    parser.add_argument("--source-zone", required=True, type=source_zone,
                        help="IANA zone of the clock that wrote the SQLite file (see above)")
    parser.add_argument("--yes", action="store_true", help="replace the PostgreSQL data (without it: report only)")
    args = parser.parse_args()

    engine = server_engine()
    if engine is None:
        return 2
    source = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
    source.text_factory = lambda b: b.decode("utf-8", errors="replace")

    with engine.connect() as conn:
        target_rev = revision(conn.execute(text("SELECT version_num FROM alembic_version")))
    source_rev = revision(source.execute("SELECT version_num FROM alembic_version"))
    if source_rev != target_rev:
        print(f"Разные версии схемы: SQLite {source_rev}, PostgreSQL {target_rev}. Сначала alembic upgrade head.",
              file=sys.stderr)
        return 2

    meta = MetaData()
    meta.reflect(engine)
    source_tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    tables = [t for t in meta.sorted_tables if t.name not in SKIP]
    missing = sorted(source_tables - {t.name for t in tables} - SKIP - {"sqlite_sequence"})
    if missing:
        print(f"!! В SQLite есть таблицы, которых нет на сервере (не переносятся): {', '.join(missing)}")

    counts = {}
    for table in tables:
        counts[table.name] = (
            source.execute(f'SELECT COUNT(*) FROM "{table.name}"').fetchone()[0] if table.name in source_tables else 0
        )
    total = sum(counts.values())
    print(f"В SQLite {total} строк в {sum(1 for c in counts.values() if c)} таблицах из {len(tables)}.")
    if not args.yes:
        for name, count in sorted(counts.items()):
            if count:
                print(f"  {name}: {count}")
        print("Это была сверка без записи. Перенести: --yes")
        return 0

    with engine.begin() as conn:
        # Held until the end: nothing is issued and nobody writes to the journal between the count and the COMMIT.
        conn.execute(text(f"LOCK TABLE {', '.join(quoted(t) for t in tables)} IN ACCESS EXCLUSIVE MODE"))
        refuse_to_drop_documents(conn)
        refuse_to_drop_evidence(conn)
        guarded = guarded_tables(conn)  # empty by now, and still no TRUNCATE may touch them
        by_row = referred_by(tables, guarded)
        conn.execute(text(f"TRUNCATE {', '.join(quoted(t) for t in tables if t.name not in guarded | by_row)} "
                          "RESTART IDENTITY CASCADE"))
        for table in reversed(tables):  # a row goes before the one it refers to
            if table.name in by_row:
                conn.execute(table.delete())
        for table in tables:
            if not counts[table.name]:
                continue
            source_cols = [r[1] for r in source.execute(f'PRAGMA table_info("{table.name}")')]
            cols = [c for c in table.columns if c.name in source_cols]
            dropped = sorted(set(source_cols) - {c.name for c in cols})
            if dropped:
                print(f"!! {table.name}: колонки только в SQLite, не переносятся: {', '.join(dropped)}")
            convert = [converter(c, args.source_zone) for c in cols]
            cursor = source.execute(f'SELECT {", ".join(chr(34) + c.name + chr(34) for c in cols)} FROM "{table.name}"')
            while rows := cursor.fetchmany(BATCH):
                conn.execute(
                    table.insert(),
                    [{c.name: f(v) for c, f, v in zip(cols, convert, row)} for row in rows],
                )
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # FK errors surface here, before the count check
        wrong = []
        for table in tables:
            got = conn.execute(select(func.count()).select_from(table)).scalar_one()
            if got != counts[table.name]:
                wrong.append(f"{table.name}: SQLite {counts[table.name]}, PostgreSQL {got}")
        if wrong:
            raise SystemExit("Расхождение, ничего не записано:\n  " + "\n  ".join(wrong))
        for table in tables:
            for column in table.columns:
                seq = conn.execute(
                    text("SELECT pg_get_serial_sequence(:t, :c)"), {"t": table.name, "c": column.name}
                ).scalar()
                if seq:
                    conn.execute(
                        text(f'SELECT setval(:s, COALESCE((SELECT MAX("{column.name}") FROM "{table.name}"), 0) + 1, false)'),
                        {"s": seq},
                    )
    print(f"Перенесено {total} строк, сверка по всем {len(tables)} таблицам совпала.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
