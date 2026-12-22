"""Read-only probe of the production-copy rehearsal «ETK end letters — one source» (plan T6, 22.12.2026).

After the lane is released NO issued techcard may change. The probe answers, for the LAST ISSUED revision of every
project techcard (`techcard_projects`, status «Выдана»: its `document` IS the last issued revision), where the card writes
which wire-end letter, so the coordinator sees what the release must leave alone:

    python /work/etk_letters_probe.py [--limit N] [--dump-docs [NAME]] [--dump-served [NAME]] [--database-url URL]
                                                                                         (PYTHONPATH=/app/backend)
    python /work/etk_letters_probe.py --compare-served A B        (two served dumps from ETK_PROBE_OUT; no database)
    python -m app.workflows.etk_letters_probe [...]      |      python -m app.workflows.etk_letters_probe --self-check

The database is `ERP_DATABASE_URL` (the same variable as `etk_refresh`) or `--database-url`. Arguments only: no stdin, no
outbox, no audit event, nothing is written to the database — every connection is read-only (PostgreSQL: `SET SESSION
CHARACTERISTICS AS TRANSACTION READ ONLY` plus a `SHOW transaction_read_only` check; SQLite: `PRAGMA query_only`), and a
connection that does not confirm it stops the run. A connection failure prints «нет соединения с базой» and the exception
CLASS only (the message names the host).

Files. The script folder may be mounted read-only: dumps go into the folder named by `ETK_PROBE_OUT` (required, outside any
repository), by bare file NAME, created new with mode 0600 — an existing file is never overwritten (O_EXCL). The names and
the folder are checked BEFORE the database is touched and the report is printed.
  --dump-docs    the STORED documents (`techcard_projects.document`), JSON lines {id, project, item, document}.
  --dump-served  the SERVED documents: what `GET /api/techcards/projects/{id}` returns for every issued card — the same
                 functions the route calls (`etk_read.card_views`: live_document, fill_generator_chain, attach_parts /
                 housings / route, served_document) over the read-only engine, JSON-encoded as FastAPI does it. JSON lines
                 {id, project, item, served, sha256, unstable} (sha256 of the canonical JSON; every card is served twice,
                 `unstable` — the two answers differ). Needs the image's application code: the `app.*` imports are lazy, so
                 the plain probe is still one file with nothing from `app.*`.
  --compare-served A B   main's dump against the candidate's: sha256 per card, for a differing card the JSON paths (first 20,
                 values cut to 80 characters); exit 1 on any difference, missing card or unstable card.

What the probe reads is the STORED document; the shop is served the card through the read-time overlay of `etk_read`, which
the builder lane changes too — so the rehearsal compares the SERVED dumps as well (sha256 and the frontend render digests).

What counts as an END letter — ANCHORED patterns only, never a bare letter («12 В», «прил. В», cable marks, «В1»-type end
keys, «КВВГ В», «Напряжение (В)», «Ток (А)» are not end letters):
  noun        «конец/конца/концы/концами…», «сторона/сторонами…», «разъём/разъёмами…», «торец…» + [«А и »] + letter; a
                lower-case letter («конец в») only before punctuation or the end (else it is the preposition «в»);
  pair        «А/Б», «А/В», «A/B», «А и В», «А, В», «А-В», «А–В»;
  parens      « (В)» / « (B)» — only in an operation / card TITLE (and not after a quantity word), or as the pair «(А) … (В)»;
  list        «А 2,5 мм, В 5 мм» (strip lengths) and «А — под …, В — под …»;
  field       a leaf holding one Cyrillic letter («side»: «В», `ends: ["А","В"]`) — a stored display value;
                a lone Latin «A»/«B» (`side`, `place`, `crimpEnds.ends`, …) is the IDENTIFIER — listed apart.
The script is read from the character: Cyrillic А/Б/В and Latin A/B. The builder's own phrase list (#1568 `etk_wording.
END_PHRASE`) is used as a cross-check on templates when the image has it; the report says which.
A fallback line counts the bare «А/Б/В» tokens in titles, names and step texts that no pattern explained (after a number
— «12 В» — they are units and skipped), with 10 examples of at most 60 characters.

Places (what the letter sits in): названия операций, названия карточек, тексты шагов, поля `side`, место метки, части
коаксиала, текст `build_config`, «операции · <поле>» (connector, result, time, fields …), «документ · <раздел>», «буква в
поле · <ключ>». Examples: project and item index only (no customer or staff names), at most 20 per category."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import ArgumentError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.pool import NullPool

ISSUED = "Выдана"
LETTERS = "АБВAB"  # Cyrillic А Б В, Latin A B
EXAMPLES = 20
UNEXPLAINED_EXAMPLES = 10
SNIPPET = 60
OUT_ENV = "ETK_PROBE_OUT"

# ── Anchored end-letter patterns ──
_NOUN = (r"(?:[Кк]он(?:ец|ц(?:а|у|ом|ы|ов|ах|ами|е))|[Сс]торон(?:а|ы|е|у|ой|ам|ами|ах)?"
         r"|[Рр]азъ[её]м(?:а|у|е|ом|ы|ов|ам|ами|ах)?|[Тт]ор(?:ец|ц(?:а|у|ом|ы|ов|ам|ами|ах)))")
_END = r"(?![\w/-])"
# A lower-case letter after a noun is a letter only before punctuation or the end («конец в», «концы а, б»): otherwise it is
# the preposition «в» («до конца в тару»).
_LOW_END = r"(?=\s*(?:[,.;:)—–]|$))"
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("noun", re.compile(r"(?<![\w-])" + _NOUN + r"\s+(?:(?P<first>[АA])\s+и\s+)?(?P<letter>[АБВAB])" + _END)),
    ("noun_low", re.compile(r"(?<![\w-])" + _NOUN + r"\s+(?P<letter>[абвab])" + _LOW_END)),
    ("pair", re.compile(r"(?<![\w/-])(?P<first>[АA])\s*/\s*(?P<letter>[БВB])" + _END)),
    ("pair_and", re.compile(r"(?<![\w/-])(?P<first>А)\s+и\s+(?P<letter>[БВ])" + _END)),
    ("pair_sep", re.compile(r"(?<![\w/-])(?P<first>А)\s*(?:,|[–—-])\s*(?P<letter>[БВ])" + _END)),
    ("paren_pair", re.compile(r"(?<=\s)\((?P<first>[АA])\)[^()]{0,80}?\((?P<letter>[БВB])\)(?!\w)")),
    ("list_mm", re.compile(r"(?<![\w-])(?P<first>А)\s+\d[\d,.]*\s*мм,\s*(?P<letter>[БВ])\s+\d")),
    ("list_dash", re.compile(r"(?<![\w-])(?P<first>А)\s+[—–]\s+[^,;\n]{1,60},\s*(?P<letter>[БВ])\s+[—–]\s")),
)
# «Operation title (В)»: the side mark of an operation / card TITLE. In other strings «(В)» / «(А)» is a unit («Напряжение (В)»,
# «Ток (А)»), so a lone parenthesised letter counts only in a title, and only after a word that is not a quantity.
TITLE_PAREN = re.compile(r"(?<=\s)\((?P<letter>[АБВAB])\)(?!\w)")
QUANTITIES = frozenset({"напряжение", "ток", "мощность", "сила", "сопротивление", "частота", "напряжения", "тока"})
TITLE_PLACES = frozenset({"названия операций", "названия карточек"})
BARE = re.compile(r"(?<![\w-])[АБВ](?![\w/-])")
IDENTIFIER_KEYS = frozenset({"side", "place"})
PLACES = (
    "названия операций", "названия карточек", "тексты шагов", "поля side", "место метки", "части коаксиала",
    "текст build_config",
)  # the named places; the rest are «операции · <поле>» (connector, result, time, fields …) and «документ · <раздел>»
SECOND_END = ("ru:В", "ru:Б", "lat:B")


def letter_key(char: str) -> str:
    char = char.upper()
    return f"lat:{char}" if char in "AB" else f"ru:{char}"


def anchored_letters(value: str, *, title: bool = False) -> dict[int, str]:
    """position of the letter in `value` → its key, for every anchored end letter (two patterns reading one letter count it
    once). `title` — `value` is an operation / card title: a lone « (В)» suffix counts there."""
    at: dict[int, str] = {}
    if not value or len(value) > 20000:
        return at
    for _name, pattern in PATTERNS:
        for match in pattern.finditer(value):
            for group in ("first", "letter"):
                if match.groupdict().get(group):
                    at.setdefault(match.start(group), letter_key(match.group(group)))
    if title:
        for match in TITLE_PAREN.finditer(value):
            words = value[:match.start()].split()
            if not (words and words[-1].casefold().strip(",.:;") in QUANTITIES):
                at.setdefault(match.start("letter"), letter_key(match.group("letter")))
    return at


def end_letters_in(value: str, *, title: bool = False) -> list[str]:
    """Every anchored end letter of one string as `ru:В` / `ru:Б` / `ru:А` / `lat:B` / `lat:A` (one per occurrence)."""
    at = anchored_letters(value, title=title)
    return [at[position] for position in sorted(at)]


def _builder_phrase() -> re.Pattern[str] | None:
    """The builder's own phrase list when the image has it (#1568 `etk_wording.END_PHRASE`), else None."""
    try:
        from app.modules.techcards import etk_wording

        pattern = getattr(etk_wording, "END_PHRASE", None)
        return pattern if isinstance(pattern, re.Pattern) else None
    except Exception:  # noqa: BLE001 — a probe never fails on a missing optional import
        return None


# ── Walking a document ──

def _leaves(value: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, (*path, str(key)))
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item, (*path, "[]"))
    elif isinstance(value, str):
        yield path, value


def place_of(path: tuple[str, ...]) -> str:
    """The place a string at `path` belongs to (see the module docstring)."""
    last = path[-1] if path else ""
    if path and path[0] == "build_config":
        return "текст build_config"
    if last == "place":
        return "место метки"
    if last == "side":
        return "поля side"
    if path[:1] == ("operations",):
        if "card" in path and "steps" in path:
            return "тексты шагов"
        if "card" in path and last in {"name", "title"} and len(path) == 4:
            return "названия карточек"
        if last in {"title", "name"} and len(path) == 3:
            return "названия операций"
        if any(item.startswith("coax") for item in path):
            return "части коаксиала"
        return f"операции · {path[2]}" if len(path) > 2 else "прочий текст операций"
    return f"документ · {path[0]}" if path else "прочее"


def _key_of(path: tuple[str, ...]) -> str:
    return next((item for item in reversed(path) if item != "[]"), "")


def _snippet(value: str, position: int) -> str:
    text_ = re.sub(r"\s+", " ", value[max(0, position - 25):position + 30]).strip()
    return text_[:SNIPPET]


class CardScan:
    """What one document says about end letters."""

    def __init__(self) -> None:
        self.by_place: dict[str, Counter[str]] = defaultdict(Counter)  # place → letter key → occurrences
        self.identifiers: Counter[str] = Counter()  # «side=A», «ends=B»: identifiers, not letters
        self.end_letters: object = None  # build_config.endLetters as stored (None — absent)
        self.has_end_letters = False
        self.operations = 0
        self.operations_with_key = 0
        self.gen_rules: object = None
        self.unexplained: list[str] = []  # a bare «А/Б/В» in a title / name / step that no anchored pattern explains

    def letters(self) -> Counter[str]:
        total: Counter[str] = Counter()
        for counter in self.by_place.values():
            total.update(counter)
        return total

    def second_end(self) -> frozenset[str]:
        found = self.letters()
        return frozenset(key for key in SECOND_END if found[key])


def scan_document(document: Any) -> CardScan:
    scan = CardScan()
    if not isinstance(document, dict):
        return scan
    config = document.get("build_config")
    if isinstance(config, dict):
        scan.has_end_letters = "endLetters" in config
        scan.end_letters = config.get("endLetters")
        scan.gen_rules = config.get("genRules")
    operations = document.get("operations")
    if isinstance(operations, list):
        scan.operations = len(operations)
        scan.operations_with_key = sum(1 for item in operations if isinstance(item, dict) and "endLetters" in item)
    for path, value in _leaves(document):
        place = place_of(path)
        lone = value.strip()
        if len(lone) == 1 and lone in LETTERS:
            if lone in "AB":  # Latin: the identifier (`side`, `place`, `crimpEnds.ends`, …), not a letter
                scan.identifiers[f"{_key_of(path)}={lone}"] += 1
            else:
                scan.by_place["поля side" if path[-1] == "side" else f"буква в поле · {_key_of(path)}"][letter_key(lone)] += 1
            continue
        title = place in TITLE_PLACES
        at = anchored_letters(value, title=title)
        for position in sorted(at):
            scan.by_place[place][at[position]] += 1
        if title or place == "тексты шагов":
            for match in BARE.finditer(value):
                before = value[:match.start()].rstrip()
                if match.start() not in at and not before[-1:].isdigit():
                    scan.unexplained.append(_snippet(value, match.start()))
    return scan


def scan_template(template: dict[str, Any]) -> Counter[str]:
    found: Counter[str] = Counter()
    for field in ("document", "edited"):
        for _path, value in _leaves(template.get(field)):
            for key in end_letters_in(value):
                found[f"{field}:{key}"] += 1
    return found


# ── Read-only database ──

def _read_only(engine: Engine) -> Engine:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            if engine.dialect.name == "sqlite":
                cursor.execute("PRAGMA query_only=ON")
            elif engine.dialect.name == "postgresql":
                cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
                dbapi_connection.commit()
            else:
                raise RuntimeError(f"диалект {engine.dialect.name}: режим «только чтение» не умею включить")
        finally:
            cursor.close()

    return engine


def open_engine(url: str) -> Engine:
    """A read-only engine, confirmed: a connection that does not report read-only stops the run."""
    engine = _read_only(create_engine(url, poolclass=NullPool))
    try:
        with engine.connect() as connection:
            if engine.dialect.name == "sqlite":
                confirmed = connection.execute(text("PRAGMA query_only")).scalar() == 1
            else:
                confirmed = str(connection.execute(text("SHOW transaction_read_only")).scalar()).lower() == "on"
            connection.rollback()
    except Exception:
        engine.dispose()
        raise
    if not confirmed:
        engine.dispose()
        raise RuntimeError("соединение не подтвердило режим «только чтение» — проба остановлена")
    return engine


def _uuid(value: Any) -> str:
    """The id as UUID text on every database (SQLite stores 32 hex digits, PostgreSQL gives a UUID)."""
    try:
        return str(UUID(str(value)))
    except ValueError:
        return str(value)


def _json(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def issued_cards(engine: Engine, limit: int | None = None) -> Iterator[dict[str, Any]]:
    """Issued cards in a stable order: id, project, item, revision, document, inputs."""
    sql = ("SELECT id, project, item_index, revision, document, inputs FROM techcard_projects WHERE status = :status "
           "ORDER BY project, item_index, id")
    with engine.connect() as connection:
        rows = connection.execution_options(stream_results=True).execute(text(sql), {"status": ISSUED})
        for number, row in enumerate(rows):
            if limit is not None and number >= limit:
                break
            yield {"id": _uuid(row[0]), "project": str(row[1]), "item": str(row[2]), "revision": row[3],
                   "document": _json(row[4]), "inputs": _json(row[5])}
        connection.rollback()


def counts_of_other_cards(engine: Engine) -> dict[str, int]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT status, COUNT(*) FROM techcard_projects GROUP BY status")).all()
        connection.rollback()
    return {str(status): int(count) for status, count in rows}


def templates(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id, code, document, edited FROM techcard_operation_templates ORDER BY code, id")).all()
        connection.rollback()
    return [{"id": str(row[0]), "code": str(row[1]), "document": _json(row[2]), "edited": _json(row[3])} for row in rows]


# ── The probe ──

class Report:
    def __init__(self) -> None:
        self.statuses: dict[str, int] = {}
        self.cards = 0
        self.no_document = 0
        self.key_state: Counter[str] = Counter()  # «нет» / «АБ» / «другое: …»
        self.inputs_key = 0
        self.gen_rules: Counter[str] = Counter()
        self.ops = 0
        self.ops_with_key = 0
        self.card_class: Counter[str] = Counter()
        self.places: dict[str, Counter[str]] = defaultdict(Counter)
        self.place_cards: dict[str, Counter[str]] = defaultdict(Counter)
        self.identifiers: Counter[str] = Counter()
        self.examples: dict[str, list[str]] = defaultdict(list)
        self.templates_total = 0
        self.template_rows: list[dict[str, Any]] = []
        self.builder_phrase = "нет в этом образе (проба держит свои шаблоны)"
        self.template_users: dict[str, set[str]] = defaultdict(set)  # template id or code → card ids using it
        self.unexplained = 0
        self.unexplained_cards = 0
        self.unexplained_examples: list[str] = []

    def example(self, category: str, card: dict[str, Any]) -> None:
        line = f"{card['project']} / {card['item']}"
        if len(self.examples[category]) < EXAMPLES and line not in self.examples[category]:
            self.examples[category].append(line)


def probe(engine: Engine, *, limit: int | None = None) -> Report:
    report = Report()
    report.statuses = counts_of_other_cards(engine)
    for card in issued_cards(engine, limit):
        report.cards += 1
        document = card["document"]
        if not isinstance(document, dict):
            report.no_document += 1
            report.example("выдана без документа", card)
            continue
        scan = scan_document(document)
        state = "нет" if not scan.has_end_letters else ("АБ" if scan.end_letters == "АБ" else f"другое: {scan.end_letters!r}")
        report.key_state[state] += 1
        report.example(f"build_config.endLetters: {state}", card)
        if isinstance(card["inputs"], dict) and "endLetters" in card["inputs"]:
            report.inputs_key += 1
        report.gen_rules[str(scan.gen_rules)] += 1
        report.ops += scan.operations
        report.ops_with_key += scan.operations_with_key
        second = scan.second_end()
        klass = "без буквы второго конца" if not second else " + ".join(
            {"ru:В": "кириллица В", "ru:Б": "кириллица Б", "lat:B": "латиница B"}[key] for key in SECOND_END if key in second)
        report.card_class[klass] += 1
        report.example(f"карта: {klass}", card)
        for place, counter in scan.by_place.items():
            report.places[place].update(counter)
            for key, count in counter.items():
                if count:
                    report.place_cards[place][key] += 1
                    if key in SECOND_END:
                        report.example(f"{key} · {place}", card)
        report.identifiers.update(scan.identifiers)
        if scan.unexplained:
            report.unexplained += len(scan.unexplained)
            report.unexplained_cards += 1
            for snippet in scan.unexplained:
                if len(report.unexplained_examples) < UNEXPLAINED_EXAMPLES and snippet not in report.unexplained_examples:
                    report.unexplained_examples.append(snippet)
        for operation in document.get("operations") or []:
            if isinstance(operation, dict):
                template_id = str(operation.get("template_id") or "") or str(operation.get("code") or "").casefold()
                if template_id:
                    report.template_users[template_id].add(card["id"])
    used = report.template_users
    phrase = _builder_phrase()
    if phrase is not None:
        report.builder_phrase = "etk_wording.END_PHRASE (сборщик #1568) — есть в образе, сверка шаблонов включена"
    rows = templates(engine)
    report.templates_total = len(rows)
    for row in rows:
        found = scan_template(row)
        by_builder = 0
        if phrase is not None:
            by_builder = sum(len(phrase.findall(value)) for field in ("document", "edited")
                             for _path, value in _leaves(row.get(field)))
        if not found and not by_builder:
            continue
        ids = {row["id"], row["code"].casefold()}
        users = set().union(*(used.get(key, set()) for key in ids))
        report.template_rows.append({"id": row["id"], "code": row["code"], "found": found, "builder": by_builder,
                                     "cards": len(users)})
    return report


def render(report: Report, limit: int | None) -> str:
    out: list[str] = ["ПРОБА БУКВ КОНЦОВ В ВЫДАННЫХ ЭТК (только чтение)", ""]
    out.append("== Итого ==")
    others = {status: count for status, count in report.statuses.items() if status != ISSUED}
    out.append(f"выданных карт: {report.cards}" + (f" (ограничение --limit {limit})" if limit is not None else "")
               + (f"; без документа: {report.no_document}" if report.no_document else ""))
    out.append("остальные статусы (в пробу не входят): " + (", ".join(f"{k} {v}" for k, v in sorted(others.items())) or "нет"))
    out.append("build_config.endLetters: " + (", ".join(f"{k} — {v}" for k, v in sorted(report.key_state.items())) or "—"))
    out.append(f"inputs.endLetters присутствует: {report.inputs_key}")
    out.append("build_config.genRules: " + (", ".join(f"{k} — {v}" for k, v in sorted(report.gen_rules.items())) or "—"))
    out.append(f"операций: {report.ops}, из них с ключом endLetters: {report.ops_with_key}")
    out.append("карты по букве второго конца (по якорным шаблонам):")
    for klass, count in sorted(report.card_class.items(), key=lambda item: (-item[1], item[0])):
        out.append(f"  {klass}: {count}")
    out.append(f"одиночные А/Б/В вне якорей (названия, шаги; «12 В» не в счёт): {report.unexplained} в {report.unexplained_cards} картах"
               + (" — примеры: " + " | ".join(report.unexplained_examples) if report.unexplained_examples else ""))
    out.append("")
    out.append("== Буквы концов по местам: вхождений (карт) ==")
    keys = ["ru:А", "ru:Б", "ru:В", "lat:A", "lat:B"]
    out.append("место".ljust(26) + "".join(key.ljust(14) for key in keys))
    for place in sorted(report.places, key=lambda name: (PLACES.index(name) if name in PLACES else len(PLACES), name)):
        counter, cards = report.places[place], report.place_cards[place]
        if not any(counter.values()):
            continue
        out.append(place.ljust(26) + "".join(f"{counter[key]} ({cards[key]})".ljust(14) for key in keys))
    out.append("идентификаторы, не буквы (side/place = A/B): "
               + (", ".join(f"{k} — {v}" for k, v in sorted(report.identifiers.items())) or "нет"))
    out.append("")
    out.append(f"== Шаблоны операций: {report.templates_total} в базе, с фразами концов: {len(report.template_rows)} ==")
    out.append(f"фразы сборщика: {report.builder_phrase}")
    for row in sorted(report.template_rows, key=lambda item: (-item["cards"], item["code"])):
        letters = ", ".join(f"{k} ×{v}" for k, v in sorted(row["found"].items())) or "—"
        extra = f"; по фразам сборщика ×{row['builder']}" if row["builder"] else ""
        out.append(f"  {row['code']} [{row['id']}]: {letters}{extra}; выданных карт на шаблоне: {row['cards']}")
    out.append("")
    out.append(f"== Примеры (проект / позиция), до {EXAMPLES} на категорию ==")
    for category in sorted(report.examples):
        out.append(f"{category} ({len(report.examples[category])}):")
        out.append("  " + "; ".join(report.examples[category]))
    return "\n".join(out) + "\n"


# ── Output files (dumps for the frontend run) ──
# The runner mounts the script folder READ-ONLY; dumps go to the writable folder named by ETK_PROBE_OUT, by file NAME only,
# never over an existing file (a database copy, an earlier dump) and never inside a repository.

def _inside_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in (path.resolve(), *path.resolve().parents))


def output_folder() -> Path:
    raw = os.getenv(OUT_ENV, "").strip()
    if not raw:
        raise SystemExit(f"выгрузка: задайте папку для файлов в {OUT_ENV} (на запись, вне репозитория)")
    folder = Path(raw)
    if not folder.is_dir():
        raise SystemExit(f"выгрузка: {OUT_ENV} — не папка")
    if _inside_repository(folder):
        raise SystemExit(f"выгрузка: {OUT_ENV} внутри репозитория — писать туда нельзя")
    return folder


def output_path(name: str) -> Path:
    """`<ETK_PROBE_OUT>/<name>`; the name is a bare file name and the file does not exist yet. Checked BEFORE the report."""
    if not name or name in {".", ".."} or "/" in name or "\\" in name or ":" in name:
        raise SystemExit(f"выгрузка: «{name}» — нужно имя файла без пути (папка — {OUT_ENV})")
    path = output_folder() / name
    if path.exists():
        raise SystemExit(f"выгрузка: файл {name} уже есть — перезаписывать не буду, назовите другой")
    return path


def _open_new(path: Path):
    """A NEW file (O_EXCL: an existing one is refused, a symlink is not followed), mode 0600, UTF-8, LF."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_dump(path: Path, engine: Engine, limit: int | None) -> int:
    """The STORED documents of the issued cards as JSON lines {id, project, item, document}."""
    count = 0
    with _open_new(path) as handle:
        for card in issued_cards(engine, limit):
            if isinstance(card["document"], dict):
                handle.write(json.dumps({"id": card["id"], "project": card["project"], "item": card["item"],
                                         "document": card["document"]}, ensure_ascii=False, separators=(",", ":")) + "\n")
                count += 1
    return count


# ── The SERVED document: what the API returns for a card (read-time overlay of etk_read) ──

def _served_reader(engine: Engine) -> Callable[[str], dict[str, Any]]:
    """card id → exactly what `GET /api/techcards/projects/{id}` returns: the same functions the route calls (`uow.techcards.get`,
    `EtkCards.one` → `etk_read.card_views`: live_document, fill_generator_chain, attach_parts / housings / route,
    served_document) over this read-only engine, then FastAPI's own JSON encoding. The `app.*` imports are lazy: only this
    mode needs the image's application code, the plain probe stays one file."""
    from fastapi.encoders import jsonable_encoder

    from app.database import build_fulfillment_uow_factory, build_references_uow_factory, build_techcards_uow_factory
    from app.modules.techcards.api import EtkCards, etk_part_identifier
    from app.workflows.etk_lots import IssuedKitLots

    uow_factory = build_techcards_uow_factory(engine)
    references = build_references_uow_factory(engine)
    fulfillment = build_fulfillment_uow_factory(engine)
    # The route builds the identifier per request; its answer depends only on the reference tables, which cannot move during
    # this read-only run — one for all the cards (the reference read is most of the time of a card), and so is its answer per article.
    route_identify = etk_part_identifier(references)
    names: dict[str, str] = {}

    def identify(article: str) -> str:
        if article not in names:  # the same article is asked of every card; the answer is a pure function of the references
            names[article] = route_identify(article)
        return names[article]

    def read(card_id: str) -> dict[str, Any]:
        with uow_factory() as uow:
            card = uow.techcards.get(UUID(card_id))
        if card is None:
            raise KeyError(card_id)
        return jsonable_encoder(EtkCards(uow_factory, identify, IssuedKitLots(fulfillment)).one(card))

    return read


def served_cards(engine: Engine, limit: int | None = None) -> Iterator[dict[str, Any]]:
    """{id, project, item, served, sha256, unstable} per issued card, in the probe's order. Each card is served TWICE: a card
    whose two answers differ (`unstable`) cannot be compared between two images and is reported as such."""
    read = _served_reader(engine)
    for card in issued_cards(engine, limit):
        first, second = read(card["id"]), read(card["id"])
        digest = hashlib.sha256(canonical(first).encode("utf-8")).hexdigest()
        yield {"id": card["id"], "project": card["project"], "item": card["item"], "served": first, "sha256": digest,
               "unstable": canonical(first) != canonical(second)}


def write_served(path: Path, engine: Engine, limit: int | None) -> tuple[int, int]:
    """JSON lines {id, project, item, served, sha256, unstable}; → (cards, unstable cards)."""
    count = unstable = 0
    with _open_new(path) as handle:
        for record in served_cards(engine, limit):
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            count += 1
            unstable += 1 if record["unstable"] else 0
    return count, unstable


def _short(value: Any) -> str:
    text_ = json.dumps(value, ensure_ascii=False)
    return text_ if len(text_) <= 80 else text_[:79] + "…"


def diff_paths(left: Any, right: Any, path: str = "$", limit: int = 20) -> list[str]:
    """JSON paths where two documents differ (first `limit`), each with both values cut to 80 characters."""
    found: list[str] = []

    def walk(a: Any, b: Any, where: str) -> None:
        if len(found) >= limit:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted({*a, *b}, key=str):
                if key not in a or key not in b:
                    found.append(f"{where}.{key}: " + ("нет слева → " + _short(b[key]) if key not in a else _short(a[key]) + " → нет справа"))
                else:
                    walk(a[key], b[key], f"{where}.{key}")
                if len(found) >= limit:
                    return
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                found.append(f"{where}: длина {len(a)} → {len(b)}")
            for index, (x, y) in enumerate(zip(a, b)):
                walk(x, y, f"{where}[{index}]")
                if len(found) >= limit:
                    return
        elif a != b or type(a) is not type(b):
            found.append(f"{where}: {_short(a)} → {_short(b)}")

    walk(left, right, path)
    return found


def _read_served(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                records[record["id"]] = record
    return records


def compare_served(first: Path, second: Path) -> tuple[str, bool]:
    """Two served dumps (main image, candidate image) → (report, all identical). Identical = the sha256 of the canonical served
    JSON is the same for every card, none is missing on a side and none was unstable."""
    left, right = _read_served(first), _read_served(second)
    lines: list[str] = []
    same = 0
    for card_id, record in left.items():
        other = right.get(card_id)
        label = f"{record['project']} / {record['item']}"
        if other is None:
            lines.append(f"НЕТ ПАРЫ справа: {label}")
        elif record.get("unstable") or other.get("unstable"):
            lines.append(f"НЕСТАБИЛЬНА (два ответа одного образа разошлись): {label}")
        elif record["sha256"] == other["sha256"]:
            same += 1
        else:
            lines.append(f"РАЗЛИЧИЕ {label}:")
            lines += [f"    {item}" for item in diff_paths(record["served"], other["served"])]
    lines += [f"НЕТ ПАРЫ слева: {record['project']} / {record['item']}" for card_id, record in right.items() if card_id not in left]
    total = len(left)
    ok = same == total and len(right) == total
    return "\n".join([f"{same}/{total} карт одинаковы по sha256 отданного документа, diff {total - same + abs(len(right) - total)}", *lines]) + "\n", ok


# ── Self-check on constructed documents ──

def _op(title: str, steps: list[str], **extra: Any) -> dict[str, Any]:
    return {"position": 1, "code": extra.pop("code", "CUT"), "side": extra.pop("side", "B"), "title": title,
            "template_id": extra.pop("template_id", "tpl-a"), "card": {"name": "Карточка", "steps": [{"text": t} for t in steps]},
            "fields": extra.pop("fields", {}), **extra}


def constructed_documents() -> dict[str, dict[str, Any]]:
    noise = ["Подать 12 В на контакт", "см. прил. В", "кабель КВВГ В", "Контакт В1 и А1", "напряжение 24 В"]
    old = {"build_config": {"genRules": 6, "ops": [{"side": "B"}]}, "operations": [
        _op("Монтаж терминалов (В)", ["Зачистить конец В", "Ввести параметры: длину зачистки А 2,5 мм, В 5 мм", *noise],
            fields={"coaxB": {"side": "В", "kind": "SMA"}, "marks": [{"place": "у разъёма В"}], "crimpEnds": {"ends": ["A", "B"]}},
            template_id="tpl-a")]}
    old["operations"][0]["result"] = [{"name": "Провод, терминал T1 (А) / T2 (В)"}]
    new = {"build_config": {"genRules": 7, "endLetters": "АБ"}, "operations": [
        _op("Монтаж терминалов (Б)", ["Зачистить конец Б", "концы А и Б разделаны", "Зачистка А/Б", *noise],
            fields={"coaxB": {"side": "Б"}, "marks": [{"place": "у разъёма Б"}]}, endLetters="АБ", template_id="tpl-b")]}
    latin = {"build_config": {"genRules": 6}, "operations": [
        _op("Коаксиал (B)", ["Надеть на сторону B", "Концы A/B"], fields={"coax": {"side": "A"}}, template_id="tpl-a")]}
    mixed = {"build_config": {"genRules": 6}, "operations": [
        _op("Монтаж (В)", ["Зачистка А/Б"], template_id="tpl-a")]}
    plain = {"build_config": {"genRules": 6}, "operations": [_op("Резка", noise, template_id="tpl-c")]}
    return {"КБ-old": old, "КБ-new": new, "КБ-latin": latin, "КБ-mixed": mixed, "КБ-plain": plain}


EXPECTED = {
    "cards": 5,
    "key": {"нет": 4, "АБ": 1},
    "class": {"кириллица В": 1, "кириллица Б": 1, "латиница B": 1, "кириллица В + кириллица Б": 1, "без буквы второго конца": 1},
    "templates_with_phrases": 2,
}


def seed_self_check(path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}", poolclass=NullPool)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE techcard_projects (id VARCHAR PRIMARY KEY, project VARCHAR, item_index VARCHAR, status VARCHAR,"
            " revision INTEGER, document JSON, inputs JSON)"))
        connection.execute(text(
            "CREATE TABLE techcard_operation_templates (id VARCHAR PRIMARY KEY, code VARCHAR, document JSON, edited JSON)"))
        for number, (item, document) in enumerate(constructed_documents().items(), 1):
            connection.execute(text("INSERT INTO techcard_projects VALUES (:id, :p, :i, :s, 1, :d, :n)"), {
                "id": f"c{number}", "p": "100К.1", "i": item, "s": ISSUED, "d": json.dumps(document, ensure_ascii=False),
                "n": json.dumps({"endLetters": "АБ"} if item == "КБ-new" else {})})
        connection.execute(text("INSERT INTO techcard_projects VALUES ('d1', '100К.1', 'КБ-draft', 'Черновик', 0, :d, NULL)"),
                           {"d": json.dumps(constructed_documents()["КБ-old"], ensure_ascii=False)})
        connection.execute(text("INSERT INTO techcard_operation_templates VALUES ('tpl-a', 'CUT_A', :d, NULL)"),
                           {"d": json.dumps({"card": {"steps": [{"text": "Ввести длину стороны В"}, {"text": "12 В"}]}}, ensure_ascii=False)})
        connection.execute(text("INSERT INTO techcard_operation_templates VALUES ('tpl-b', 'CUT_B', :d, :e)"),
                           {"d": json.dumps({"card": {"steps": [{"text": "Прочее"}]}}, ensure_ascii=False),
                            "e": json.dumps({"card": {"steps": [{"text": "У конца В"}]}}, ensure_ascii=False)})
        connection.execute(text("INSERT INTO techcard_operation_templates VALUES ('tpl-c', 'CUT_C', :d, NULL)"),
                           {"d": json.dumps({"card": {"steps": [{"text": "кабель марки В, 12 В, В1"}]}}, ensure_ascii=False)})
    engine.dispose()


def self_check() -> list[str]:
    """The probe's own counts on constructed documents (a temp SQLite file); [] — all as expected."""
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "probe-self-check.db"
        seed_self_check(path)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        engine = open_engine(f"sqlite+pysqlite:///{path.as_posix()}")
        try:
            report = probe(engine)
        finally:
            engine.dispose()
        if hashlib.sha256(path.read_bytes()).hexdigest() != before:
            problems.append("база изменилась во время пробы")
    if report.cards != EXPECTED["cards"]:
        problems.append(f"карт {report.cards}, ожидалось {EXPECTED['cards']}")
    if dict(report.key_state) != EXPECTED["key"]:
        problems.append(f"endLetters {dict(report.key_state)}, ожидалось {EXPECTED['key']}")
    if dict(report.card_class) != EXPECTED["class"]:
        problems.append(f"классы карт {dict(report.card_class)}, ожидалось {EXPECTED['class']}")
    if len(report.template_rows) != EXPECTED["templates_with_phrases"]:
        problems.append(f"шаблонов с фразами {len(report.template_rows)}, ожидалось {EXPECTED['templates_with_phrases']}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проба букв концов в выданных ЭТК (только чтение)")
    parser.add_argument("--limit", type=int, help="взять первые N выданных карт")
    parser.add_argument("--dump-docs", nargs="?", const="docs.jsonl", metavar="NAME",
                        help=f"записать ХРАНИМЫЕ выданные документы строками JSON в {OUT_ENV}/NAME (по умолчанию docs.jsonl)")
    parser.add_argument("--dump-served", nargs="?", const="served.jsonl", metavar="NAME",
                        help=f"записать документы КАК ИХ ОТДАЁТ API (etk_read) в {OUT_ENV}/NAME (по умолчанию served.jsonl); "
                             "нужен код приложения образа")
    parser.add_argument("--compare-served", nargs=2, metavar=("A", "B"),
                        help=f"сравнить две выгрузки --dump-served из {OUT_ENV} (база не нужна): sha256 по картам, пути отличий")
    parser.add_argument("--database-url", help="по умолчанию ERP_DATABASE_URL")
    parser.add_argument("--self-check", action="store_true", help="проверить счёт пробы на собранных документах")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.self_check:
        problems = self_check()
        print("самопроверка: " + ("OK" if not problems else "; ".join(problems)))
        return 1 if problems else 0
    if args.compare_served:
        folder = output_folder()
        report, ok = compare_served(folder / args.compare_served[0], folder / args.compare_served[1])
        print(report, end="")
        return 0 if ok else 1
    # Every output is checked BEFORE the database is touched and before the report is printed.
    docs_path = output_path(args.dump_docs) if args.dump_docs else None
    served_path = output_path(args.dump_served) if args.dump_served else None
    if docs_path is not None and docs_path == served_path:
        raise SystemExit("выгрузка: --dump-docs и --dump-served — один и тот же файл")
    url = (args.database_url or os.getenv("ERP_DATABASE_URL", "")).strip()
    if not url:
        print("Задайте ERP_DATABASE_URL или --database-url", file=sys.stderr)
        return 2
    engine = None
    try:
        engine = open_engine(url)
        report = probe(engine, limit=args.limit)
        print(render(report, args.limit), end="")
        if docs_path is not None:
            print(f"выгружено хранимых документов: {write_dump(docs_path, engine, args.limit)} → {docs_path.name}")
        if served_path is not None:
            count, unstable = write_served(served_path, engine, args.limit)
            print(f"выгружено отданных документов: {count} → {served_path.name}; нестабильных (два ответа разошлись): {unstable}")
    except (OperationalError, InterfaceError) as error:
        # Never the message: it names the host (and may name the user).
        print(f"нет соединения с базой ({type(error).__name__})", file=sys.stderr)
        return 2
    except SQLAlchemyError as error:
        print(f"база не читается ({type(error).__name__})" if not isinstance(error, ArgumentError) else "неверный адрес базы",
              file=sys.stderr)
        return 2
    finally:
        if engine is not None:
            engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
