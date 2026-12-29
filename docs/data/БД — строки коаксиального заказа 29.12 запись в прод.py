"""Запись в прод 29.12.2026 — три новые строки справочников для коаксиального заказа («БД — строки коаксиального заказа 29.12.csv» рядом):
разъём AMK12D-1M4Z5-Z на кабель RTK 031 → БД.КОАКС, гофротрубка 4P913B → «Оболочки», кабельный ввод 60885 → БД.МАТ.

  python "<этот файл>"                                                        # пробный прогон, ничего не пишет
  python "<этот файл>" --apply --rollback-out /app/data/import/rb-….json      # запись
  python "<этот файл>" --rollback /app/data/import/rb-….json [--apply]        # откат: удалить эти строки, если они никому не нужны (без --apply — пробный)

Только создание, по естественному ключу: БД.КОАКС — артикул × провод, материалы — «Наименование». Строка с этим ключом уже есть: те же
значения — «уже так», другие — отказ всей записи (код 2), ничего не перезаписывается. Та же деталь в другом написании — тоже отказ: материал с
этим артикулом под другим названием, разъём без последней буквы кода или с другой («AMK12D-1M4Z5», «…-Y»), с другим тире или русской буквой. Пишется загрузкой приложения (`references.importers.import_rows`), три строки одной транзакцией; каждая ячейка — в журнал с документом
и страницей. Строки CSV «технологу» — пустые ячейки: в базу не пишутся, печатаются списком.

Пробный прогон дополнительно, только чтением: сколько выданных ЭТК меняют сами новые строки (не все ревизии, которые выйдут после записи: её запрос
проверяет все карты и выпускает и накопленное раньше — см. пояснение рядом) и что не заполнено в имеющихся строках этого заказа (лента Temflex 1300,
трубка ТУТ(HF) 4/2 прозрачная, кабель RTK 031)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

from app.modules.references.application import archived_record_reasons, delete_record
from app.modules.references.domain import CABLE_TABS, MATERIAL_TABS, ReferenceValidationError, TechOperationTab, cable_key
from app.modules.references.importers import import_rows
from app.modules.references.technology import one_spelling
from app.modules.techcards import etk_derive
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.bulk_import import ImportRowIn
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
from app.workflows.reference_usage import every_place
from app.workflows.techcard_build import load_refs

CSV = Path(__file__).with_name("БД — строки коаксиального заказа 29.12.csv")
AUTHOR = "Строки коаксиального заказа 29.12.2026 — по документам изготовителей"
AGGREGATE = UUID("00000000-0000-0000-0000-000000000010")  # журнал справочников (`references.application._audit`)
CREATE, OPEN = "создать", "технологу"
KEYS = {"coax": ("coaxArticle", "coaxWire"), "cov": ("Наименование",), "mat": ("Наименование",)}
TABS = {"coax": (TechOperationTab.COAX,), "cov": MATERIAL_TABS, "mat": MATERIAL_TABS}
DECISION = "решение агента — проверить"  # the «документ» of a cell no document gives: it needs no link
# The same part under another name or spelling, in the texts of a row as `spelled` reads them: the connector with any code letter or none, the tube with
# the Cyrillic «Р» / «В» of a shop card (an article wholly in Cyrillic is not made Latin).
ARTICLES = {"coax": re.compile(r"(?<![0-9a-z])amk12d-?1m4z5(?:-?[a-z])?(?![0-9a-zа-я])"), "cov": re.compile(r"(?<![0-9a-zа-я])4[pр]913[bв](?![0-9a-zа-я])"),
            "mat": re.compile(r"(?<!\d)60885(?!\d)")}
TEXTS = ("Наименование", "Серия", "Артикул", "coaxArticle", "Артикул разъёма", "Артикул поставщика")
# What else the other modules may call a material by: the row itself has no «Артикул», `every_place` is given one.
CALLED = {"cov": "4P913B; 4P913В; 4Р913В", "mat": "60885; PGM 21 (13-18 мм); PG-M-21"}


class Refused(ValueError):
    """Состояние базы не то, что ожидалось: ничего не пишется."""


class SharedUnitOfWork(SqlAlchemyInstrumentReferencesUnitOfWork):
    """Unit of work приложения на одной общей сессии: команды «коммитят» только flush, итог решает `main`."""

    def __init__(self, session):
        super().__init__(lambda: session)

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None

    def commit(self) -> None:
        self.session.flush()


def folded(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def spelled(text: object) -> str:
    """As the key of a terminal reads an article: any dash is «-», a Cyrillic look-alike beside a Latin letter is Latin; case and spaces dropped."""
    return re.sub(r"\s+", "", one_spelling(text)).casefold()


def read_rows(path: Path = CSV) -> tuple[list[dict], list[dict]]:
    """→ (строки к созданию: {tab, key, fields, sources}, пустые ячейки «технологу»). Значение без документа и ссылки — отказ."""
    rows: dict[tuple[str, str], dict] = {}
    left = []
    with path.open(encoding="utf-8", newline="") as handle:
        for line in csv.DictReader(handle):
            if line["действие"] == OPEN:
                if line["значение"]:
                    raise Refused(f"{line['ключ']} · {line['поле']}: ячейка «технологу» со значением")
                left.append(line)
                continue
            if line["действие"] != CREATE or not (line["значение"].strip() and line["документ"].strip()) \
                    or line["документ"] != DECISION and not line["ссылка"].startswith("https://"):
                raise Refused(f"{line['ключ']} · {line['поле']}: нужны действие «{CREATE}», значение, документ и ссылка на него")
            row = rows.setdefault((line["таблица"], line["ключ"]), {"tab": line["таблица"], "key": line["ключ"], "fields": {}, "sources": {}})
            if line["поле"] in row["fields"]:
                raise Refused(f"{line['ключ']} · {line['поле']}: поле названо дважды")
            row["fields"][line["поле"]] = line["значение"]
            row["sources"][line["поле"]] = DECISION if line["документ"] == DECISION else f"{line['документ']}, с. {line['страница']}; {line['ссылка']}"
    return list(rows.values()), left


def natural_key(tab: str, fields) -> tuple[str, ...]:
    values = [fields.get(name) for name in KEYS[tab]]
    return (folded(values[0]), cable_key(str(values[1] or ""))) if tab == "coax" else (folded(values[0]),)


def find(uow, row: dict):
    """Строка базы по естественному ключу; None — нет. Архивная или та же деталь под другим названием — отказ."""
    tab, wanted = row["tab"], natural_key(row["tab"], row["fields"])
    records = uow.tech_operations.list(tab=TABS[tab], query="", limit=100_000)
    found = [record for record in records if natural_key(tab, record.fields) == wanted]
    if len(found) > 1:
        raise Refused(f"{row['key']}: таких строк в базе {len(found)}")
    # each cell on its own: a name is read word by word, for its spaces divide the article from the rest
    texts = lambda record: [part for name in TEXTS for cell in [str(record.fields.get(name) or "")] for part in (spelled(cell), *map(spelled, re.split(r"[\s;,()/]+", cell)))]  # noqa: E731
    other = next((record for record in records if record not in found and any(ARTICLES[tab].search(text) for text in texts(record))), None)
    if other:
        raise Refused(f"{row['key']}: деталь уже есть под другим названием или написанием — «{other.display_text}»")
    if not found:
        return None
    if found[0].id in archived_record_reasons(uow):
        raise Refused(f"{row['key']}: строка в архиве — верните её, вторую не создаю")
    if found[0].tab.value != tab:
        raise Refused(f"{row['key']}: строка стоит в другой таблице — «{found[0].tab.value}»")
    return found[0]


def create(rows: list[dict], uow, *, who: Actor, now) -> dict:
    out: dict = {"новых": [], "изменено": [], "уже так": [], "lines": [], "rollback": []}
    missing = []
    for row in rows:  # everything is compared before the first write
        record = find(uow, row)
        if record is None:
            missing.append(row)
            continue
        other = [f"{name} «{record.fields.get(name) or ''}» вместо «{value}»" for name, value in row["fields"].items()
                 if str(record.fields.get(name) or "").strip() != value]
        if other:
            raise Refused(f"{row['key']}: строка уже есть с другими данными, не перезаписываю: " + "; ".join(other))
        out["уже так"].append(row["key"])
    for row in missing:
        report = import_rows(row["tab"], uow, [ImportRowIn(fields=row["fields"])], who, now, dry_run=False, limiter=None)
        if report.refused:
            raise Refused(f"{row['key']}: загрузка приложения отказала — {report.refused[0].reason}")
        if len(report.created) != 1 or report.updated:
            raise Refused(f"{row['key']}: строка появилась, пока шла запись")
        after = find(uow, row)
        wrong = [name for name, value in row["fields"].items() if after is None or str(after.fields.get(name) or "").strip() != value]
        if wrong:
            raise Refused(f"{row['key']}: после записи не те значения — {', '.join(wrong)}")
        for name, value in row["fields"].items():
            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=AGGREGATE, event_type="references.tech_record_value_corrected", actor=who, occurred_at=now,
                                     details={"record_id": str(after.id), "tab": row["tab"], "article": row["key"], "field": name, "old": "", "new": value,
                                              "reason": row["sources"][name]}))
            out["lines"].append(f"{row['key']} · {name}: «{value}»")
        out["новых"].append(row["key"])
        out["rollback"].append({"tab": row["tab"], "key": row["key"], "record_id": str(after.id), "fields": dict(after.fields)})
    return out


def places(record, uow) -> list[str]:
    """Где строку уже назвали («Где используется», до конца): по артикулу и по названию. Материалу подставлен артикул: своей ячейки у него нет."""
    called = CALLED.get(record.tab.value)
    return every_place(replace(record, fields={**record.fields, "Артикул": called}) if called else record, uow)


def roll_back(data: dict, uow, *, who: Actor, now) -> dict:
    """Удалить строки этой записи, если их после неё не правили и никто их не назвал: партия, набор КБ, ЭТК — отказ с местом (`RecordInUseError`)."""
    if data.get("author") != AUTHOR:
        raise Refused("Файл отката не от этой записи")
    out: dict = {"удалено": [], "уже нет": []}
    todo = []
    for item in data["rows"]:
        record = uow.tech_operations.get(UUID(item["record_id"]))
        if record is None:
            out["уже нет"].append(item["key"])
        elif dict(record.fields) != item["fields"]:
            raise Refused(f"{item['key']}: строку правили после записи — откат отменён")
        else:
            todo.append((item, record))
    for item, record in todo:
        delete_record(record.id, who, now, uow, "откат строк коаксиального заказа 29.12.2026", places=places)
        out["удалено"].append(item["key"])
    return out


def print_revisions(sessions, refs_after, now) -> None:
    """Сколько выданных ЭТК меняют сами новые строки: разница сборки на справочниках как есть и с ними. Не считается то, что накопилось раньше, — обновление
    после записи проверяет все карты и выпустит и его, — и не считаются черновики."""
    refs_before = load_refs(lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions))
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        metadata = uow.operation_cards.metadata()
        templates = tuple(uow.operation_cards.list())
        cards = [(card, tuple(uow.techcards.sketches(card.id))) for card in uow.techcards.list()
                 if card.inputs and card.document is not None and card.status is TechcardStatus.ISSUED]
    if metadata is None:
        print("ЭТК: библиотека операционных карт не загружена — ревизии не посчитаны")
        return
    contexts = [etk_refresh.Context(
        refs=refs, templates=templates, commit=str(metadata.get("source_commit") or ""), snapshot=dict(refs.snapshot) if refs.snapshot is not None else None,
        builder=etk_derive.builder_hash(), reason=etk_refresh.REASON_REFERENCE, now=now) for refs in (refs_before, refs_after)]
    touched = []
    for card, sketches in cards:
        (before, _, was), (after, _, will) = (etk_refresh.evaluate(card, ctx, saved_sketches=sketches) for ctx in contexts)
        if etk_derive.document_diff(etk_refresh.without_identity((before or card).document), etk_refresh.without_identity((after or card).document),
                                    norm_loss=etk_refresh.norm_loss_db) or was.conflicts != will.conflicts:
            touched.append(will.label)
    print(f"ЭТК: сами новые строки меняют выданных карт — {len(touched)} из {len(cards)}" + (f": {', '.join(sorted(touched))}" if touched else ""))
    print("    не считано: накопленное раньше и черновики — это покажет etk_refresh --all --dry-run")


def print_existing(uow) -> None:
    """Имеющиеся строки заказа: что стоит в проверяемых ячейках. Только чтение."""
    def shown(title: str, records, names: tuple[str, ...]) -> None:
        print(f"{title}: строк {len(records)}")
        for record in records:
            empty = [name for name in names if not str(record.fields.get(name) or "").strip()]
            print(f"    «{record.display_text}» [{record.tab.value}]: " + "; ".join(f"{name} «{record.fields[name]}»" for name in names if name not in empty)
                  + (f"; ПУСТО: {', '.join(empty)}" if empty else ""))
    materials = uow.tech_operations.list(tab=MATERIAL_TABS, query="", limit=100_000)
    name = lambda record: folded(record.fields.get("Наименование"))  # noqa: E731
    print("Имеющиеся строки заказа (только чтение):")
    shown("  лента Temflex 1300", [r for r in materials if "temflex 1300" in f"{name(r)} {folded(r.fields.get('Серия'))}"],
          ("Производитель", "Размер до, мм", "Темп. от, °C", "Темп. до, °C", "Поставщик"))
    shown("  трубка ТУТ(HF) 4/2 прозрачная", [r for r in materials if re.search(r"hf.*(?<!\d)4/2(?!\d).*прозрач", name(r))],
          ("Производитель", "Серия", "Размер до, мм", "Размер после, мм", "Темп. от, °C", "Темп. до, °C", "Температура усадки от, °C", "Температура усадки до, °C"))
    cable = cable_key("RTK 031")
    shown("  кабель RTK 031", [r for r in uow.tech_operations.list(tab=CABLE_TABS, query="", limit=100_000) if cable_key(str(r.fields.get("Марка") or "")) == cable],
          ("Производители", "Наружный диаметр, мм", "Волновое сопротивление, Ом", "Темп. от, °C", "Темп. до, °C", "Поставщик"))
    shown("  диаметры RTK 031", [r for r in uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=100_000)
                                 if cable_key(str(r.fields.get("Кабель") or "")) == cable], ("D1", "D2", "D3"))


def kept_outside(path: Path) -> bool:
    """The file survives the container: outside one, or under a mounted folder (not /tmp)."""
    if not Path("/.dockerenv").exists():
        return True
    folders = [folder for folder in path.resolve().parents if folder != Path("/")]
    return any(os.path.ismount(folder) for folder in folders) and Path("/tmp") not in folders


def main(argv: list[str]) -> int:
    from sqlalchemy.orm import Session, sessionmaker

    from app.database import build_engine  # its import also registers the ЭТК refresh request of a reference write
    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description="Строки коаксиального заказа 29.12.2026")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback-out", type=Path)
    parser.add_argument("--rollback", type=Path)
    args = parser.parse_args(argv)
    if args.apply and not args.rollback and not args.rollback_out:
        print("для --apply нужен --rollback-out <файл> — ничего не записано")
        return 2
    if args.rollback_out and (args.rollback_out.exists() or not kept_outside(args.rollback_out)):
        print(f"{args.rollback_out}: нужен новый файл на диске сервера (/app/data/import/…) — ничего не записано")
        return 2
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    session = sessions()
    uow = SharedUnitOfWork(session)
    uow.__enter__()
    now, who = moscow_now(), Actor(id=UUID(int=0), name=AUTHOR, department="System")
    wrote: Path | None = None
    try:
        rows, left = ([], []) if args.rollback else read_rows()
        result = roll_back(json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=who, now=now) if args.rollback \
            else create(rows, uow, who=who, now=now)
        session.flush()
        saved = result.pop("rollback", None)
        for line in result.pop("lines", ()):
            print("  " + line)
        for name, keys in result.items():
            print(f"{name}: {len(keys)}" + (f" — {'; '.join(keys)}" if keys else ""))
        for line in left:
            print(f"пусто, технологу: {line['ключ']} · {line['поле']} — {line['примечание']}")
        if not args.apply:
            refs_after = None if args.rollback else load_refs(lambda: SharedUnitOfWork(session))
            session.rollback()
            print("пробный прогон — ничего не записано")
            if refs_after is not None:
                print_revisions(sessions, refs_after, now)
                print_existing(uow)
                session.rollback()
            return 0
        if saved:
            args.rollback_out.write_text(json.dumps({"author": AUTHOR, "rows": saved}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            wrote = args.rollback_out
        session.commit()
        print(f"ЗАПИСАНО; файл отката: {wrote}" if wrote else "ЗАПИСАНО" if result.get("удалено") else "писать нечего — ничего не записано")
        return 0
    except Exception as error:  # отказ скрипта или команды приложения
        session.rollback()
        if wrote:  # nothing was committed: a rollback file of nothing must not stay
            wrote.unlink(missing_ok=True)
        print(f"ОТКАЗ: {error if isinstance(error, (Refused, ReferenceValidationError)) else f'{type(error).__name__}: {error}'}\nничего не записано")
        return 2
    finally:
        session.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
