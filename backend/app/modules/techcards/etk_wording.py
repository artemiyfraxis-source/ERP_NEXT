"""Слова шагов ЭТК (владелец 12.12.2026: «лист не показывает внутренних слов»): the operation templates speak the shop's
shorthand — «по ДИ контакта», «из входа „Полуфабрикат 2“», the dead tolerance reference «2РМ — ГОСТ 23590-79, п. 31, 32»,
«провода (кабель, жгут)». The builder fills every template card through these rules, so
a new or refreshed card reads as a technologist writes it; the templates themselves stay as they are.

Pure and idempotent (applying twice = once). The rules never touch standards references (ГОСТ/IPC/СТО/ОСТ numbers and
their «п. N»), numbers or units — except the dead reference «2РМ — ГОСТ 23590-79…» (also «2РМ: ГОСТ…», «2РМ — по
ГОСТ…», «23590–79»), whose tolerance part is dropped whole. Text naming a real 2РМ / 2РМТ connector (389К.3 cards,
17.12.2026) is not touched. Hand-edited operations are not passed
here: the rebuild keeps their stored card.

«по КД» in the steps (lane TC-WORDS-T3, owner 12.12.2026: every number comes from the card, a missing one reads «нет в
карте»): `kd_text` puts the operation's own value where the card carries it (cut length, strip lengths, tubes, braid
length), names this card's table where the sheet shows it (connection table, marks), says «нет в карте» for a value the
card should carry but lacks, and «по чертежу» for what only the drawing gives (position, routing, order). The
tolerance column is cleaned the same way in lane TC-WORDS-T4 (owner 12.12.2026: the sheet never shows «по КД» to people;
the «Полный по СТО» view shows that column): a bare «по КД» says nothing → empty; «по КД; <иное>» → the other alone; what only
the drawing gives → «по чертежу»; the card's own value where it has one (`kd_tolerance`). The defects and the tooling go through
`kd_plain` (no card values there: «по чертежу», «этой карты»). Quoted document names («Метки по КД») stay."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
import re
from typing import Any

MAKER_DOCS = "документации изготовителя"

# ── The wire-end letter (owner's plan «буква конца из одного источника», 22.12.2026) ──
# A card built by generator rules 7 carries `endLetters: "АБ"` in its config (kept in `build_config` and copied into every
# operation): every text the builder writes names the second end «Б». A config without the key — every card issued before
# — keeps the old «В» byte for byte (`etk_refresh` re-derives issued cards after each deploy). Only display text follows the
# letter: `side` «A»/«B», field keys, the ETK operation key (`connector`) and end keys «А1/В1» stay as they are.
END_LETTERS_KEY = "endLetters"
END_LETTERS_AB = "АБ"
LEGACY_B = "В"
_END_B: ContextVar[str] = ContextVar("etk_end_letter_b", default=LEGACY_B)


def end_letters_of(config: Mapping[str, Any] | None) -> str:
    """«АБ» — the config asks for the letters А/Б; "" — the old letters (no key, or a value the builder does not know)."""
    value = config.get(END_LETTERS_KEY) if isinstance(config, Mapping) else None
    return END_LETTERS_AB if value == END_LETTERS_AB else ""


@contextmanager
def end_letters(letters: str) -> Iterator[None]:
    """The letters of the build in progress: «АБ» — the second end is «Б»; anything else — «В», as before."""
    token = _END_B.set("Б" if letters == END_LETTERS_AB else LEGACY_B)
    try:
        yield
    finally:
        _END_B.reset(token)


def end_b() -> str:
    """The letter of the second wire end in the build in progress: «В» (old cards) or «Б» (`endLetters: "АБ"`)."""
    return _END_B.get()


# An END KEY «А1» / «В1» (the generator's key of a connector end: links, pinout, the ETK key) stays an identifier. The NAME
# of an end in a text for people is its drawing designation when there is one, otherwise the key's fallback name with the
# card's letter: «Б1» in a card with the letters А/Б (owner via the coordinator, 22.12.2026), «В1» as before otherwise.
END_KEY = re.compile(r"^([АВ])(\d+)$")


def end_name(key: object, label: object = "") -> str:
    """The name of an end for people: `label` (the drawing designation) when given, else the key with the letter of the
    build in progress («В1» → «Б1» only while the letters are А/Б). Anything that is not a key shape is returned as is."""
    designation = str(label or "").strip()
    if designation:
        return designation
    text = str(key or "").strip()
    match = END_KEY.match(text)
    if match and match.group(1) == LEGACY_B:
        return end_b() + match.group(2)
    return text


# Template step texts name the end in the shop's words («конца В», «сторон А и В»). The templates are not edited (an edit
# reissues every card on them): a card with the letters А/Б gets a CLOSED list of exact phrases replaced, each anchored on
# its noun, so a cable mark, «12 В», «прил. В» or «В начале» is never touched.
_END_NOUNS = r"[Кк](?:онец|онца|онцу|онцом|онцы|онцов|онцах)|[Сс](?:торона|тороны|тороне|торону|торон)"
END_PHRASE = re.compile(r"(?<![\w-])(?P<noun>" + _END_NOUNS + r") (?P<a>А и )?В(?![\w-])")
# «… (В)» closing an operation title — the side mark of a former (A)/(B) pair.
END_TITLE = re.compile(r" \(В\)$")
# What may still be an end letter after the replacement — a warning, never a guess: a noun of an end or a connector before
# a bare «В», «А/В», «А и В», «(А) … (В)».
_LEFT_END = re.compile(r"(?<![\w-])(?:(?:[Кк]он[её]?ц|[Сс]торон|[Тт]орц|[Тт]орец|[Рр]азъ[её]м)[а-яё]*\s+(?:А\s+и\s+)?В|А\s*/\s*В|А и В)"
                       r"(?![\w-])|\(А\)[^()]{0,80}\(В\)")


# «А 2,5 мм, В 6 мм», «50 (А) / 80 (В) Н» — the two ends by the letter alone; a digit before the letter makes it a unit («5 А, 12 В»).
_BARE_A, _BARE_B = (re.compile(rf"(?<![\w.-])(?<!\d\s){letter}(?=\d*(?![\w.-]))") for letter in "АВ")


def bare_ends(text: str) -> bool:
    """True — a line of `text` names both ends by the letter alone, the second one «В»."""
    return any(_BARE_A.search(line) and _BARE_B.search(line) for line in str(text or "").split("\n"))


def end_phrases(text: str) -> str:
    """`text` with the end phrases of the closed list naming the second end «Б» (only while the letters are А/Б)."""
    if not text or end_b() == LEGACY_B or "В" not in text:
        return text
    return END_PHRASE.sub(lambda match: f"{match.group('noun')} {match.group('a') or ''}{end_b()}", text)


def end_title(text: str) -> str:
    """An operation title «… (В)» → «… (Б)» (only while the letters are А/Б)."""
    if not text or end_b() == LEGACY_B:
        return text
    return END_TITLE.sub(f" ({end_b()})", text)


def left_end_letter(text: str) -> bool:
    """True — `text` may still name an end «В» in words the closed list does not cover."""
    return bool(text) and bool(_LEFT_END.search(text))


# What a card with the letters А/Б writes back into a shared template («Сохранить также в шаблон», review #1568 round 3).
# The templates differ: most name the second end «В», CTRL_VSWR_coax and the bundled CUT_COAX+2strip («для сторон А и Б»)
# — «Б»; one template may come to say both. A stored text T' keeps what the keyed card showed (`end_phrases(T') == typed`)
# and differs from the template's own text T only where the technologist changed something: a phrase that is still there
# keeps the letter it has in T, wherever it stands now (`_letters_for`); a phrase T never had is «Б» for a template that
# names the end «Б» itself (or a field whose T did), else «В».
END_PHRASE_ANY = re.compile(r"(?<![\w-])(?P<noun>" + _END_NOUNS + r") (?P<a>А и )?(?P<letter>[ВБ])(?![\w-])")
NATIVE_B = re.compile(r"(?<![\w-])(?:" + _END_NOUNS + r") (?:А и )?Б(?![\w-])")


def end_phrase_letters(text: object) -> list[str]:
    """The letters of the closed-list end phrases of `text`, in order («В» / «Б»)."""
    return [match.group("letter") for match in END_PHRASE_ANY.finditer(text)] if isinstance(text, str) else []


_NEIGHBOURS = 60  # characters on either side by which a phrase is told from another of the same words
_ALIKE = 8  # so many equal characters beside two phrases of different words make them one phrase reworded
# What bounds a phrase's own surroundings: its clause, its sentence; («0,5 мм» is no border).
_BORDERS = (re.compile(r"[,.:;!?](?=\s|$)|\n"), re.compile(r"[.;!?](?=\s|$)|\n"))
_BORDERS_BACK = (re.compile(r"\s[,.:;!?]|\n"), re.compile(r"\s[.;!?]|\n"))  # the text before a phrase is read backwards


def _common(left: str, right: str) -> int:
    return next((index for index, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))


def _likeness(text: str, new: re.Match[str], shown: str, old: re.Match[str]) -> tuple[int, int, int]:
    """Equal characters beside the two phrases: inside their clauses, inside their sentences, whatever stands there."""
    before = (text[max(0, new.start() - _NEIGHBOURS):new.start()][::-1], shown[max(0, old.start() - _NEIGHBOURS):old.start()][::-1])
    after = (text[new.end():new.end() + _NEIGHBOURS], shown[old.end():old.end() + _NEIGHBOURS])
    sides = [_common(left.casefold(), right.casefold()) for left, right in (before, after)]
    found = []
    for back, forth in zip(_BORDERS_BACK, _BORDERS):
        left, right = back.search(before[0]), forth.search(after[0])
        found.append(min(sides[0], left.start() if left else sides[0]) + min(sides[1], right.end() if right else sides[1]))
    return found[0], found[1], sum(sides)


def _letters_for(typed: str, original: str) -> list[str | None]:
    """For each end phrase of `typed` the letter its own phrase has in `original`, None — a phrase `original` never had.
    A phrase is recognised by its words and its own clause, then its sentence, then by what stands around that, wherever it
    has moved to; a phrase reworded together with its neighbours takes what is left, in order."""
    shown, text = (END_PHRASE_ANY.sub(lambda match: match.group(0)[:-1] + "Б", item) for item in (original, typed))
    own, found = list(END_PHRASE_ANY.finditer(shown)), list(END_PHRASE_ANY.finditer(text))
    likeness = []
    for index, new in enumerate(found):
        for number, old in enumerate(own):
            words = new.group(0).casefold() == old.group(0).casefold()
            clause, sentence, around = _likeness(text, new, shown, old)
            if words or sentence >= _ALIKE:
                likeness.append((-(clause + (_ALIKE if words else 0)), -sentence, -around, abs(index - number), index, number))
    letters, kept = end_phrase_letters(original), {}
    for *_, index, number in sorted(likeness):
        if index not in kept and number not in kept.values():
            kept[index] = number
    left = [number for number in range(len(own)) if number not in kept.values()]
    for index in range(len(found)):
        if index not in kept and left:
            kept[index] = left.pop(0)
    return [letters[kept[index]] if index in kept else None for index in range(len(found))]


def _letter_elsewhere(text: str, new: re.Match[str], elsewhere: Iterable[str]) -> str | None:
    """The letter of the same phrase in another text of the template — it was moved here from there; None — not found."""
    best: tuple[int, str] | None = None
    for other in elsewhere:
        for old in END_PHRASE_ANY.finditer(other):
            if new.group(0)[:-1].casefold() == old.group(0)[:-1].casefold():
                sentence = _likeness(text, new, other, old)[1]
                if sentence >= _ALIKE and (best is None or sentence > best[0]):
                    best = (sentence, old.group("letter"))
    return best[1] if best else None


def stored_end_phrases(typed: object, original: object, *, native_b: bool, elsewhere: Iterable[str] = ()) -> object:
    """The text to store in a template for `typed` — a text of a keyed card (its end phrases say «Б») that replaces the
    template's `original` (None — a new field). `native_b` — the template names the second end «Б» in its own texts;
    `elsewhere` — those texts: a phrase moved here from another of them brings its letter."""
    if not isinstance(typed, str):
        return typed
    found = list(END_PHRASE_ANY.finditer(typed))
    if not found:
        return typed
    own = end_phrase_letters(original)
    default = "Б" if native_b or "Б" in own else LEGACY_B
    letters = _letters_for(typed, str(original)) if own else [None] * len(found)
    texts = list(elsewhere) if None in letters else []
    parts, last = [], 0
    for match, letter in zip(found, letters):
        parts += [typed[last:match.start("letter")], letter or _letter_elsewhere(typed, match, texts) or default]
        last = match.end("letter")
    return "".join(parts) + typed[last:]


# Every template text that reaches the operator on a card: the steps and their tolerances, the card name, the safety
# text, the defects and the tooling lines.
_TOOL_TEXTS = ("name", "parameters", "norm")


def card_texts(card: Mapping[str, Any] | None) -> list[str]:
    """The operator texts of a card (`card_end_phrases` touches exactly these)."""
    if not isinstance(card, Mapping):
        return []
    texts = [str(step.get(key) or "") for step in card.get("steps") or [] if isinstance(step, Mapping)
             for key in ("text", "tolerance")]
    texts += [str(card.get(key) or "") for key in ("name", "safety", "defects")]
    texts += [str(tool.get(key) or "") for tool in card.get("tooling") or [] if isinstance(tool, Mapping) for key in _TOOL_TEXTS]
    return texts


def _each_text(card: dict[str, Any], convert: Callable[[str], str]) -> dict[str, Any]:
    for step in card.get("steps") or []:
        if isinstance(step, dict):
            for key in ("text", "tolerance"):
                if isinstance(step.get(key), str):
                    step[key] = convert(step[key])
    for key in ("name", "safety", "defects"):
        if isinstance(card.get(key), str):
            card[key] = convert(card[key])
    for tool in card.get("tooling") or []:
        if isinstance(tool, dict):
            for key in _TOOL_TEXTS:
                if isinstance(tool.get(key), str):
                    tool[key] = convert(tool[key])
    return card


# A second end named by the letter alone («50 (А) / 80 (В) Н», «А 5 мм, В 7 мм», «В1») — read only beside the same line of a new
# build, never in a text on its own.
_BARE_SECOND_END = re.compile(r"(?<![\w.-])[ВБ](?=\d*(?![\w.-]))")


def as_built(card: dict[str, Any], built: Mapping[str, Any]) -> dict[str, Any]:
    """The texts of a hand-edited card in the words of the newly built one: a line (of a step, a tolerance, the safety text,
    the defects, a tooling line) that differs from a built line only by the letter of the second end takes the built line."""
    def alike(line: str) -> str:
        return _BARE_SECOND_END.sub("Б", line).strip()
    lines = {alike(line): line for text in card_texts(built) for line in text.split("\n") if _BARE_SECOND_END.search(line)}

    def convert(text: str) -> str:
        return "\n".join(lines.get(alike(line), line) if _BARE_SECOND_END.search(line) else line for line in text.split("\n"))
    return _each_text(card, convert)


def card_end_phrases(card: dict[str, Any] | None) -> dict[str, Any] | None:
    """`end_phrases` over every operator text of the card, in place (nothing while the letters are the old ones)."""
    if not isinstance(card, dict) or end_b() == LEGACY_B:
        return card
    return _each_text(card, end_phrases)


# «ДИ» as a word: not part of a longer word, a code («ДИ-1») or a number.
_DI = r"(?<![\w-])ДИ(?![\w-])"
# What a «по ДИ <чего>» of a machine is: its operating manual, not a datasheet.
_MANUAL_OBJECTS = r"станка|маркиратора|принтера"

# Every rule is a pattern and its replacement; the order matters (specific phrases before the plain word).
_Rule = tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]


def _absent(match: re.Match[str]) -> str:
    """«…, при отсутствии в ДИ — …»: the documentation was just named → «если в ней значения нет»."""
    before = match.string[: match.start()]
    sentence = re.split(r"[.!?]\s", before)[-1]
    named = re.search(_DI + r"|" + MAKER_DOCS + r"|руководству изготовителя", sentence)
    phrase = "если в ней значения нет" if named else f"если в {MAKER_DOCS} значения нет"
    if not before.strip() or before.rstrip().endswith((".", "!", "?")):
        return match.group("lead").replace(",", "") + phrase[0].upper() + phrase[1:]
    if before.rstrip().endswith((":", ";", "(")):
        return match.group("lead").replace(",", "") + phrase
    return ", " + phrase


def _start(match: re.Match[str]) -> str:
    """«ДИ материала» as a whole tolerance part → «по документации изготовителя материала»."""
    return f"{match.group(1)}по {MAKER_DOCS}"


_RULES: tuple[_Rule, ...] = (
    # The defects footer of every card.
    (re.compile(r"приоритет у КД и " + _DI + r" изготовителя"), f"приоритет у данных карты и {MAKER_DOCS}"),
    # «по документации изготовителя (ДИ) трубки», «… изготовителя трубки (ДИ)» — the abbreviation in brackets goes.
    (re.compile(r"(документаци[а-яё]*\s+изготовителя(?:\s+[а-яё]+)?)\s*\(\s*" + _DI + r"\s*\)"), r"\1"),
    # «при отсутствии в КД/ДИ — по ГОСТ…», «при отсутствии в КД — по ДИ контакта»: the card holds the КД values.
    (re.compile(r"при отсутствии в КД\s*/\s*" + _DI), "если значения нет в карте"),
    (re.compile(r"при отсутствии в КД(?=\s*—\s*по " + _DI + r")"), "если значения нет в карте"),
    # «по ДИ, при отсутствии в ДИ — по ГОСТ X» → «по документации изготовителя, если в ней значения нет — по ГОСТ X».
    (re.compile(r"(?P<lead>,?\s*)[Пп]ри отсутствии в " + _DI), _absent),
    # The documentation as the subject: «если ДИ разъёма не требует иного».
    (re.compile(r"([Ее]сли) " + _DI + r"(?: изготовителя)?"), r"\1 документация изготовителя"),
    (re.compile(r"(?<![\w-])([Сс]) " + _DI + r"(?: изготовителя)?"), r"\1 документацией изготовителя"),
    (re.compile(r"(?<![\w-])сверх " + _DI), f"сверх допустимого по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])вне " + _DI), f"вне допуска по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])диапазоне " + _DI), f"диапазоне по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])наладке " + _DI), f"наладке из {MAKER_DOCS}"),
    # «по КД / ДИ разъёма», «по КД, ДИ контакта» — one or the other, both.
    (re.compile(r"КД\s*/\s*(?=" + _DI + r")"), "КД или "),
    (re.compile(r"КД,\s*(?=" + _DI + r")"), "КД и "),
    # A maker named by its brand: «по ДИ Weipu» → «по документации Weipu».
    (re.compile(_DI + r"(?= [A-Z])"), "документации"),
    # A machine's settings come from its manual.
    (re.compile(r"([Пп]о) " + _DI + r" (" + _MANUAL_OBJECTS + r")(?![\w-])"), r"\1 руководству изготовителя \2"),
    # «ДИ материала» opening a tolerance part.
    (re.compile(r"(^|;\s*|\n)" + _DI + r"(?: изготовителя)?"), _start),
    # Everything else: «по ДИ контакта», «в ДИ», «не по ДИ» — the genitive / dative / prepositional form.
    (re.compile(_DI + r"(?: изготовителя)?"), MAKER_DOCS),
)

# «из входа «Полуфабрикат 2»» — the input slot of the old sheet, not a thing the operator can find.
_FROM_INPUT = re.compile(r"\s*из входа\s*[«\"]\s*Полуфабрикат\s*\d*\s*[»\"]")
KIT_TUBES = "из комплекта операции"
_WIRES_ENUM = re.compile(r"(?<![\w-])провода \(кабель, жгут\)")
_BRAID_ENUM = re.compile(r"(?<![\w-])оплётки \(ленты\)")
# The dead tolerance clause «2РМ — ГОСТ 23590-79, п. …»: that «; »-part only. Any other part naming a 2РМ / 2РМТ connector
# (the 389К.3 cards for these connectors, 17.12.2026) is real text and stays.
_TWO_RM = re.compile(r"\s*;?\s*(?<![\w-])2РМ\s*(?:[—–:-]\s*)?(?:по\s+)?ГОСТ\s+23590\s*[—–-]\s*79(?![\w-])[^;\n]*")


def maker_docs(text: str) -> str:
    """«ДИ» spelled out as the documentation (or the manual) of the maker it names."""
    if not text or "ДИ" not in text:
        return text
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def step_text(text: str, *, noun: str = "провода", tubes: str = "") -> str:
    """A step of the card: «ДИ», the input slot and the enumerations of what the tubes go on. `noun` — what the
    operation puts the tubes on («провода», «кабель», «жгут»), `tubes` — the tubes it receives, when known."""
    text = maker_docs(str(text or ""))
    if _FROM_INPUT.search(text):
        text = _FROM_INPUT.sub(" " + KIT_TUBES + (f" ({tubes})" if tubes else ""), text)
    text = _WIRES_ENUM.sub(noun, text)
    return _BRAID_ENUM.sub("оплётки или ленты", text)


def tolerance_text(text: str) -> str:
    """A step's tolerance: «ДИ» spelled out, the dead reference «2РМ — ГОСТ 23590-79…» dropped (any other part stays)."""
    text = maker_docs(str(text or ""))
    if _TWO_RM.search(text):
        text = _TWO_RM.sub("", text)
        text = re.sub(r"^\s*;\s*", "", text).strip()
    return text


def defects_text(text: str) -> str:
    """The defects block and its footer «приоритет у КД и ДИ изготовителя»."""
    return maker_docs(str(text or ""))


def _count(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number > 0 else None


def _plain(number: Decimal) -> str:
    return format(number.normalize(), "f").replace(".", ",")


def put_on_context(op: Mapping[str, Any] | None) -> tuple[str, str]:
    """(noun, tubes) of a tube put-on operation from its own data: a harness op puts them on the harness, a coax op on
    the cable, any other on the wires; the tubes — the materials it receives and how many per item."""
    if not isinstance(op, Mapping):
        return "провода", ""
    kind = str(op.get("type") or "")
    noun = "кабель" if kind.startswith("coax") else "жгут" if op.get("harness") else "провода"
    names: list[str] = []
    for item in op.get("shrinkMaterials") or []:
        if isinstance(item, Mapping):
            name = str(item.get("name") or item.get("art") or "").strip()
            if name and name not in names:
                names.append(name)
    if not names and str(op.get("tutName") or op.get("tutArt") or "").strip():
        names.append(str(op.get("tutName") or op.get("tutArt")).strip())
    if not names:
        return noun, ""
    count = _count(op.get("tutCount")) if kind in {"insTut", "coaxInsTut"} else None
    tubes = "; ".join(names)
    if count is not None:
        tubes += f" — {'всего ' if len(names) > 1 else ''}{_plain(count)} шт. на изделие"
    return noun, tubes


# ── «по КД» → the card's value, this card's table, «нет в карте» or «по чертежу» ──

ABSENT = "нет в карте"
DRAWING = "по чертежу"
CONNECTIONS = "по таблице присоединений этой карты"
MARKS = "по меткам этой карты"
# Filled by the builder after all operations are built (`etk_builder._tubes_on_numbers`): the operation that put the tubes on.
TUBES_ON = "‹операция надевания трубок›"
_KD = r"КД(?![\w-])"
_Fill = Callable[[re.Match[str], Mapping[str, Any]], str]


def _value(values: Mapping[str, Any], key: str) -> str:
    return str(values.get(key) or "").strip()


def _first_gap(values: Mapping[str, Any], key: str) -> bool:
    """«нет в карте» once per operation (coordinator 12.12): True the first time `key` is missing in this operation's card,
    False after it (`apply_card` keeps the set; a bare `kd_text` call always says it)."""
    said = values.get("_said")
    if not isinstance(said, set):
        return True
    if key in said:
        return False
    said.add(key)
    return True


def _or_absent(value: str, match: re.Match[str], values: Mapping[str, Any], key: str) -> str:
    """«180 мм» after the word it belongs to; without it «— нет в карте» closing the clause, «(нет в карте)» inside it —
    the first time in the operation; later — nothing."""
    if value:
        return " " + value
    if not _first_gap(values, key):
        return ""
    return f" — {ABSENT}" if re.match(r"\s*(?:[.;:]|$)", match.string[match.end():]) else f" ({ABSENT})"


def _cut_length(match: re.Match[str], values: Mapping[str, Any]) -> str:
    return f"{match.group('lead')} L{_or_absent(_value(values, 'cut'), match, values, 'cut')}"


def _side(values: Mapping[str, Any], key: str) -> str:
    value = _value(values, key)
    return f" — {value}" if value else f" — {ABSENT}" if _first_gap(values, key) else ""


def _cut_and_strip(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """«длину отрезка L, длину зачистки стороны А (под контакт) и стороны В (под лужение) по КД» → each with its number."""
    cut = _value(values, "cut")
    head = f"L {cut}" if cut else f"L ({ABSENT})" if _first_gap(values, "cut") else "L"
    text = f"длину отрезка {head}, длину зачистки стороны А{match.group('na') or ''}{_side(values, 'stripA')}"
    if match.group("b"):
        text += f", стороны {end_b()}{match.group('nb') or ''}{_side(values, 'stripB')}"
    return text


def _strip_for(values: Mapping[str, Any], sides: str) -> str:
    """«под зачистку стороны А 5 мм, стороны В 7 мм»: what the card says of the strip the machine mode serves. `sides` —
    «А», «В» or «АВ» (which ends, not the letters shown: the second end is named by `end_b`)."""
    parts = [f"стороны {end_b() if label == 'В' else label} {_value(values, key)}"
             for label, key in (("А", "stripA"), ("В", "stripB")) if label in sides and _value(values, key)]
    return f" под зачистку {', '.join(parts)}" if parts else ""


def _strip_mode(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """STRIP_WIRE: «задать длину зачистки и вид снятия — полное … — по КД». The card has the length (missing — a real gap);
    it has no «вид снятия» field: the operator sets it by the trial pieces."""
    length = _value(values, "strip")
    text = f"задать длину зачистки {length}" if length else (
        f"задать длину зачистки ({ABSENT})" if _first_gap(values, "strip") else "задать длину зачистки")
    return f"{text} и вид снятия по пробным образцам: {match.group('what')}"


def _mode(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """«режим снятия изоляции по КД» — the card model has no mode field: it names the strip it serves, the operator sets
    the mode by the trial pieces (never «нет в карте»)."""
    sides = "В" if match.group("side") else "АВ"
    return f"режим{match.group('what') or ''}{_strip_for(values, sides)} по пробным образцам"


def _cores(match: re.Match[str], values: Mapping[str, Any]) -> str:
    core = _value(values, "core")
    if core:
        return f"Зачистить жилы на длину {core}"
    return f"Зачистить жилы, если их зачистка задана (длина — {ABSENT})" if _first_gap(values, "core") \
        else "Зачистить жилы, если их зачистка задана"


def _tubes_order(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """INS_TUT step 1 (the tubes are already named after «из комплекта операции» by `step_text`)."""
    if _value(values, "tubes"):
        return f"; порядок — {DRAWING}"
    if _first_gap(values, "tubes"):
        return f": типоразмер, цвет и количество — {ABSENT}; порядок — {DRAWING}"
    return f"; порядок — {DRAWING}"


def _tubes_check(match: re.Match[str], values: Mapping[str, Any]) -> str:
    tubes = _value(values, "tubes")
    if tubes:
        return f"{tubes}; порядок — {DRAWING}"
    if _first_gap(values, "tubes"):
        return f"количество, типоразмер и цвет — {ABSENT}; порядок — {DRAWING}"
    return f"количество, типоразмер и цвет — как надеты; порядок — {DRAWING}"


def _tube_pieces(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """«отрезки ТУТ на каждый провод — по КД» → «отрезки ТУТ (ТУТ 6/3 — 2 шт. на изделие) на каждый провод»; put on
    in an earlier operation → «(надеты на провода в операции 03)»; none anywhere → «— если они есть в составе операции»."""
    what = match.group("what")
    # «(если предусмотрен …)» после «отрезок ТУТ»: когда трубка названа, надета раньше или условие сказано словами
    # «если он есть в составе операции» — вторая скобка с условием лишняя.
    mid = re.sub(r"\s*\(если предусмотрен[^)]*\)|,?\s*если предусмотрен[^—.;)]*", "", match.group("mid")).rstrip()
    one = what.lower().startswith("отрезок")
    tubes = _value(values, "tubes")
    if tubes:
        return f"{what} ({tubes}){mid}"
    if values.get("tubesOn"):
        return f"{what} ({'надет на провод' if one else 'надеты на провода'} в операции {TUBES_ON}){mid}"
    return f"{what}{mid} — если {'он есть' if one else 'они есть'} в составе операции"


def _connections(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """Always this card's table: a missing pinout is said once by the sheet («Распиновки нет в карте») and the build
    warning, not in every step (coordinator 12.12)."""
    return f"{match.group('lead')}{CONNECTIONS}"


def _kit_and_connections(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """«Сверить обозначение корпуса и контактов с КД и таблицей присоединений» → the articles of this operation."""
    parts = [f"{label} {value}" for label, value in (("корпус", _value(values, "housing")),
                                                    ("контакты", _value(values, "contacts"))) if value]
    if not parts:
        return "с чертежом и таблицей присоединений этой карты"
    return f"с комплектующими этой карты ({'; '.join(parts)}) и таблицей присоединений"


def _marks(match: re.Match[str], values: Mapping[str, Any]) -> str:
    """Mark texts: this card's marks when it lists them, otherwise the drawing."""
    if not values.get("marks"):
        return f"{match.group('lead')}{match.group('dash') or ''}{DRAWING}"
    return f"{match.group('lead')}{match.group('dash') or ''}{MARKS}"


def _marks_match(match: re.Match[str], values: Mapping[str, Any]) -> str:
    return f"{match.group('lead')} {'этой карте' if values.get('marks') else 'чертежу'}"


def _wrap_length(match: re.Match[str], values: Mapping[str, Any]) -> str:
    wrap = _value(values, "wrap")
    return f"длиной {wrap}" if wrap else f"по длине участка ({ABSENT})"


def _absent_in_card(match: re.Match[str]) -> str:
    """«при отсутствии в КД», «При отсутствии усилия в КД и ТИ» → «если значения нет в карте», «Если усилия нет в карте»."""
    what = (match.group("what") or "значения ").strip()
    word = "Если" if match.group(0)[0] == "П" else "если"
    return f"{word} {what} нет в карте"


_OVERLAP = re.compile(r"(?<!и )нахлёст — по " + _KD)


def _fixed(value: str) -> _Fill:
    return lambda match, values: match.expand(value)


# Rules with the operation's data — order matters (the combined cut + strip before the plain cut length).
_KD_DATA: tuple[tuple[re.Pattern[str], _Fill], ...] = (
    (re.compile(r"длину отрезка L, длин[уы] зачистки сторон[ыа]? А(?P<na> \([^)]*\))?"
                r"(?P<b> и (?:стороны )?В(?P<nb> \([^)]*\))?)? по " + _KD), _cut_and_strip),
    (re.compile(r"(?P<lead>длин[уа] отрезка|на длину) L по " + _KD), _cut_length),
    (re.compile(r"(?P<side>на стороне В — )?режим(?P<what> снятия изоляции)? по " + _KD),
     lambda match, values: (match.group("side") or "") + _mode(match, values)),
    (re.compile(r"задать длину зачистки и вид снятия — (?P<what>[^—]+?) — по " + _KD), _strip_mode),
    (re.compile(r"(?P<lead>длину зачистки) (?:по|согласно) " + _KD),
     lambda match, values: f"{match.group('lead')}{_or_absent(_value(values, 'strip'), match, values, 'strip')}"),
    (re.compile(r"(?P<lead>оболочк[а-яё]* кабеля|концы проводов) на длину по " + _KD),
     lambda match, values: f"{match.group('lead')} на длину{_or_absent(_value(values, 'strip'), match, values, 'strip')}"),
    (re.compile(r"Зачистить жилы на длину по " + _KD + r", если зачистка жил задана в (?:" + _KD + r"|эскизе операции)"),
     _cores),
    (re.compile(r"по длине участка по " + _KD), _wrap_length),
    (re.compile(r": типоразмер, цвет, количество и порядок — согласно " + _KD), _tubes_order),
    (re.compile(r"количество, типоразмер, цвет и порядок — по " + _KD), _tubes_check),
    (re.compile(r"(?P<what>отрез(?:ки|ок) ТУТ(?: \(ТТК\))?)(?P<mid>[^.;]*?),?\s+—\s+по " + _KD), _tube_pieces),
    # This card's connection table (the sheet draws it with the pinout).
    (re.compile(r"(?P<lead>)по (?:таблице (?:при)?соединений|(?:порядку )?распиновк[еи]|назначению каналов) " + _KD),
     _connections),
    (re.compile(r"(?P<lead>площадк[уи] )(?:по|согласно) " + _KD), _connections),
    (re.compile(r"(?P<lead>соответствие )распиновке " + _KD),
     _fixed("соответствие таблице присоединений этой карты")),
    (re.compile(r"(?P<lead>(?:[Рр]аспиновк[аи]|[Пп]олярность(?: «\+»/«−»)?(?: каждой пули)?|назначение каналов|цвета проводов)"
                r"(?: и ключ)? —? ?)по " + _KD), _connections),
    (re.compile(r"(?P<lead>(?:контактам|полюсам) )по " + _KD), _connections),
    (re.compile(r"с " + _KD + r" и таблицей присоединений"), _kit_and_connections),
    # Marks: the texts this card lists.
    (re.compile(r"(?P<lead>(?:тексты маркировки|носитель маркировки|[Пп]роверить маркировку|типоразмер и цвет|[Тт]екст(?: \([^)]*\))?"
                r"(?: и цвет)?|текст пробного отрезка|с текстом) )(?P<dash>— )?по " + _KD), _marks),
    (re.compile(r"(?P<lead>(?:[Тт]екст(?: \([^)]*\))?|мест[а-яё]* меток|маркировка) соответству[а-яё]+) " + _KD),
     _marks_match),
    # The overlap of a tube: the card model has no field for it — the drawing.
    (_OVERLAP, _fixed(f"нахлёст — {DRAWING}")),
    # Twisting: the pairs and the pitch are the card's own (‹провода›, ‹шаг›).
    (re.compile(r"для свивки согласно " + _KD + r":"), _fixed("для свивки:")),
    (re.compile(r"шаг в " + _KD + r" не задан"), _fixed("шаг в карте не задан")),
)

# Everything else «КД» says is the drawing (class «по чертежу») or a missing value (class «нет в карте»).
_KD_WORDS: tuple[_Rule, ...] = (
    (re.compile(r"(?P<p>[Пп]о|[Сс]) ЭТК\s*/\s*" + _KD),
     lambda match: "по этой карте" if match.group("p").lower() == "по" else "с этой картой"),
    # «по MA_AMV003 / КД» — a drawing code and the drawing: «по MA_AMV003 или чертежу».
    (re.compile(r"(?P<code>(?<![\w-])[A-Za-z][\w.-]*\d[\w.-]*)\s*/\s*" + _KD), r"\g<code> или чертежу"),
    (re.compile(r"в ЭТК\s*/\s*" + _KD), "в этой карте"),
    (re.compile(r"ЭТК\s*/\s*" + _KD), "этой карты"),
    (re.compile(r"[Пп]ри отсутствии (?P<what>[а-яё]+ )?в " + _KD + r"(?: и ТИ)?"), _absent_in_card),
    (re.compile(r"(?<![\w-])сверх " + _KD), "сверх допустимого по чертежу"),
    (re.compile(r"(?<![\w-])вне " + _KD), "вне допуска по чертежу"),
    (re.compile(r"(?<![\w-])(короче|длиннее|меньше|больше|шире|уже) " + _KD), r"\1, чем на чертеже"),
    (re.compile(r"(?<![\w-])в " + _KD + r" или (?=документаци)"), "на чертеже или в "),
    (re.compile(r"не более чем по " + _KD), "не более допустимого по чертежу"),
    (re.compile(r"не ниже " + _KD + r" или ТИ"), "не ниже значения на чертеже или в ТИ"),
    (re.compile(r"([Ее]сли|допускает ли) " + _KD), r"\1 чертёж"),
    (re.compile(r"(предусмотрен[аоы]?) " + _KD), r"\1 чертежом"),
    (re.compile(r"(соответстви[ея] [^.;:,]{0,40}?|соответству[а-яё]+) " + _KD), r"\1 чертежу"),
    (re.compile(r"(?<![\w-])в " + _KD), "на чертеже"),
    (re.compile(r"(?<![\w-])Согласно " + _KD), "По чертежу"),
    (re.compile(r"(?<![\w-])(?:по|согласно) " + _KD), DRAWING),
    (re.compile(r"(?<![\w-])По " + _KD), "По чертежу"),
    (re.compile(r"(?<![\w-])([Сс]) " + _KD), r"\1 чертежом"),
    (re.compile(r"(?<![\w-])и " + _KD + r"(?=[;.,]|$)"), "и чертёж"),
    # «по рисунку КД», «по варианту КД», «при требовании КД» — the drawing's.
    (re.compile(r"(?<=[а-яё)]) " + _KD), " чертежа"),
)


def kd_text(text: str, values: Mapping[str, Any] | None = None) -> str:
    """A step's «по КД» (after `step_text`): the card's value, this card's table, «нет в карте» or «по чертежу».
    `values` — what the operation's data says (the builder's `_wording_values`): cut, stripA/stripB, strip, core, wrap,
    tubes, tubesOn, marks, housing, contacts; an empty one — the card lacks it."""
    if not text or "КД" not in text:
        return text
    values = values or {}
    # A name in quotes («Метки по КД» — the sheet's own table) is a name, not a reference: kept as it is.
    names = _QUOTED_KD.findall(text)
    text = _QUOTED_KD.sub("\0", text)
    for pattern, fill in _KD_DATA:
        text = pattern.sub(lambda match, fill=fill: fill(match, values), text)
    for pattern, replacement in _KD_WORDS:
        text = pattern.sub(replacement, text)
    for name in names:
        text = text.replace("\0", name, 1)
    return text


_QUOTED_KD = re.compile(r"«[^«»]*" + _KD + r"[^«»]*»")


_STRIP_TOLERANCE = re.compile(r"L зачистки — по " + _KD + r"(?![,;:]?\s*(?:при|если))")
# The cable's strip lengths and the cores' strip: the card's value when it has it.
_CABLE_TOLERANCE = re.compile(r"(?P<label>L (?:разделки|оболочки)) — по " + _KD)
_CORE_TOLERANCE = re.compile(r"(?P<label>L зачистки жил) — по " + _KD)
# A tolerance part that only says where to look: «по КД», «По КД / ЭТК», the unfilled «[L КД] мм» — no information.
_VAGUE_PART = re.compile(r"(?:(?:по|согласно)\s+)?(?:\[L\s*" + _KD + r"\](?:\s*мм)?|(?:" + _KD + r"|ЭТК)"
                         r"(?:\s*(?:/|,|или|и)\s*(?:" + _KD + r"|ЭТК))*)\.?", re.IGNORECASE)
# «по КД, при отсутствии — …» / «по КД, если значения нет в карте — …»: the reference goes, its condition stays.
_LEADING_KD = re.compile(r"^(?:по|согласно)\s+" + _KD + r"\s*,\s*(?=\S)", re.IGNORECASE)
_CLASS_KD = re.compile(r"(?<![\w-])класс(?:\s*—)?\s+по " + _KD)


def kd_plain(text: str) -> str:
    """«КД» where no operation value exists (defects, tooling, a tolerance part): «по чертежу», «этой карты», «на чертеже»;
    quoted names stay."""
    if not text or "КД" not in text:
        return text
    names = _QUOTED_KD.findall(text)
    text = _QUOTED_KD.sub("\0", text)
    for pattern, replacement in _KD_WORDS:
        text = pattern.sub(replacement, text)
    for name in names:
        text = text.replace("\0", name, 1)
    return text


def _top_level_parts(text: str) -> list[tuple[str, str]]:
    """(separator before, part): the tolerance split at «; » and line breaks outside the brackets."""
    parts: list[tuple[str, str]] = []
    depth, start, sep = 0, 0, ""
    index = 0
    while index < len(text):
        char = text[index]
        depth = max(depth + (char in "([") - (char in ")]"), 0)
        if depth == 0 and (char == "\n" or (char == ";" and text[index + 1:index + 2].isspace())):
            parts.append((sep, text[start:index]))
            end = index + 1
            while end < len(text) and text[end] in " \t" and char == ";":
                end += 1
            sep, start, index = ("\n" if char == "\n" else "; "), end, end
            continue
        index += 1
    parts.append((sep, text[start:]))
    return parts


def _tolerance_part(part: str) -> str:
    part = part.strip()
    if not part or _VAGUE_PART.fullmatch(part):
        return ""
    part = _LEADING_KD.sub("", part)
    part = _CLASS_KD.sub(f"класс — {DRAWING}", part)
    return kd_plain(part).strip()


def kd_tolerance(text: str, values: Mapping[str, Any] | None = None) -> str:
    """A step's tolerance without «КД» (owner 12.12.2026): the strip length, the cable's lengths and the overlap the card
    knows (or not); «при отсутствии в КД» → «если значения нет в карте»; a bare «по КД» → nothing; «по КД; <иное>» → the other
    alone; «класс по КД» → «класс — по чертежу»; what only the drawing gives → «по чертежу». Standards references stay."""
    if not text or "КД" not in text:
        return text
    values = values or {}
    strip, core = _value(values, "strip"), _value(values, "core")
    if strip:
        text = _STRIP_TOLERANCE.sub(f"L зачистки — {strip}", text)
        text = _CABLE_TOLERANCE.sub(lambda match: f"{match.group('label')} — {strip}", text)
    if core:
        text = _CORE_TOLERANCE.sub(f"L зачистки жил — {core}", text)
    text = _OVERLAP.sub(f"нахлёст — {DRAWING}", text)
    text = re.sub(r"[Пп]ри отсутствии (?P<what>[а-яё]+ )?в " + _KD + r"(?: и ТИ)?", _absent_in_card, text)
    text = re.sub(r"(?<![\w-])при отсутствии(?= —)", "если значения нет в карте", text)
    names = _QUOTED_KD.findall(text)
    text = _QUOTED_KD.sub("\0", text)
    kept = [(sep, done) for sep, part in _top_level_parts(text) if (done := _tolerance_part(part))]
    text = "".join((sep if index else "") + part for index, (sep, part) in enumerate(kept))
    for name in names:
        text = text.replace("\0", name, 1)
    return text


def apply_card(card: dict[str, Any] | None, op: Mapping[str, Any] | None = None,
               values: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """The card filled from a template, its words fixed in place (steps, tolerances, defects, safety, tooling).
    `values` — the operation's data for «по КД» (`kd_text`); the tubes default to what `put_on_context` finds. With the
    letters А/Б (`end_letters`) the end phrases of every operator text — steps, tolerances, name, safety, defects, tooling —
    name the second end «Б» (`card_end_phrases`)."""
    if not isinstance(card, dict):
        return card
    noun, tubes = put_on_context(op)
    values = {**(values or {}), "_said": set()}
    tubes = str(values.get("tubes") or tubes)
    values["tubes"] = tubes
    for step in card.get("steps") or []:
        if isinstance(step, dict):
            step["text"] = kd_text(step_text(step.get("text") or "", noun=noun, tubes=tubes), values)
            step["tolerance"] = kd_tolerance(tolerance_text(step.get("tolerance") or ""), values)
    for key in ("defects", "safety"):
        if isinstance(card.get(key), str):
            card[key] = kd_plain(defects_text(card[key]))
    for tool in card.get("tooling") or []:
        if isinstance(tool, dict):
            for key in ("name", "parameters", "norm"):
                if isinstance(tool.get(key), str):
                    tool[key] = kd_plain(maker_docs(tool[key]))
    return card_end_phrases(card)
