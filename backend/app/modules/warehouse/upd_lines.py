"""Item rows of a paper УПД read by OCR (owner 23.10.2026, first real scan: «не считал артикул из наименования, не
считал кол-во в наименовании и не умножил на кол-во бухт — нужно прям поработать»).

Works on the plain text tesseract gives (`receipt_ocr`, psm 6), not on its word boxes: the same text comes from a PDF
text layer too, and an item row of a УПД is recognisable by its own shape — `[код] № наименование … ОКЕИ ед. кол-во
цена …` — so the columns are found by that shape, not by pixel positions that change with every form and scan.

* A row: an optional supplier code (column «Код товара», `00-00042353`), the row number, the start of the name, the
  OKEI unit code (796, 006, …) with the unit word, the quantity («3,000»). OCR noise around them is skipped: «|», «!»,
  «‚», «}», «--» of the empty «Код вида товара» column.
* The name wraps onto the next lines; they are glued until the next row, a blank line or the end of the table.
  What other columns leave on those lines is dropped: «— акциза» / «|| акциза 923» (the «без акциза» column, the end
  of a customs number), a customs number «10620010/220426/5063», lone OCR marks.
* The pack the name says in words — «(в рулоне 100 м)», «в бухте 305 м», «упаковка 6000 шт», «уп. 100 шт»,
  «100 шт/уп», «##6000» — turns invoiced pieces into what lies on the shelf: 3 шт × 100 м = 300 м. An invoice already
  in the pack's unit (305 м of a cable «в бухте 305 м») is not multiplied. A size form «9мм*16м» is no pack (owner
  26.10: tape stays in rolls / шт, «Тр-I090EW» 2 шт stays 2 шт): it only keeps the roll length out of the article.
* The article is the maker / series code of the name («МТ-2К», «Тр-I090EW») with OCR fixes (W read as «\\М/» or
  «\\\\/», I as 1 when the digits after it spell the tape width, Cyrillic look-alikes in a Latin part, O / l between
  digits); a series code (fewer than 3 digits) takes the size and colour of the name: «МТ-2К 6,4/3,2 белая».
  `snap_articles` then replaces it with the known article it is (stock, purchasing, reference DB).
* The seller's «XHP-4@JST» is article «XHP-4» of maker «JST» (`_split_maker`) on every path to «Поставка», the rows
  taken from the purchasing registry too (`split_row`).

Pure: no I/O."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

from app.shared.article_key import mark_fractions
from app.shared.article_maker import normalize_maker, split_article_maker
from app.shared.doc_reader.quantities import RowCheck, RowMoney, check_rows

from .word_search import article_key, fold

SOURCE = "скан УПД"
_SPACES = re.compile("[\xa0 -​  　]")
_DASHES = re.compile("[‐-―−]")

# OKEI codes of the units a shop delivery comes in → the unit the warehouse writes.
OKEI = {
    "796": "шт", "657": "шт", "006": "м", "018": "м", "055": "м2", "778": "упак", "736": "рул", "166": "кг",
    "163": "г", "839": "компл", "704": "набор", "715": "пар", "112": "л", "625": "лист",
}
_UNIT_WORDS = (
    ("шт", "шт"), ("упак", "упак"), ("уп", "упак"), ("рул", "рул"), ("бух", "бух"), ("компл", "компл"),
    ("к-т", "компл"), ("набор", "набор"), ("кг", "кг"), ("пар", "пар"), ("лист", "лист"), ("м2", "м2"),
    ("пог", "м"), ("м", "м"), ("г", "г"), ("л", "л"),
)
_UNIT = r"(?P<unit>шт|упак|уп|рул|бух|компл|к-т|набор|кг|пар|лист|пог\.?\s?м|м2|м|г|л)\.?(?![А-Яа-яЁё0-9])"
# 1С prints the quantity with three decimals («3,000», «1 000,000»); a bare integer is taken only when that fails.
_QTY = r"(?P<qty>\d{1,3}(?:\s\d{3})*,\d{3}|\d+(?:[,.]\d{1,3})?)(?=[\s|!\]}]|$)"
_HEAD = r"^\s*(?:(?P<code>[0-9A-ZА-ЯЁ][0-9A-ZА-ЯЁ./_-]*\d[0-9A-ZА-ЯЁ./_-]*)\s+)?(?P<no>\d{1,3})(?!\d)\s*[|!\]\[]?\s*"
_ROW = re.compile(
    _HEAD + r"(?P<name>\S.*?)[\s|!\]\-]+(?P<okei>" + "|".join(OKEI) + r")(?=[\s|!\]])[\s|!\]]*(?:" + _UNIT
    + r")?[\s|!\]‚,'`’]*" + _QTY
)
# A form without the OKEI column: the unit word and a quantity in 1С's «3,000» shape.
_ROW_NO_OKEI = re.compile(
    _HEAD + r"(?P<name>\S.*?)[\s|!\]\-]+" + _UNIT + r"[\s|!\]‚,'`’]+(?P<qty>\d{1,3}(?:\s\d{3})*,\d{3})(?=[\s|!\]}]|$)"
)
_TABLE_END = re.compile(
    r"Всего\s+к\s+оплате|Итого|Товар\s*\(груз\)|Основание\s+передачи|Данные\s+о\s+транспорт|Руководитель|"
    r"Главный\s+бухгалтер|Индивидуальный\s+предприниматель|Наименование\s+товара|Код\s+товара|Универсальный|"
    r"Счет-фактура|Счёт-фактура|Продавец|Покупатель",
    re.I,
)
_MAX_WRAPPED = 6
# Other columns on a wrapped name line: «- акциза», «- i акциза», «|| акциза 923» and all after it; a customs number.
_EXCISE = re.compile(r"\s*(?:[|!]+\s*)?(?:-+\s*)?(?:(?<!\S)[A-Za-z|]\s+)?(?:б[еe]з\s*)?акциз.*$", re.I)
_CUSTOMS = re.compile(r"\s*\d{8}/\d{6}/\d{3,}.*$")
_EDGES = re.compile(r"^[\s|!_~:;,.\-—]+|[\s|!_~:;,\-—]+$")
_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")

_NUM = r"\d+(?:[.,]\d+)?"
_PACKS = (
    # «(в рулоне 100 м)», «в бухте 305 м», «(рулон 50 м)», «катушка 500 м»
    (re.compile(
        r"\(?\s*(?:в\s+)?(?P<kind>рулон|бухт|катушк|бобин|барабан)[а-яё]*\s*(?:по\s*)?(?P<n>" + _NUM + r")\s*"
        r"(?P<u>м|шт|кг)\.?(?![а-яёa-z])\s*\)?", re.I), None),
    # «9мм*16м», «12мм x 16м», «9мм16м» (the «*» lost by OCR): the length after the width, a roll
    (re.compile(r"(?P<w>" + _NUM + r")\s*мм\s*[*xх×X]?\s*(?P<n>" + _NUM + r")\s*(?P<u>м)(?![а-яёa-z])", re.I), "рул."),
    # «упаковка 6000 шт», «упак. по 100 шт», «уп. 100 шт»
    (re.compile(r"(?:упаковк[аеиу]|упак\.?|уп\.?)\s*(?:по\s*)?(?P<n>\d[\d ]*?)\s*(?P<u>шт|м)\.?(?![а-яё])", re.I),
     "уп."),
    # «(100 шт/уп)»
    (re.compile(r"(?P<n>\d[\d ]*?)\s*(?P<u>шт|м)\.?\s*/\s*уп", re.I), "уп."),
    # «##6000»
    (re.compile(r"##\s*(?P<n>\d+)(?P<u>)"), "уп."),
)
_KINDS = {"рулон": "рул.", "бухт": "бух.", "катушк": "кат.", "бобин": "боб.", "барабан": "бар."}
_PACKAGED = {"шт", "упак", "рул", "бух", "компл", "набор"}

# W read as «\М/», «\\/», «\/\/», «VV» right after a letter or digit of a code.
_W = re.compile(r"(?<=[0-9A-Za-zА-Яа-яЁё])(?:\\\\/|\\[МMNИ]/|\\/\\/|VV)")
_TOKEN = re.compile(r"[^\s,;«»\"()]+")
_UNIT_SUFFIX = re.compile(r"(?<=\d)(?:мм|см|м|шт|кг|г|mm|cm|m)")
_SIZE_ONLY = re.compile(r"[\d,./*xх×X²]+")
# A maker's number with no letter in it («89709@MOLEX», «174047-2@TYCO», «1-1318853-3»): a code too, before «@MAKER».
_MAKER_NUMBER = re.compile(r"\d{5,}(?:-\d{1,4})?|\d-\d{5,}-\d")
_TO_LATIN = str.maketrans("АВЕКМНОРСТХУаеорсху", "ABEKMHOPCTXYaeopcxy")
_SIZE = re.compile(r"(?<![\d,.])(\d+(?:[,.]\d+)?(?:\s*[/xх×*]\s*\d+(?:[,.]\d+)?)+)\s*(?:мм|mm)?(?![а-яёa-z])", re.I)
_ONE_SIZE = re.compile(r"(?<![\d,./])(\d+(?:[,.]\d+)?)\s*(?:мм|mm)(?![а-яёa-z])", re.I)
_WIDTH = re.compile(r"(\d+(?:[,.]\d+)?)\s*мм", re.I)
_COLOUR = re.compile(
    r"^\s*,?\s*((?:бел|ч[её]рн|красн|син|зел[её]н|ж[её]лт|прозрачн|сер|оранжев|коричнев|фиолетов|голуб|розов)"
    r"[а-яё]*)", re.I,
)


@dataclass(frozen=True)
class UpdLine:
    """One item row: what to put on stock. `quantity` / `unit` — after the pack; `packs` × `pack` — how it came
    («3» × «100 м», `pack_kind` «рул.»); the invoiced figures stay in `invoice_quantity` / `invoice_unit`."""

    article: str
    name: str
    quantity: Decimal | None  # None — the quantity could not be read (the row stays, the storekeeper types it)
    unit: str
    invoice_quantity: Decimal | None
    invoice_unit: str
    packs: Decimal | None = None
    pack: str = ""
    pack_kind: str = ""
    supplier_code: str = ""
    source: str = SOURCE
    colour: str = ""  # the colour word the article took from the name — the snap tries the article without it too
    number: str = ""  # «№ п/п» of the row (the page merge tells a repeated sheet from a new row by it)
    # What a model made of the printed name (owner 26.10.2026): our short name (type + main parameters), the item type
    # of the stock dictionary, the maker. `name` stays the name as printed (it goes to the lot's «Наим. по УПД»).
    short_name: str = ""
    item_type: str = ""
    manufacturer: str = ""
    # What the storekeeper checks on this row before accepting it (`doc_reader.quantities`): the number is shown to him,
    # never put into the quantity by itself.
    check: str = ""
    # The invoiced quantities that fit the row's sum as well as the one read («960…1043»), when there are several.
    fits: tuple[float, float] | None = None
    # Read off plain text without a price and a sum: nothing on the row says whether the quantity is right.
    unpriced: bool = False
    # The maker stood after «@» in the document («XHP-4@JST»): it is the document's, the screen does not let a known
    # lot or the reference DB replace it.
    maker_printed: bool = False


def with_check(line: UpdLine, check: RowCheck) -> UpdLine:
    return replace(line, check=check.text, fits=check.fits) if check.text or check.fits else line


# What stands after the quantity in a row of the form: price, sum without VAT, «без акциза», the rate, VAT, sum with VAT.
_MONEY = re.compile(r"(?<![\d,.])\d{1,3}(?: \d{3})*[.,]\d{2,4}(?![\d,.])|(?<![\d,.])\d+[.,]\d{2,4}(?![\d,.])")
_RATE = re.compile(r"(?<!\d)(\d{1,2})\s*%")


def _row_money(row: re.Match, quantity: Decimal | None) -> RowMoney:
    """The price and the sums of a row of plain text; fewer than two numbers after the quantity say nothing."""
    tail = row.string[row.end():]
    rate = _RATE.search(tail)
    money = [float(_number(found.group())) for found in _MONEY.finditer(tail)]
    if len(money) < 2:
        return RowMoney(float(quantity) if quantity else None, None, None, None)
    gross = money[-1] if rate and len(money) >= 4 else None
    return RowMoney(float(quantity) if quantity else None, money[0], money[1], gross, rate[1] if rate else "")


def number_text(value: Decimal | None) -> str:
    """300.000 → «300», 2.5 → «2.5»; None → «»."""
    if value is None:
        return ""
    text = format(value.normalize(), "f")
    return text


def _number(text: str) -> Decimal | None:
    try:
        value = Decimal(re.sub(r"\s", "", text).replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _unit(word: str | None, okei: str | None) -> str:
    word = (word or "").casefold()
    for stem, unit in _UNIT_WORDS:
        if word.startswith(stem):
            return unit
    return OKEI.get(okei or "", "шт")


def unit_of(text: str | None) -> str:
    """The unit a model read off the УПД («шт», «м», «упак.», «796») as the warehouse writes it; an unknown word stays
    as printed, nothing — «шт»."""
    word = " ".join(str(text or "").split()).strip(" .")
    if not word:
        return "шт"
    if word in OKEI:
        return OKEI[word]
    folded = word.casefold()
    return next((unit for stem, unit in _UNIT_WORDS if folded.startswith(stem)), word[:16])


def _row(line: str):
    return _ROW.match(line) or _ROW_NO_OKEI.match(line)


def _wrapped_part(line: str) -> str:
    """A wrapped name line without what the other columns leave on it."""
    line = _CUSTOMS.sub("", _EXCISE.sub("", line))
    return _EDGES.sub("", line)


def _glue(parts: list[str]) -> str:
    name = ""
    for part in parts:
        if not part:
            continue
        if name.endswith("-") and part[:1].islower() and name[-2:-1].isalpha():
            name = name[:-1] + part  # «термоусажи-» + «ваемая»
        else:
            name = f"{name} {part}" if name else part
    name = re.sub(r"\s+", " ", name)
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", name)).strip()


@dataclass(frozen=True)
class _Pack:
    size: Decimal
    unit: str
    kind: str
    explicit: bool  # said in words («упаковка», «в рулоне») rather than read off a width × length
    span: tuple[int, int]  # what of the name is the pack (the length only for a width × length: the width is a size)


def find_pack(name: str) -> _Pack | None:
    """The pack the name names: «(в рулоне 100 м)» → 100 м, рул.; «9мм*16м» → 16 м; «##6000» → 6000 шт."""
    for pattern, kind in _PACKS:
        found = pattern.search(name)
        if found is None:
            continue
        size = _number(found["n"])
        if not size or size <= 0:
            continue
        unit = (found["u"] or "шт").casefold()
        if kind is None:
            stem = next(stem for stem in _KINDS if found["kind"].casefold().startswith(stem))
            kind = _KINDS[stem]
        tape = "w" in pattern.groupindex
        span = (found.start("n"), found.end()) if tape else found.span()
        return _Pack(size=size, unit=unit, kind=kind, explicit=not tape, span=span)
    return None


# «…, 100 шт (VLnhv-6.0-12(100))» invoiced in «упак»: the pieces a pack holds, said without «упаковка»
_PIECES = re.compile(r"(?<![\d.,])(?P<n>\d[\d ]*?)\s*шт\.?(?![а-яёa-z])", re.I)


def _pieces_in_pack(name: str) -> _Pack | None:
    """Packs of a name that counts pieces (26.10.2026: 7 упак «НШВ 6,0-12, 100 шт» are 700 шт on the shelf)."""
    found = _PIECES.search(name)
    size = _number(found["n"]) if found else None
    if found is None or not size or size <= 1:
        return None
    return _Pack(size=size, unit="шт", kind="уп.", explicit=True, span=found.span())


def _apply_pack(quantity: Decimal | None, unit: str, pack: _Pack | None) -> tuple[Decimal | None, str, Decimal | None]:
    """(quantity, unit, packs) on the shelf. Pieces / rolls / packs of a pack in another unit are multiplied; pieces of
    a pack in pieces only when fewer were invoiced than one pack holds (2 шт «упаковка 6000 шт» → 12000 шт, 150 шт «уп.
    100 шт» stay 150); metres of a pack in metres stay, their count of packs shown when whole."""
    if pack is None or quantity is None:
        return quantity, unit, None
    if unit in _PACKAGED and (pack.unit != unit or (unit == "шт" and pack.explicit and quantity < pack.size)):
        return quantity * pack.size, pack.unit, quantity
    if pack.unit == unit and quantity % pack.size == 0:
        return quantity, unit, quantity / pack.size
    return quantity, unit, None


def _is_size(token: str) -> bool:
    return bool(_SIZE_ONLY.fullmatch(_UNIT_SUFFIX.sub("", token)))


def _is_code(token: str) -> bool:
    if token.isdigit():
        return len(token) >= 6  # Molex 0430250600
    if len(token) < 2 or _is_size(token):
        return False
    digits = sum(char.isdigit() for char in token)
    letters = _LETTER.findall(token)
    if digits and letters:
        return True
    head, separator, tail = token.partition("-")
    return bool(separator and any(c.isupper() for c in head) and any(c.isupper() for c in tail))


def _score(token: str) -> int:
    return (2 * ("-" in token) + bool(_LETTER.match(token)) + any(c.isupper() for c in token)
            + (len(token) >= 4))


def _fix_code(token: str, name: str) -> str:
    """OCR fixes inside a code: Cyrillic look-alikes in a Latin part, O / l / I between digits, and a leading «1» that
    is the letter I when the digits after it spell the width of the name («Тр-1090EW … 9мм» → «Тр-I090EW»)."""
    widths = {width for raw in _WIDTH.findall(name) if (width := _number(raw)) is not None}
    parts = []
    for part in token.split("-"):
        if re.search(r"[A-Za-z]", part):
            part = part.translate(_TO_LATIN)
        part = re.sub(r"(?<=\d)[OoОо](?=\d)", "0", part)
        part = re.sub(r"(?<=\d)[lI|](?=\d)", "1", part)
        lead = re.match(r"1(\d{3})(?=[A-Z])", part)
        if parts and lead and Decimal(lead[1]) / 10 in widths:
            part = "I" + part[1:]
        parts.append(part)
    return "-".join(parts)


def _size_and_colour(name: str, after: int) -> tuple[str, str]:
    for pattern in (_SIZE, _ONE_SIZE):
        found = pattern.search(name, after) or pattern.search(name)
        if found:
            size = re.sub(r"\s+", "", found[1])
            colour = _COLOUR.match(name[found.end():])
            return size, (colour[1].casefold() if colour else "")
    return "", ""


def _split_maker(article: str) -> tuple[str, str]:
    """«XHP-4@JST» → («XHP-4», «JST»): the «Поставка» screen's rule (`splitArticleCell`: a trailing «@MAKER», with no
    pack size or note beside it), when the word before «@» is a code itself (not the «5-8» of «1,5-8@КВТ») and after «@» stands
    a maker and nothing else (no size or colour, which would be lost: «МТ-2К@RUICHI 6х2»). Otherwise the text stays as
    it is, with no maker. The screen applies the same rule (`splitArticleCell`); both run the cases of
    `tests/warehouse/fixtures/article-maker-cell.json`."""
    split = split_article_maker(article)
    code = (split.article.split() or [""])[-1]  # the word at «@»: «НШВИ 1,5-8@КВТ» ends in a size, not a code
    if not split.maker or split.pack_qty or split.note or not (_is_code(code) or _MAKER_NUMBER.fullmatch(code)):
        return article, ""
    words = article.rpartition("@")[2].split()
    numbered = len(words) > 1 and any(char.isdigit() for word in words for char in word)  # one word may: «3M»
    if numbered or any(_is_size(word) or _COLOUR.match(word) for word in words):
        return article, ""
    return split.article, split.maker


def split_row(row: dict) -> dict:
    """A row the purchasing УПД registry holds, its article split like a read one; untouched when nothing splits."""
    article, maker = _split_maker(row["article"])
    return {**row, "article": article, "manufacturer": maker, "maker_printed": True} if maker else row


def _with_maker(line: UpdLine, maker: str) -> UpdLine:
    """The maker split off the article, on the line; one a model already read is not overwritten."""
    if not maker:
        return line
    own = line.manufacturer
    return replace(line, manufacturer=own or maker, maker_printed=not own or normalize_maker(own) == maker)


def name_article(name: str) -> tuple[str, str, str]:
    """(the article read from the name, the name with that code fixed, the colour the article took or «»)."""
    name = _W.sub("W", name)
    tokens = [(match.group().strip("|!.:"), match.start()) for match in _TOKEN.finditer(name)]
    codes = [(token, start) for token, start in tokens if _is_code(token)]
    if not codes:
        return "", name, ""
    token, start = max(codes, key=lambda pair: (_score(pair[0]), -pair[1]))
    fixed = _fix_code(token, name)
    name = name[:start] + name[start:].replace(token, fixed, 1)
    if sum(char.isdigit() for char in fixed) >= 3:
        return fixed, name, ""
    pack = find_pack(name)
    sized = name if pack is None else name[:pack.span[0]] + " " * (pack.span[1] - pack.span[0]) + name[pack.span[1]:]
    size, colour = _size_and_colour(sized, start + len(fixed))
    return " ".join(part for part in (fixed, size, colour) if part), name, colour


def parse_upd_lines(text: str) -> list[UpdLine]:
    """The item rows of a УПД's recognised text, in their order; no rows found → []."""
    lines = _DASHES.sub("-", _SPACES.sub(" ", str(text or ""))).splitlines()
    found: list[UpdLine] = []
    money: list[RowMoney] = []
    index = 0
    while index < len(lines):
        row = _row(lines[index])
        index += 1
        if row is None:
            continue
        quantity = _number(row["qty"])
        if quantity is None or quantity <= 0:
            continue
        parts = [_EDGES.sub("", row["name"])]
        for _ in range(_MAX_WRAPPED):
            if index >= len(lines):
                break
            line = lines[index]
            if not line.strip() or _row(line) or _TABLE_END.search(line):
                break
            index += 1
            if _LETTER.search(line):
                parts.append(_wrapped_part(line))
        money.append(_row_money(row, quantity))
        found.append(item_line(
            _glue(parts), quantity, _unit(row["unit"], row.groupdict().get("okei")), supplier_code=row["code"] or "",
            number=row["no"],
        ))
    return [with_check(replace(line, unpriced=row.price is None), check)
            for line, row, check in zip(found, money, check_rows(money, money_expected=False))]


def item_line(name: str, quantity: Decimal | None, unit: str, *, supplier_code: str = "", number: str = "",
              article: str = "", short_name: str = "", item_type: str = "", manufacturer: str = "") -> UpdLine:
    """One item row from its printed name, invoiced quantity and unit (OCR rows and a model's rows alike): the
    article read off the name, the pack said in words applied (`find_pack`; a size form «9мм*16м» is not a pack).
    A model's `article` wins over the one the rules read, unless the rules read the same code and added the size and
    colour of a series code to it («МТ-2К» → «МТ-2К 6,4/3,2 белая»). One whose signs the printed name contradicts
    («НШВ 10» of «НШВ 1.0») is refused: no article — the storekeeper gives it —, not what little the rules read."""
    printed = " ".join(str(name or "").split())
    read, name, colour = name_article(printed)
    read, read_maker = _split_maker(read)
    article, maker = _split_maker(" ".join(str(article or "").split())[:255])
    if not article or (read and _loose(read)[0].startswith(_loose(article)[0])):
        article, maker = read, read_maker
    else:
        if contradicted_by_fraction(article, printed):
            article, maker = "", ""
        colour = ""
    pack = find_pack(name)
    if pack is not None and not pack.explicit:
        pack = None
    if pack is None and unit == "упак":
        pack = _pieces_in_pack(name)
    total, total_unit, packs = _apply_pack(quantity, unit, pack)
    line = UpdLine(
        article=article, name=name, quantity=total, unit=total_unit, invoice_quantity=quantity, invoice_unit=unit,
        packs=packs, pack=f"{number_text(pack.size)} {pack.unit}" if pack else "", pack_kind=pack.kind if pack else "",
        supplier_code=str(supplier_code or "").strip()[:64], colour=colour, number=str(number or "").strip()[:16],
        short_name=" ".join(str(short_name or "").split())[:255], item_type=str(item_type or "").strip()[:255],
        manufacturer=str(manufacturer or "").strip()[:255],
    )
    return _with_maker(line, maker)


def line_from_item(name: str, code: str, unit_word: str, okei: str, quantity: Decimal, **model: str) -> UpdLine:
    """A row of an ЭДО УПД, read like a scanned one (`item_line`): the article from the name, else the seller's code
    when it looks like a maker article («00-00042353» is only the seller's own number). `source` says it came from
    the file. `model` — what a model made of the name (article, short_name, item_type, manufacturer), when asked; its
    article refused by `item_line` leaves none: the seller's code does not stand in for it."""
    code = str(code or "").strip()
    line = item_line(name, quantity, _unit(unit_word, okei), supplier_code=code, **model)
    refused = not line.article and str(model.get("article") or "").strip()
    if not line.article and _is_code(code) and not refused:
        article, maker = _split_maker(code)
        line = _with_maker(replace(line, article=article[:64]), maker)
    return replace(line, source="файл ЭДО")


def expected_rows(numbers: Sequence[str]) -> int | None:
    """How many rows the document has by its «№ п/п», when more than were read; None — all of them, or the numbers do
    not say (a misread number far from the count is no evidence)."""
    last = max((int(number) for number in numbers if number.isdigit()), default=0)
    return last if len(numbers) < last <= len(numbers) + max(3, len(numbers) // 2) else None


def quantity_of(text: str | None) -> Decimal | None:
    """«3», «3.000», «1 000,000» → the number; unreadable or not above zero — None."""
    value = _number(str(text or "")) if str(text or "").strip() else None
    return value if value is not None and value > 0 else None


# A comma that lists, not a decimal one: «contact, 22-26AWG», «(Male),22-26AWG». The key keeps it, as it always did.
_LIST_COMMA = re.compile(r",\s|(?<=[)\]}»\"]),|(?<=[)\]}»\"]\s),")
_LISTED = "\x00"  # stands for it while the fractions are marked
# One sign, as `mark_fractions` reads «2. 5»: «100. 5» read off paper is «100.5», «2..5» and «2,.5» are «2.5».
_ONE_DOT = re.compile(r"(?<=\d)(?:\s?[.,]{2,}\s?|\s\.\s?|\.\s)(?=\d)")


def _marked(folded: str) -> str:
    """A folded article with its fractions marked, a comma as a dot: OCR takes one sign for the other."""
    text = _LIST_COMMA.sub(f"{_LISTED} ", _ONE_DOT.sub(".", re.sub(r"\s+", " ", folded)))
    return mark_fractions(text, one_sign=True).replace(_LISTED, ",")


def _stock_key(article: str) -> str:
    """The article as the stock search keys it, its fractions kept: O is not 0 here."""
    return article_key(_marked(fold(article)))


# --- which known article a printed one is (coordinator 24.12.2026) ---
_SIGN_RUN = re.compile(r"(?<=\d)[.,]{2,}(?=\d)")  # «2..5», «2,.5»: one sign
_PIECE = re.compile(r"([\s.\-/()_]*)([^\s.\-/()_]|\Z)")  # a character of the key and what stands before it
_BETWEEN_DIGITS = re.compile(r"\s*\.+\s*")
_BEFORE_A_NUMBER = re.compile(r"[\s\-/()_]\.+\s*$")
# What stands between two digits: a decimal sign; a separator; one at the end of a fraction («2.5-4»); nothing; nothing
# inside a fraction («2.54»). And a sign that begins a number: «НВИ .5-4», «X 4-.5».
_SIGN, _SEPARATOR, _BOUNDARY, _NOTHING, _INSIDE, _OWN_SIGN = ".", "-", "=", " ", "+", "!"
_APART = _SEPARATOR + _BOUNDARY
# Printed + known at one place: a printed sign or two digits printed together are what they are; a printed separator may be
# a sign OCR lost; a separator is nothing, as ever, but not beside a fraction: «2.5-4» is not «2.54».
_AGREE = frozenset(
    [place + place for place in _SIGN + _APART + _NOTHING + _INSIDE + _OWN_SIGN]
    + [apart + sign for apart in _APART for sign in _SIGN + _OWN_SIGN]
    + ["-=", "=-", " +", "+ ", "- ", " -"])
# The same when neither text is the printed one: a separator on either side may be a sign.
_AGREE_BOTH = _AGREE | {one + other for one in _SIGN + _OWN_SIGN for other in _APART + _SIGN + _OWN_SIGN}
_ENDS_ASIDE = str.maketrans(_BOUNDARY + _INSIDE, _SEPARATOR + _NOTHING)


def _loose(article: str) -> tuple[str, list[str]]:
    """The loose key of an article — separators, signs, case, alphabet, I / l and O aside, as it was before the fractions —
    and what the article has before every character of it."""
    pieces = [(before, char) for before, char in _PIECE.findall(fold(_SIGN_RUN.sub(".", str(article or "")))) if char]
    key = "".join(char for _, char in pieces)
    if re.fullmatch(r"0\d{9}", key):  # Molex 0430250600 = 430250600
        key = key.lstrip("0")
        pieces = pieces[len(pieces) - len(key):]
    return re.sub(r"(?<=\d)[оo]|[оo](?=\d)", "0", re.sub(r"[il|]", "1", key)), [before for before, _ in pieces]


def _places(key: str, gaps: list[str]) -> str:
    """What stands before every character of the key (`_SIGN` …)."""
    return _beside_fractions(key, "".join(_place(key, at, gaps[at:at + 4]) for at in range(len(key))))


def _place(key: str, at: int, gaps: list[str]) -> str:
    """What stands before `key[at]`; `gaps` — what the article has there and before the next three characters."""
    before, after_digit = gaps[0], at > 0 and key[at - 1].isdigit()
    if not before or not key[at].isdigit():
        return _NOTHING
    if after_digit and _BETWEEN_DIGITS.fullmatch(before):
        return _SIGN
    if _BEFORE_A_NUMBER.search(before) or at == 0 and _BETWEEN_DIGITS.fullmatch(before):
        if any(gaps[1:]) or not re.match(r"\d{4}", key[at:]):  # as `mark_fractions`: «-.0001» is no fraction
            return _OWN_SIGN
    return _SEPARATOR if after_digit else _NOTHING


def _beside_fractions(key: str, places: str) -> str:
    """The places with `_BOUNDARY` and `_INSIDE` told apart: a number is digits with nothing or a sign between them."""
    if _SIGN not in places and _OWN_SIGN not in places:
        return places
    marked = list(places)
    for number in re.finditer(r"\d+", key):
        starts = [number.start(), *(at for at in range(number.start() + 1, number.end()) if places[at] in _SEPARATOR + _OWN_SIGN)]
        for start, stop in zip(starts, [*starts[1:], number.end()]):
            if _SIGN not in places[start + 1:stop] and places[start] != _OWN_SIGN:
                continue
            marked[start + 1:stop] = places[start + 1:stop].replace(_NOTHING, _INSIDE)
            for at in (start, stop):
                if at < len(places) and places[at] == _SEPARATOR:
                    marked[at] = _BOUNDARY
    return "".join(marked)


def contradicted_by_fraction(article: str, name: str, *, symmetric: bool = False) -> bool:
    """The printed name has the article by the loose key, but wherever it does, a sign of the one is none in the other
    (`_AGREE`; a separator in the name may be a sign lost). Where a number ends is not looked at: «КОЛЬЦО 2.5» is the
    «КОЛЬЦО2.5» of a model. A comma that lists only separates here: «НВ-4, 0,35» is «НВ-4 0,35». `symmetric` — a separator
    in the article may be a sign lost too: only a sign against digits together contradicts."""
    agree = _AGREE_BOTH if symmetric else _AGREE

    def read(one: str) -> tuple[str, str]:
        key, gaps = _loose(_LIST_COMMA.sub("- ", _DASHES.sub("-", one)))
        return key, _places(key, gaps).translate(_ENDS_ASIDE)

    (key, places), (text, printed) = read(article.rstrip(" ,")), read(name)
    found = [start for start in range(len(text) - len(key) + 1) if text.startswith(key, start)] if key else []
    return bool(found) and not any(
        all(printed[start + at] + places[at] in agree for at in range(1, len(key))) for start in found)


def _printed_among(tries: list[str], keyed: dict[str, list[tuple[str, str]]]) -> tuple[str, str] | None:
    """The known article the printed text is, None — nobody can say. Of the articles its loose key finds only those stay
    that no place contradicts (`_AGREE`). All of them one part — the first. If they differ by a sign, the text has a
    separator there and tells nothing («НВИ 2 5-4» with «НВИ 2.5-4» and «НВИ 25-4»): only one written letter for letter
    as the text is it. If only by look-alikes — the first with the letters of the text («SHR 02V» is not «SHR-O2V»)."""
    found, signs = [], []
    for text in filter(None, tries):
        key, gaps = _loose(text)
        printed, left = _places(key, gaps), []
        for known in keyed.get(key, ()):
            places = _places(*_loose(known[0]))
            if all(one + other in _AGREE for one, other in zip(printed, places)):
                left.append(known)
                signs.append(re.sub(f"[^{_SIGN}{_OWN_SIGN}]", _NOTHING, places))
        if left:
            found.append((text, left))
    if not found:
        return None
    text, left = found[0]
    if any(one != other for places in signs for one, other in zip(signs[0], places)):  # without the colour — shorter
        return next((known for known in left if known[0].casefold() == text.strip().casefold()), None)
    keys = [_stock_key(article) for article, _ in left]
    printed_key = keys[0] if len(set(keys)) == 1 else _stock_key(text)
    return next((known for known, key in zip(left, keys) if key == printed_key), None)


def snap_articles(lines: list[UpdLine], known: Iterable[tuple[str, str]]) -> list[UpdLine]:
    """Each line's article replaced by the known one it is (`_printed_among`), else left as printed, its `source` too —
    `known` is (article, where from) in priority order. A size-family article («МТ-2К 6,4/3,2 белая») is also tried
    without its colour. `source` names where the article came from."""
    keyed: dict[str, list[tuple[str, str]]] = {}
    for article, origin in known:
        if key := _loose(article)[0]:
            keyed.setdefault(key, []).append((str(article).strip(), origin))
    if not keyed:
        return lines
    snapped = []
    for line in lines:
        tries = [line.article]
        if line.colour and line.article.endswith(line.colour):
            tries.append(line.article[: -len(line.colour)].strip())
        hit = _printed_among(tries, keyed)
        snapped.append(line if hit is None else replace(line, article=hit[0], source=f"{SOURCE}, артикул из {hit[1]}"))
    return snapped


def line_answer(line: UpdLine) -> dict:
    """The line as «Отсканировать УПД» answers it: `name` — our name (the model's short one, else the printed one),
    `upd_name` — the name as printed, `item_type` / `manufacturer` — what the model said («» — nothing). The screen
    lets a known lot or the reference DB replace name, type and maker until the storekeeper edits them.
    `invoice_quantity` / `invoice_unit` — the figures as invoiced (before the pack): «Принять по УПД» compares them
    with an order written in the invoice's unit. `maker_printed` — only on a row whose maker stood after «@»."""
    return {
        "article": line.article, "name": line.short_name or line.name, "upd_name": line.name,
        "item_type": line.item_type, "manufacturer": line.manufacturer,
        "quantity": number_text(line.quantity), "unit": line.unit,
        "invoice_quantity": number_text(line.invoice_quantity), "invoice_unit": line.invoice_unit,
        "packs": number_text(line.packs), "pack": line.pack, "pack_kind": line.pack_kind,
        "supplier_code": line.supplier_code, "source": line.source, "number": line.number, **check_answer(line.check, line.fits),
        **({"maker_printed": True} if line.maker_printed else {}),
    }


def check_answer(check: str, fits: tuple[float, float] | None) -> dict:
    """The doubt about a row in an answer; nothing for a row without one."""
    return ({"check": check} if check else {}) | ({"fits": [round(value, 3) for value in fits]} if fits else {})
