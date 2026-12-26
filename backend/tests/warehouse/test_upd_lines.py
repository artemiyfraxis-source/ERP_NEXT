"""Item rows of a paper УПД read by OCR (owner 23.10.2026, УПД № 1788 of 20.10.2026: «не считал артикул из
наименования, не считал кол-во в наименовании и не умножил на кол-во бухт»). The fixture is the item part of that
scan's tesseract text, prices and customs numbers scrambled."""

from decimal import Decimal
from functools import lru_cache
from itertools import permutations, product
import json
from pathlib import Path
from random import Random
import re
import time
import unicodedata

import pytest

from app.modules.references.load_mirror import BUNDLED_MIRROR
from app.modules.warehouse.upd_lines import (
    UpdLine, find_pack, item_line, line_answer, line_from_item, name_article, parse_upd_lines, quantity_of, snap_articles,
    unit_of, _loose,
)

ROWS = (Path(__file__).parent / "fixtures" / "upd-1788-ocr-rows.txt").read_text(encoding="utf-8")


def test_the_real_scan_gives_six_lines_with_their_articles_tape_in_pieces():
    lines = parse_upd_lines(ROWS)
    assert [(line.article, line_answer(line)["quantity"], line.unit) for line in lines] == [
        ("МТ-2К 6,4/3,2 белая", "300", "м"),
        ("МТ-2К 4,8/2,4 белая", "300", "м"),
        ("МТ-2К 3,2/1,6 белая", "600", "м"),
        ("МТ-2К 2,4/1,2 белая", "600", "м"),
        ("Тр-I090EW", "2", "шт"),  # owner 26.10: tape stays in rolls / шт, «9мм*16м» is a size, not a pack
        ("Тр-I120EW", "2", "шт"),
    ]
    first = line_answer(lines[0])
    assert first == {
        "article": "МТ-2К 6,4/3,2 белая",
        "name": "Маркировочная трубка термоусаживаемая МТ-2К 6,4/3,2мм белая (в рулоне 100 м)",
        "upd_name": "Маркировочная трубка термоусаживаемая МТ-2К 6,4/3,2мм белая (в рулоне 100 м)",
        "item_type": "", "manufacturer": "",  # tesseract rows: no model, our name is the printed one
        "quantity": "300", "unit": "м", "invoice_quantity": "3", "invoice_unit": "шт",  # as invoiced: 3 rolls «шт»
        "packs": "3", "pack": "100 м", "pack_kind": "рул.",
        "supplier_code": "00-00042353", "source": "скан УПД", "number": "1",
        "check": "проверьте количество по документу",  # the sums of this copy are made up and do not multiply
    }
    assert [line.supplier_code for line in lines] == [
        "00-00042353", "00-00042352", "00-00042427", "00-00024027", "00-00026162", "00-00026163"]
    assert lines[3].name == "Маркировочная трубка термоусаживаемая МТ-2К 2,4/1,2 мм белая (в рулоне 200 м)"  # «- i акциза» gone
    assert lines[5].name == "Тр-I120EW Самоклеющаяся лента, 12мм*16м, белая"  # the customs number and «акциза 070» gone
    assert (lines[4].packs, lines[4].pack, lines[4].invoice_quantity, lines[4].invoice_unit) == (None, "", Decimal(2), "шт")
    assert [line.number for line in lines] == ["1", "2", "3", "4", "5", "6"]


def test_rows_stop_at_the_footer_and_take_a_form_without_the_supplier_code():
    text = "\n".join([
        "1 |Наконечник НШВИ 0,5-8 (упаковка 100 шт) 796 |шт 2,000 10,00 20,00 без НДС",
        "2 Кабель UTP 4x2x0,5 (в бухте 305 м) 006 м 305,000 50,00 15 250,00",
        "Всего к оплате 15 270,00",
        "Товар (груз) передал",
    ])
    lines = parse_upd_lines(text)
    assert [(line.quantity, line.unit, line.packs, line.supplier_code) for line in lines] == [
        (Decimal(200), "шт", Decimal(2), ""),
        (Decimal("305.000"), "м", Decimal(1), ""),  # already in metres: not multiplied, one coil
    ]
    assert lines[0].name == "Наконечник НШВИ 0,5-8 (упаковка 100 шт)"


def test_no_item_rows_in_a_header_only_text():
    assert parse_upd_lines("Универсальный передаточный документ № 5 от 01.10.2026\nПродавец: ООО Ромашка") == []
    assert parse_upd_lines("") == []


@pytest.mark.parametrize(("name", "size", "unit", "kind"), [
    ("Трубка (в рулоне 100 м)", "100", "м", "рул."),
    ("Кабель КСПВ 4х0,5 в бухте 305 м", "305", "м", "бух."),
    ("Провод МГТФ 0,12 (рулон 50 м)", "50", "м", "рул."),
    ("Лента 9мм*16м, белая", "16", "м", "рул."),
    ("Лента 12мм x 16м", "16", "м", "рул."),
    ("Лента 9мм16м, белая", "16", "м", "рул."),  # the «*» lost by OCR
    ("Наконечник НШВИ упаковка 6000 шт", "6000", "шт", "уп."),
    ("Стяжка 2,5х100 уп. 100 шт", "100", "шт", "уп."),
    ("Хомут (100 шт/уп)", "100", "шт", "уп."),
    ("SXH-001T-P0.6##6000", "6000", "шт", "уп."),
])
def test_each_pack_pattern(name, size, unit, kind):
    pack = find_pack(name)
    assert pack is not None and (pack.size, pack.unit, pack.kind) == (Decimal(size), unit, kind)


def test_no_pack_keeps_the_invoiced_quantity():
    lines = parse_upd_lines("1 |Разъём XHP-4 796 |шт 25,000 3,00 75,00")
    assert (lines[0].article, lines[0].quantity, lines[0].unit, lines[0].packs, lines[0].pack) == (
        "XHP-4", Decimal(25), "шт", None, "")
    assert line_answer(lines[0])["packs"] == ""


def test_pieces_of_a_pack_in_pieces_multiply_only_below_one_pack():
    two = parse_upd_lines("1 |Наконечник SXH-001T-P0.6 упаковка 6000 шт 796 шт 2,000 1,00 2,00")[0]
    many = parse_upd_lines("1 |Стяжка 2,5х100 уп. 100 шт 796 шт 150,000 1,00 150,00")[0]
    assert (two.quantity, two.packs) == (Decimal(12000), Decimal(2))
    assert (many.quantity, many.packs) == (Decimal(150), None)
    packs = parse_upd_lines("1 |Стяжка 2,5х100 (уп. 100 шт) 778 упак 3,000 1,00 3,00")[0]
    assert (packs.quantity, packs.unit, packs.packs) == (Decimal(300), "шт", Decimal(3))


@pytest.mark.parametrize(("name", "article"), [
    ("Тр-1090Е\\М/ Самоклеющаяся лента, 9мм*16м, белая", "Тр-I090EW"),  # W read as «\М/», I as 1 (width 9 мм)
    ("Тр-1120Е\\\\/ Самоклеющаяся лента, 12мм*16м", "Тр-I120EW"),  # W read as «\\/»
    ("Тр-1090ЕVV лента 9мм", "Тр-I090EW"),
    ("Разъём XHP-1O2 корпус", "XHP-102"),  # O between digits
    ("Корпус SHR-1l02 белый", "SHR-1102"),  # l between digits
    ("Маркировочная трубка МТ-2К 3,2/1,6 мм белая (в рулоне 200 м)", "МТ-2К 3,2/1,6 белая"),
    ("Термоусадка ТУТнг-LS 4/2 черная", "ТУТнг-LS 4/2 черная"),
    ("Лента ЛСЕ-1 12мм*16м", "ЛСЕ-1 12"),  # the width stays, the roll length is the pack
    ("Контакт 0430250600 Molex", "0430250600"),
    ("Провод монтажный", ""),
])
def test_article_from_the_name_with_ocr_fixes(name, article):
    assert name_article(name)[0] == article


def test_a_genuine_leading_one_stays_when_no_width_spells_it():
    assert name_article("Тр-1090EW лента 12мм")[0] == "Тр-1090EW"


def test_the_name_carries_the_fixed_code():
    assert name_article("Тр-1090Е\\М/ Самоклеющаяся лента, 9мм*16м")[1] == "Тр-I090EW Самоклеющаяся лента, 9мм*16м"


def _line(article: str, colour: str = "") -> UpdLine:
    return UpdLine(article=article, name="", quantity=Decimal(1), unit="шт", invoice_quantity=Decimal(1),
                   invoice_unit="шт", colour=colour)


def test_snap_takes_the_known_spelling_by_key_first_source_wins():
    lines = [_line("Тр-1090EW"), _line("МТ-2К 6,4/3,2 белая", "белая"), _line("XHP-4"), _line("ZZZ-1")]
    known = [
        ("TP-I090EW", "партии склада"),  # Latin look-alikes, I for 1 — the same key
        ("Тр-I090EW", "номенклатуры закупок"),
        ("MT-2K 6,4/3,2", "справочника"),  # without the colour
        ("xhp-4", "номенклатуры закупок"),
    ]
    snapped = snap_articles(lines, known)
    assert [(line.article, line.source) for line in snapped] == [
        ("TP-I090EW", "скан УПД, артикул из партии склада"),
        ("MT-2K 6,4/3,2", "скан УПД, артикул из справочника"),
        ("xhp-4", "скан УПД, артикул из номенклатуры закупок"),
        ("ZZZ-1", "скан УПД"),
    ]
    assert snap_articles(lines, []) == lines
    assert _loose("SHR-O2V")[0] == _loose("SHR-02V")[0]  # O next to a digit is a zero
    assert _loose("ТВ-40 4 белая")[0] != _loose("ТВ-40 4 бе1ая")[0]  # a word keeps its letters


# --- fractions in an article (coordinator 24.12.2026) ---


_FOLD_BEFORE = str.maketrans("ёabcehkmoptxy×", "еавсенкмортхух")


def _letters_before(text: str) -> str:
    """`word_search.article_key` of 15352fa85, frozen."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold().translate(_FOLD_BEFORE)
    key = re.sub(r"[\s.\-/()_]", "", re.sub(r"(?<=\d),(?=\d)", ".", folded))
    return key.lstrip("0") if re.fullmatch(r"0\d{9}", key) else key


def _snap_key_before(text: str) -> str:
    """`snap_key` of main before the fractions (15352fa85), frozen: what has no fraction snaps by it."""
    key = re.sub(r"[il|]", "1", _letters_before(text))
    return re.sub(r"(?<=\d)[оo]|[оo](?=\d)", "0", key)


@lru_cache(maxsize=1)
def _articles() -> tuple[str, ...]:
    """Every cell of the reference mirror and every text of the warehouse fixtures that has a digit, plus made-up ones."""
    cells = {cell for path in Path(BUNDLED_MIRROR).glob("*.tsv") for cell in re.split(r"[\t\n]", path.read_text(encoding="utf-8-sig"))}
    fixtures = Path(__file__).parents[1]
    for path in (fixtures / "warehouse" / "fixtures" / "prod-maker-articles-1023.json",
                 *sorted((fixtures / "workflows" / "fixtures").glob("stock-names-*.json"))):
        cells |= set(re.findall(r'"([^"\\]+)"', json.dumps(json.loads(path.read_text(encoding="utf-8")), ensure_ascii=False)))
    rnd = Random(2412)
    pieces = ("НВИ", "P", "SYM", "ТУТ", "O", "О", "I", "l", "x", "×", "(н)", "A", "мм", "AWG")
    for _ in range(4000):
        cells.add("".join(
            rnd.choice((str(rnd.randint(0, 99)), f"{rnd.randint(0, 25)}{rnd.choice('.,')}{rnd.randint(0, 99)}",
                        str(rnd.randint(100, 99999)), rnd.choice(pieces)))
            + rnd.choice(("-", " ", "/", "_", "", ".", ", ", " - ", "(", ")", "+")) for _ in range(rnd.randint(2, 6))))
    return tuple(sorted(cell.strip() for cell in cells if len(cell) < 80 and re.search(r"\d", cell)))


def _another_sign(article: str) -> set[str]:
    """The article with one decimal sign less, more or elsewhere: each of them is another part."""
    changed = set()
    for sign in re.finditer(r"(?<=\d)[.,](?=\d)", article):
        before, after = article[:sign.start()], article[sign.end():]
        changed |= {before + after, f"{before}-{after}", f"{before} {after}"}
        if re.search(r"\d\d$", before):
            changed.add(f"{before[:-1]}{sign[0]}{before[-1]}{after}")
        if re.match(r"\d\d", after):
            changed.add(f"{before}{after[0]}{sign[0]}{after[1:]}")
    for number in re.finditer(r"(?<![\d.,])\d{2,5}(?![\d.,])", article):
        for at in range(1, len(number[0])):
            changed |= {f"{article[:number.start()]}{number[0][:at]}{sign}{number[0][at:]}{article[number.end():]}" for sign in ".,"}
    return changed


def _found(printed: str, known: str) -> str | None:
    line = snap_articles([_line(printed)], [(known, "партии склада")])[0]
    return None if line.source == "скан УПД" else line.article


def test_a_decimal_sign_less_more_or_elsewhere_never_snaps_to_the_other_article():
    pairs = one_before = 0
    for article in _articles():
        # Printed with a separator for the sign, it may be this article with the sign lost: see the table below.
        lost = {article[:sign.start()] + apart + article[sign.end():] for sign in re.finditer(r"(?<=\d)[.,](?=\d)", article) for apart in "- "}
        for other in _another_sign(article):
            pairs += 1
            one_before += _snap_key_before(article) == _snap_key_before(other)
            assert _found(article, other) is None, (article, other)
            if other not in lost:
                assert _found(other, article) is None, (other, article)
    assert pairs > 30_000 and one_before > pairs / 2, (pairs, one_before)


def _signs_kept(article: str) -> str:
    return re.sub(r"[\s-]", "", article).replace(",", ".")


def test_the_printed_article_is_chosen_in_any_order_of_the_known_ones():
    rnd = Random(7)
    fractions = [article for article in _articles() if re.search(r"\d[.,]\d", article)]
    for article in rnd.sample(fractions, 150):  # printed with its signs: never another part, whatever is known
        others = [(other, "партии склада") for other in sorted(_another_sign(article))]
        assert snap_articles([_line(article)], others) == [_line(article)]
        known = [*others, (article, "справочника")]
        for _ in range(3):
            rnd.shuffle(known)
            assert snap_articles([_line(article)], known)[0].article == article
            for line, (other, _) in zip(snap_articles([_line(other) for other, _ in others], known), others):
                assert _signs_kept(line.article) == _signs_kept(other) != _signs_kept(article)  # «72 61» may take the spelling «72-61»


def _plain_articles() -> list[str]:
    """Without a fraction: a sign with a digit (or an O, I, l read as one) on either side, or one that begins a number: « .5»."""
    sign = re.compile(r"[\doOоОiIlL|][\s./()_-]*[.,][\s./()_-]*[\doOоОiIlL|]|(?<!\w)[.,]\s?[\doOоОiIlL|]")
    return [article for article in _articles() if not sign.search(article)]


@pytest.mark.parametrize(("printed", "known"), [
    ("НВИ 2,5-4", "НВИ 2.5-4"), ("нви2.5 - 4", "НВИ 2.5-4"), ("НВИ 2. 5-4", "НВИ 2.5-4"), ("НВИ -.5-4", "НВИ .5-4"),
    ("X 100,5", "X 100.5"), ("X 100. 5", "X 100.5"), ("45,7373,8006", "45.7373.8006"), ("ПВВС 4x0,35", "ПВВС 4×0.35"),
    ("SXH-001T-PO.6", "SXH-001T-P0.6"), ("НВИ l.5-4", "НВИ 1,5-4"), ("НВИ 2.5-O", "НВИ 2.5-0"),
    ("НВИ 2.O5", "НВИ 2,05"), ("ТУТ 3,0/1,5", "ТУТ 3.0 1.5"),
])
def test_a_sign_read_as_the_other_one_and_a_look_alike_beside_it_still_snap(printed, known):
    assert [(line.article, line.source) for line in snap_articles([_line(printed)], [(known, "партии склада")])] == [
        (known, "скан УПД, артикул из партии склада")]


@pytest.mark.parametrize(("printed", "known"), [
    ("НВИ 2.5-4", "НВИ 25-4"), ("НВИ 25-4", "НВИ 2,5-4"), ("НВИ 2.5-4", "НВИ 2.54"), ("НШВ 1.0", "НШВ 10"), ("ТУТ 3,0/1,5", "ТУТ 30/15"),
    ("SXH-001T-PO.6", "SXH-001T-P06"), ("X 100. 5", "X 1005"), ("X 2.5-O", "X 2.50"), ("НВИ .5-4", "НВИ 5-4"),
    ("НВИ 2.54", "НВИ 2.5-4"), ("НВИ 5-4", "НВИ .5-4"), ("X 4-.5", "X 4.5"), ("X 4.5", "X 4-.5"),
    ("X 2.5-OO", "X 2.5-00"),  # an O beside an O is no zero, as before
    ("НВИ ,5-4", "НВИ .5-4"), ("SXH-001T-PO,6", "SXH-001T-P0.6"),  # not found before either
    ("1 000,5", "1000,5"), ("КОЛЬЦО 2.5", "КОЛЬЦО2.5"),  # accepted: where a number ends beside a fraction tells parts apart
    ("45.7373.8006", "45-7373-8006"),  # accepted: a dotted group no longer finds its hyphenated spelling
    ("SA2.OUT", "SA2-OUT"),  # accepted: an O beside the sign may be a zero
    ("М4. 2,5", "М4 2,5"),  # accepted: «4. 2» reads as «4.2»
])
def test_a_part_that_differs_by_its_sign_stays_as_printed(printed, known):
    line = _line(printed)
    assert snap_articles([line], [(known, "партии склада")]) == [line]


def test_of_several_articles_that_look_alike_the_printed_one_stays():
    stock, purchasing = ("SHR-O2V", "партии склада"), ("SHR-02V", "номенклатуры закупок")
    for known in ([stock, purchasing], [purchasing, stock]):
        snapped = snap_articles([_line("SHR-O2V"), _line(" shr-02v"), _line("SHR 02V"), _line("SHR-O2V белая", "белая")], known)
        assert [(line.article, line.source) for line in snapped] == [
            ("SHR-O2V", "скан УПД, артикул из партии склада"),
            ("SHR-02V", "скан УПД, артикул из номенклатуры закупок"),
            ("SHR-02V", "скан УПД, артикул из номенклатуры закупок"),  # a separator is no letter
            ("SHR-O2V", "скан УПД, артикул из партии склада"),
        ]
    # Neither has the letters of the text: nobody says which.
    assert snap_articles([_line("SHR-O2V-I")], [("SHR-O2V-1", "партии склада"), ("SHR-02V-1", "справочника")]) == [_line("SHR-O2V-I")]
    # One article in several spellings is no doubt: the first source, as before.
    spellings = [("ПВВС 4×0,35", "партии склада"), ("пввс 4x0.35", "номенклатуры закупок"), ("ПВВС 4х0,35", "справочника")]
    assert snap_articles([_line("ПВВС 4х0,35")], spellings)[0].article == "ПВВС 4×0,35"


@pytest.mark.parametrize(("name", "model", "article"), [
    ("Трубка МТ-2К 6,4/3,2мм белая", "МТ-2К", "МТ-2К 6,4/3,2 белая"),
    ("Трубка МТ-2К 6,4/3,2мм белая", "МТ-2К 6.4", "МТ-2К 6,4/3,2 белая"),
    ("Трубка ТВ-40 4,5мм белая", "ТВ-40 4", "ТВ-40 4,5 белая"),
    ("Контакт SXH-001T-P0.6", "SXH-001T-PO.6", "SXH-001T-P0.6"), ("Разъём SA2.OUT", "SA2-OUT", "SA2.OUT"),
    ("Наконечник НВИ2.5-4 КВТ", "НВИ 2,5-4", "НВИ2.5-4"),
    ("Наконечник НВИ2.5-4 КВТ", "НВИ 25-4", "НВИ2.5-4"),  # the model lost the sign
    ("Трубка МТ-2К 6,4/3,2мм белая", "МТ-2К 64", "МТ-2К 6,4/3,2 белая"),
    ("Наконечник НВИ2.5-4 КВТ", "НКИ 2.5-4", "НКИ 2.5-4"),  # not the same code: the model's stays
])
def test_a_models_article_gives_way_to_the_printed_one_it_begins(name, model, article):
    assert item_line(name, Decimal(1), "шт", article=model).article == article


@pytest.mark.parametrize(("name", "model", "printed", "other"), [
    ("Наконечник НШВ1.0 КВТ", "НШВ 10", "НШВ 1.0", "НШВ 10"),
    ("Наконечник НШВ10 КВТ", "НШВ 1.0", "НШВ 10", "НШВ 1.0"),
    ("Наконечник НВИ2.5-4 КВТ", "НВИ 25-4", "НВИ 2.5-4", "НВИ 25-4"),
    ("Наконечник НВИ25-4 КВТ", "НВИ 2,5-4", "НВИ 25-4", "НВИ 2.5-4"),
    ("Контакт SXH-001T-P0.6", "SXH-001T-P06", "SXH-001T-P0.6", "SXH-001T-P06"),
    ("Контакт SXH-001T-P06", "SXH-001T-P0.6", "SXH-001T-P06", "SXH-001T-P0.6"),
    ("Трубка МТ-2К 6,4/3,2мм белая", "МТ-2К 64/32", "МТ-2К 6.4/3.2", "МТ-2К 64/32"),
    ("Трубка МТ-2К 64/32мм белая", "МТ-2К 6,4/3,2", "МТ-2К 64/32", "МТ-2К 6.4/3.2"),
])
def test_the_printed_name_decides_when_the_model_lost_or_added_a_sign(name, model, printed, other):
    line = item_line(name, Decimal(1), "шт", article=model)
    for known in permutations([(printed, "партии склада"), (other, "справочника")]):
        assert snap_articles([line], known)[0].article == printed
    alone = snap_articles([line], [(other, "справочника")])[0]  # only the other part known: the printed text stays
    assert (alone.article, alone.source) == (line.article, "скан УПД")


def test_a_models_article_against_every_form_of_the_printed_place():
    """By the rule: the read text wins when it begins with the model's article, signs aside; else the model's is refused —
    no article — when the name has a sign where it has none, or digits together where it has a sign; else it stays."""
    # What stands at the place → its kind, and what `name_article` reads of the glued name (of the spaced one — nothing).
    forms = {".": ("sign", "НВИ2.5-4"), ",": ("sign", "НВИ2"), "..": ("sign", "НВИ2..5-4"), ",.": ("sign", "НВИ2"),
             ". ": ("sign", "НВИ2"), " .": ("sign", "НВИ2"), ", ": ("apart", "НВИ2"), " ": ("apart", "НВИ2"), "-": ("apart", "НВИ2-5-4"), "": ("nothing", "НВИ25-4")}
    of = {"НВИ 2.5-4": (True,), "НВИ 25-4": (False,)}
    cells = 0
    for template, (form, (kind, read)), model, known in product(
            ("Наконечник НВИ2{}5-4 КВТ", "Наконечник НВИ 2{}5-4 КВТ"), forms.items(), ("НВИ 2.5-4", "НВИ 2,5-4", "НВИ 25-4", "НВИ 2-5-4"), _orders(of)):
        cells += 1
        glued, signed = "НВИ2" in template, model in ("НВИ 2.5-4", "НВИ 2,5-4")
        if glued and read.endswith("5-4"):
            article, kinds = read, (kind,)
        elif kind == "sign" and not signed or kind == "nothing" and signed:
            article, kinds = "", ()
        else:
            article, kinds = model, ("sign" if signed else "apart" if model == "НВИ 2-5-4" else "nothing",)
        line = item_line(template.format(form), Decimal(1), "шт", article=model)
        assert line.article == article, (template, form, model)
        got = snap_articles([line], [(one, "партии склада") for one in known])[0].article
        assert got == (_expected(article, kinds, known, of) if article else ""), (template, form, model, known)
        # The name tells: never the other part. Aside from a hyphen the model put into «25-4» itself: a sign lost, as before.
        if kind != "apart" and (kind, article) != ("nothing", "НВИ 2-5-4"):
            assert got.replace(",", ".") != ("НВИ 25-4" if kind == "sign" else "НВИ 2.5-4"), (template, form, model, known)
    assert cells == 2 * 10 * 4 * 4


@pytest.mark.parametrize(("name", "model"), [
    ("Наконечник НШВ 1.0 КВТ", "НШВ 10"), ("Наконечник НШВ1,0 КВТ", "НШВ 10"), ("Наконечник НВИ 2.5-4 КВТ", "НВИ 25-4"),
    ("Наконечник НВИ 2,5-4 КВТ", "НВИ 25-4"), ("Наконечник НШВ 10 КВТ", "НШВ 1.0"), ("Наконечник НВИ 25-4 КВТ", "НВИ 2,5-4"),
    ("Наконечник НВИ 5-4 КВТ", "НВИ .5-4"), ("Наконечник НШВ 1.0, 100 шт", "НШВ 10,"),
    ("Наконечник НВИ 2,5–4 КВТ", "НВИ 25-4"), ("Наконечник НВИ 2,5-4 КВТ", "НВИ 25—4"),  # a long dash is a hyphen
    ("Вилка 45.7373.8006", "45-7373-8006"), ("Разъём X 100.5", "X 1005"),  # the price: maybe one part ("Провод НВ-4, 0,35 красный (замена UL1007)", "НВ-4 035"),
])
def test_a_refused_article_leaves_none(name, model):
    line = item_line(name, Decimal(100), "шт", article=model)
    assert (line.article, line.colour, line.quantity) == ("", "", Decimal(100))
    known = [(article, "партии склада") for article in (model, "НВ-4", "НШВ 1", "НВИ 2", "UL1007", "НШВ 1.0", "НВИ 2.5-4")]
    assert snap_articles([line], known) == snap_articles([line], known[::-1]) == snap_articles([line], known[:1]) == [line]


@pytest.mark.parametrize(("name", "model"), [
    ("Провод НВ-4, 0,35 красный", "НВ-4 0,35"), ("Провод НВ-4, 0,35 красный (замена UL1007)", "НВ-4 0,35"),
    ("Провод ПВ-3, 2,5 белый", "ПВ-3 2,5"), ("Провод МС 16-13, 0,35", "МС 16-13 0,35"), ("Контакт (Male),22-26AWG", "(Male) 22-26AWG"),
    ("Наконечник НВИ 2..5-4 КВТ", "НВИ 2.5-4"), ("Наконечник НВИ 2 5-4 КВТ", "НВИ 2.5-4"), ("Наконечник НВИ 2-5-4 КВТ", "НВИ 2.5-4"),
    ("Набор КОЛЬЦО 2.5 мм", "КОЛЬЦО2.5"), ("Наконечник НВИ 25-4 (аналог НВИ 2.5-4)", "НВИ 2.5-4"),
    ("Наконечник НВИ 2,5–4 КВТ", "НВИ 2.5-4"),
])
def test_a_models_article_the_name_does_not_contradict_stays_and_snaps(name, model):
    line = item_line(name, Decimal(1), "шт", article=model)
    assert line.article == model
    for known in permutations([(model, "партии склада"), ("НВ-4", "справочника"), ("НВ4", "справочника"), ("UL1007", "справочника")]):
        assert snap_articles([line], known)[0].article == model


@pytest.mark.parametrize(("name", "model"), [
    ("Наконечник НВИ 2,5-4 КВТ", "НВИ 2.5-4"), ("Наконечник НВИ 2.5-4 КВТ", "НВИ 2,5-4"), ("Наконечник НШВ 10 КВТ", "НШВ 10"),
    ("Контакт 43030-0001, провод 2,5 мм", "430300001"), ("Наконечник КВТ 2,5 мм", "НКИ 2.5-4"),
    ("Наконечник НВИ 2,54 КВТ", "НВИ 2,5-4"),  # known limit: where a number ends is not told
])
def test_a_models_article_with_the_signs_of_the_name_stays(name, model):
    assert item_line(name, Decimal(1), "шт", article=model).article == model


@pytest.mark.parametrize(("name", "model", "code", "article"), [
    ("Вилка 45.7373.8006", "45-7373-8006", "1002345", ""),  # refused: the seller's code does not stand in
    ("Наконечник НВИ 2.5-4", "НВИ 25-4", "НВИ25-4", ""),  # nor brings the refused one back
    ("Наконечник НВИ 2.5-4", "НВИ 2,5-4", "НВИ25-4", "НВИ 2,5-4"),
    ("Наконечник", "", "НВИ25-4", "НВИ25-4"), ("Наконечник", " ", "1002345", "1002345"),  # neither model nor name: as before
    ("Наконечник", "", "00-00042353", ""),
])
def test_the_sellers_code_of_an_edo_row_does_not_replace_a_refused_article(name, model, code, article):
    line = line_from_item(name, code, "шт", "796", Decimal(100), article=model)
    assert (line.article, line.supplier_code, line.source) == (article, code, "файл ЭДО")


def test_a_list_comma_is_the_same_with_and_without_a_space():
    for one, other in (("ПВВС 4x0,35, красный", "ПВВС 4x0,35,красный"), ("RG316, SMA", "RG316,SMA")):
        assert _snap_key_before(one) == _snap_key_before(other) and _loose(one)[0] == _loose(other)[0]
        for first, second in ((one, other), (other, one)):  # two spellings of one article: the first, as before
            assert snap_articles([_line(second)], [(first, "партии склада"), (second, "справочника")])[0].article == first
    assert _loose("X 2,5;Y")[0] != _loose("X 2,5,Y")[0]  # another sign is another sign


@pytest.mark.parametrize("printed", ["НВИ 2..5-4", "НВИ 2,.5-4", "НВИ 2.,5-4", "НВИ 2 .. 5-4"])
def test_a_doubled_sign_is_one(printed):
    known = [("НВИ 25-4", "партии склада"), ("НВИ 2.5-4", "справочника")]
    for order in (known, known[::-1]):
        assert snap_articles([_line(printed)], order)[0].article == "НВИ 2.5-4"


def _forms(sign: bool) -> dict[str, str]:
    """What OCR may leave at a place of the text → its kind."""
    signs = {".": "sign", ",": "sign", "..": "sign", ",.": "sign", ". ": "sign", " .": "sign"} if sign else {}
    return signs | {" ": "apart", "-": "apart", "/": "apart", "_": "apart", "  ": "apart", "": "nothing"}


def _expected(text: str, kinds: tuple[str, ...], known: tuple[str, ...], of: dict[str, tuple[bool, ...]]) -> str:
    """By the rule itself: which places of a known article are signs is `of`, nothing here asks the code."""
    left = [article for article in known if all(
        kind == "apart" or (kind == "sign") == sign for kind, sign in zip(kinds, of[article]))]
    if len({of[article] for article in left}) == 1:
        return left[0]
    return text if not left else next((article for article in left if article == text), text)


def _orders(articles) -> list[tuple[str, ...]]:
    return [order for count in range(1, len(articles) + 1) for order in permutations(articles, count)]


def test_every_place_of_a_sign_against_every_known_set():
    cells = 0
    one = {"НВИ 2.5-4": (True,), "НВИ 25-4": (False,), "НВИ 2-5-4": (False,)}  # the last two are one part
    two = {"ТУТ 3,0/1,5": (True, True), "ТУТ 30/15": (False, False), "ТУТ 3,0/15": (True, False), "ТУТ 30/1,5": (False, True)}
    for template, of in (("НВИ 2{}5-4", one), ("ТУТ 3{}0/1{}5", two)):
        places = template.count("{}")
        for forms in product(_forms(True).items(), repeat=places):
            text = template.format(*(form for form, _ in forms))
            for known in _orders(of):
                cells += 1
                got = snap_articles([_line(text)], [(article, "партии склада") for article in known])[0]
                want = _expected(text, tuple(kind for _, kind in forms), known, of)
                assert got.article == want and (got.source == "скан УПД") == (want == text and text not in known), (text, known)
    assert cells == 12 * 15 + 144 * 64


def test_where_a_number_ends_beside_a_fraction_tells_parts_apart():
    cells = 0
    for text_sign, text_form, order in product(".,", _forms(False), _orders(("НВИ 2.5-4", "НВИ 2.54"))):
        cells += 1
        text = f"НВИ 2{text_sign}5{text_form}4"
        part = "НВИ 2.5-4" if text_form else "НВИ 2.54"
        assert snap_articles([_line(text)], [(article, "партии склада") for article in order])[0].article == (part if part in order else text), (text, order)
        # Away from a fraction a separator means nothing, as before.
        spellings = [article.replace("2.5", "325") for article in order]
        assert snap_articles([_line(f"НВИ 325{text_form}4")], [(article, "партии склада") for article in spellings])[0].article == spellings[0]
    # The sign lost, the end of the number printed: still not «2.54».
    assert snap_articles([_line("НВИ 2 5-4")], [("НВИ 2.54", "партии склада")])[0].article == "НВИ 2 5-4"
    assert snap_articles([_line("НВИ 2 54")], [("НВИ 2.5-4", "партии склада")])[0].article == "НВИ 2 54"
    assert cells == 2 * 6 * 4


@pytest.mark.parametrize(("printed", "known", "article"), [
    ("ТУТ 3 0/1 5", ("ТУТ 3,0/1,5", "ТУТ 30/15"), "ТУТ 3 0/1 5"),
    ("НВИ 2-5-4", ("НВИ 2.5-4", "НВИ 25-4"), "НВИ 2-5-4"),
    ("НВИ 2 5-4", ("НВИ 2.5-4",), "НВИ 2.5-4"), ("НВИ 2 5-4", ("НВИ 25-4",), "НВИ 25-4"),
    ("X 4 6", ("X 4,6", "X 4 6"), "X 4 6"),  # letter for letter
    ("X 4-6", ("X 4,6", "X 4 6"), "X 4-6"),
    ("X 4-5", ("X 4-.5",), "X 4-.5"), ("X 4-5", ("X 4-.5", "X 4.5"), "X 4-5"),
    ("НВИ l 5-4", ("НВИ 1,5-4", "НВИ 15-4"), "НВИ l 5-4"),
    ("43030-0001", ("430300001",), "430300001"),
])
def test_named_places(printed, known, article):
    for order in permutations(known):
        assert snap_articles([_line(printed)], [(one, "партии склада") for one in order])[0].article == article


def test_the_loose_key_finds_what_it_found():
    for article in (*_articles(), "43030-0001", "0430250600", "O430250600", "SHR-O2V", "1-962842-1", "ТВ-40 4 белая", "контакт (Male), 22-26AWG",
                    "контакт (Male),22-26AWG", "Terminal, 22-26AWG", "HD30, Size 16", "SCB01, I-DS1071", "НВИ 2, 5-4", "RG-316/U", ""):
        # with a fraction or without; only a run of signs with a comma is read anew: «2,.5»
        if not re.search(r"\d[.,]*,[.,]+\d|\d,[.,]+\d", article):
            assert _loose(article)[0] == _snap_key_before(article), article


def test_the_colour_does_not_hide_a_doubt():
    line = _line("МТ-2К 4 8/2,4 белая", "белая")
    known = [("МТ-2К 4,8/2,4 белая", "партии склада"), ("МТ-2К 48/2,4", "справочника")]
    assert snap_articles([line], known) == snap_articles([line], known[::-1]) == [line]
    assert [snap_articles([line], [one])[0].article for one in known] == [article for article, _ in known]


def _snap_before(text: str, known: list[tuple[str, str]]) -> tuple[str, str]:
    """`snap_articles` of main (15352fa85) for a line without a colour: the first of the key."""
    key = _snap_key_before(text)
    return next(((article.strip(), f"скан УПД, артикул из {origin}") for article, origin in known if key and _snap_key_before(article) == key),
                (text, "скан УПД"))


def test_an_article_without_a_fraction_snaps_as_it_did_in_any_order():
    plain = _plain_articles()
    letters: dict[str, set[str]] = {}
    for article in plain:
        letters.setdefault(_snap_key_before(article), set()).add(_letters_before(article))
    alike = {key for key, spelled in letters.items() if len(spelled) > 1}  # «S1» and «SL»: the printed one now, not the first
    lines = [article for article in plain if _snap_key_before(article) not in alike]
    assert len(lines) > 3000 and len(alike) < len(plain) / 20, (len(lines), len(alike))
    rnd = Random(11)
    for _ in range(3):
        first: dict[str, str] = {}
        known = [(article, "партии склада") for article in plain]
        rnd.shuffle(known)
        for article, _origin in known:
            first.setdefault(_snap_key_before(article), article)
        printed = [re.sub(r"[-/ ]", lambda _: rnd.choice("-/ "), article) for article in lines]
        for text, line in zip(printed, snap_articles([_line(text) for text in printed], known)):
            assert line.article == first.get(_snap_key_before(text), text), text
        for text in rnd.sample(printed, 20):  # and the whole answer against the frozen function
            line = snap_articles([_line(text)], known)[0]
            assert (line.article, line.source) == _snap_before(text, known)


def test_an_article_of_any_length_is_read_at_once():
    for text in ("1" * 20_000, "2.5-" * 20_000, "1" + "-" * 20_000 + "x", "1" + "." * 20_000 + "-", " " * 20_000 + ".5", "1. " * 20_000):
        started = time.perf_counter()
        snap_articles([_line(text)], [(text, "партии склада")])
        assert time.perf_counter() - started < 3, text[:10]


def test_a_pack_said_in_words_multiplies_a_size_form_does_not():
    """Owner 26.10: «в рулоне 100 м» × 3 рулона = 300 м; «Тр-I090EW … 9мм*16м» 2 шт stays 2 шт."""
    roll = item_line("Трубка МТ-2К 6,4/3,2мм белая (в рулоне 100 м)", Decimal(3), "шт")
    assert (roll.quantity, roll.unit, roll.packs, roll.pack, roll.pack_kind) == (Decimal(300), "м", Decimal(3), "100 м",
                                                                               "рул.")
    tape = item_line("Тр-1090EW Самоклеющаяся лента, 9мм*16м, белая", Decimal(2), "шт", supplier_code="00-26162")
    assert (tape.article, tape.quantity, tape.unit, tape.packs, tape.pack) == ("Тр-I090EW", Decimal(2), "шт", None, "")
    assert tape.supplier_code == "00-26162"
    coil = item_line("Кабель UTP 4x2x0,5 в бухте 305 м", Decimal(305), "м")
    assert (coil.quantity, coil.unit, coil.packs) == (Decimal(305), "м", Decimal(1))
    hashes = item_line("SXH-001T-P0.6##6000", Decimal(2), "шт")
    assert (hashes.quantity, hashes.unit) == (Decimal(12000), "шт")
    unread = item_line("Разъём XHP-4", None, "шт")
    assert (unread.quantity, line_answer(unread)["quantity"]) == (None, "")


@pytest.mark.parametrize(("text", "unit"), [
    ("шт", "шт"), ("шт.", "шт"), ("м", "м"), ("упак", "упак"), ("796", "шт"), ("006", "м"), ("", "шт"),
    ("компл.", "компл"), ("бобина", "бобина"),
])
def test_the_unit_a_model_read(text, unit):
    assert unit_of(text) == unit


@pytest.mark.parametrize(("text", "value"), [
    ("3", Decimal(3)), ("3.000", Decimal("3.000")), ("1 000,000", Decimal("1000.000")), ("", None), ("—", None),
    ("0", None),
])
def test_the_quantity_a_model_read(text, value):
    assert quantity_of(text) == value


def test_packs_of_a_name_that_counts_pieces_multiply_only_in_packs():
    # 26.10.2026, УПД ВсеИнструменты № 3789518: 7 упак «…, 100 шт» — Алексей принял 700 шт
    name = "Vell Наконечник штыревой втулочный, НШВ 6,0-12, 100 шт (VLnhv-6.0-12(100)) 1396474"
    packs = item_line(name, Decimal(7), "упак")
    assert (packs.quantity, packs.unit, packs.packs, packs.invoice_quantity, packs.invoice_unit) == (
        Decimal(700), "шт", Decimal(7), Decimal(7), "упак")
    pieces = item_line(name, Decimal(700), "шт")
    assert (pieces.quantity, pieces.unit, pieces.packs) == (Decimal(700), "шт", None)
    one = item_line("Набор отвёрток, 1 шт", Decimal(2), "упак")
    assert (one.quantity, one.unit) == (Decimal(2), "упак")


# --- «ARTICLE@MAKER», the seller's notation: split on the server by the rule of the «Поставка» cell ----------------------

CELLS = json.loads((Path(__file__).parent / "fixtures" / "article-maker-cell.json").read_text(encoding="utf-8"))


def _split(article: str, **model):
    line = item_line("Разъём", Decimal(1), "шт", article=article, **model)
    return line.article, line.manufacturer


@pytest.mark.parametrize("typed, article, maker", CELLS["split"])
def test_the_maker_tail_leaves_the_article(typed, article, maker):
    assert _split(typed) == (article, maker)


@pytest.mark.parametrize("kept", CELLS["whole"] + [typed for typed, *_ in CELLS["on_accept"]])
def test_an_at_that_is_no_maker_tail_leaves_the_cell_as_it_is(kept):
    assert _split(kept) == (kept, "")


def test_the_cell_splits_as_the_screen_does_on_every_real_article():
    """The screen's rule: split only with a maker and neither a pack size nor a note (the grid has no «Описание»)."""
    path = Path(__file__).parent / "fixtures" / "prod-maker-articles-1023.json"
    for text, (article, maker, pack, note) in json.loads(path.read_text(encoding="utf-8")).items():
        expected = (article, maker) if maker and not pack and not note else (" ".join(text.split()), "")
        assert _split(text) == expected, text


def test_a_maker_already_read_is_not_overwritten():
    line = item_line("Разъём", Decimal(1), "шт", article="0039012085@Molex", manufacturer="Molex Inc.")
    assert (line.article, line.manufacturer, line.maker_printed) == ("0039012085", "Molex Inc.", False)
    assert "maker_printed" not in line_answer(line)


def test_only_a_maker_that_stood_after_the_at_is_marked_printed():
    for model in ({}, {"manufacturer": "JST"}):
        assert line_answer(item_line("Разъём", Decimal(1), "шт", article="XHP-4@JST", **model))["maker_printed"] is True
    assert "maker_printed" not in line_answer(item_line("Разъём", Decimal(1), "шт", article="XHP-4", manufacturer="JST"))


def test_the_article_read_off_the_name_is_split_too_and_takes_no_size_of_a_series_code():
    line = item_line("Колодка XHP-4@JST", Decimal(5), "шт")
    assert (line.article, line.manufacturer) == ("XHP-4", "JST")
    assert line.name == "Колодка XHP-4@JST"  # the printed name stays as printed
    # with a size after it the article read takes it, as before, and stays whole: the size is not lost
    sized = item_line("Колодка XHP-4@JST белая 2,5 мм", Decimal(5), "шт")
    assert (sized.article, sized.manufacturer) == ("XHP-4@JST 2,5", "")
    # a model that dropped the tail itself: the read article is the same one, with the maker it names
    model = item_line("Колодка XHP-4@JST", Decimal(5), "шт", article="XHP-4")
    assert (model.article, model.manufacturer) == ("XHP-4", "JST")
    # another article of the model wins, and the maker of the read one is not given to it
    other = item_line("Колодка XHP-4@JST", Decimal(5), "шт", article="B4B-XH-A")
    assert (other.article, other.manufacturer) == ("B4B-XH-A", "")


def test_the_split_article_snaps_to_the_known_one():
    lines = [item_line("Колодка XHP-4@JST", Decimal(5), "шт")]
    assert snap_articles(lines, [("XHP-4", "склада")])[0].source == "скан УПД, артикул из склада"


def test_the_sellers_code_of_an_edo_row_is_split_too():
    line = line_from_item("Колодка", "XHP-4@JST", "шт", "796", Decimal(5))
    assert (line.article, line.manufacturer, line.supplier_code) == ("XHP-4", "JST", "XHP-4@JST")



@pytest.mark.parametrize("name", ["Наконечник НШВИ 1,5-8@КВТ", "МТ-2К@RUICHI 6,4/3,2 белая", "МТ-2К@RUICHI 6х2"])
def test_an_article_read_off_the_name_stays_whole_under_the_same_rule(name):
    line = item_line(name, Decimal(1), "шт")
    assert "@" in line.article and line.manufacturer == ""


def test_a_ferrule_with_its_maker_does_not_snap_to_a_foreign_number():
    line = item_line("Наконечник НШВИ 1,5-8@КВТ", Decimal(1), "шт")
    assert snap_articles([line], [("58", "склада")])[0].article == line.article != "5-8"


def test_sizes_of_one_series_stay_two_articles():
    articles = {item_line(f"Трубка МТ-2К@RUICHI {size} белая", Decimal(1), "м").article
                for size in ("6,4/3,2", "4,8/2,4")}
    assert len(articles) == 2 and all("@RUICHI" in article for article in articles)


def test_a_printed_maker_is_not_replaced_by_the_maker_of_the_known_article():
    line, = snap_articles([item_line("Колодка XHP-4@CONNFLY", Decimal(1), "шт")], [("XHP-4", "склада JST")])
    assert (line.article, line.manufacturer) == ("XHP-4", "CONNFLY")


AS_MAIN = json.loads((Path(__file__).parent / "fixtures" / "upd-lines-as-main.json").read_text(encoding="utf-8"))


def _read_as(path: str, text: str) -> UpdLine:
    if path == "model":
        return item_line("Разъём", Decimal(3), "шт", article=text)
    if path == "name":
        return item_line(f"Колодка {text} белая 2,5 мм", Decimal(3), "шт")
    if path == "edo":
        return line_from_item("Колодка", text, "шт", "796", Decimal(3))
    found = parse_upd_lines(f"1 |{text} 796 шт 5,000 1,00 5,00")
    return found[0] if found else None


@pytest.mark.parametrize("name, quantity, unit, expected", AS_MAIN["lines"])
def test_a_line_with_a_pack_or_metres_reads_as_it_did_on_main(name, quantity, unit, expected):
    line = item_line(name, Decimal(quantity), unit)
    assert [line.article, str(line.quantity), line.unit, str(line.invoice_quantity), line.invoice_unit, str(line.packs),
            line.pack, line.pack_kind] == expected


@pytest.mark.parametrize("path", ["model", "name", "text", "edo"])
def test_a_line_without_an_at_reads_as_it_did_on_main(path):
    """The table was written by `upd_lines` of main before the split (611c7c929)."""
    for text, expected in AS_MAIN[path]:
        line = _read_as(path, text)
        got = None if line is None else [line.article, line.manufacturer, line.name, str(line.quantity), line.unit]
        assert got == expected, text
