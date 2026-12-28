"""A hookup wire is never named by another colour (owner's photo, 28.12.2026): `wire_names` and everyone who asks it —
the spec («Снабжение», the generator), «article-info» of a delivery, «Принять», the refresh of old lot names."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from decimal import Decimal

from uuid import uuid4

import pytest

from app.modules.references.core_colors import _PALETTE, colour_name, is_wire_name_colour, name_colours
from app.modules.references.domain import TechOperationTab
from app.workflows.item_names import REF, SITE, SPEC, STOCK, ReferenceNames, StockNames, resolve_name
from app.workflows.lot_names_refresh import Catalog, plan_changes
from app.workflows.wire_names import DOCUMENT, Offer, WireRows, choose, of_its_colour, is_wire, name_problem, names_other_colour, worth_reading
from app.modules.warehouse.domain import StockLot

MARK = "НВ-4 600 0,20"


@dataclass
class Ref:
    fields: dict
    tab: object = TechOperationTab.WIRE


@dataclass
class Lot:
    article: str
    name: str
    grn: str = "PPM.26.000001"
    item_type: str = "Провод Монтажный"


def base(*colours: str, mark: str = MARK) -> ReferenceNames:
    return ReferenceNames([Ref({"Марка": mark, "Тип провода": "монтажный", "Цвет": colour}) for colour in colours])


ONE, SEVERAL = ("чёрный",), ("зелёный", "чёрный", "жёлто-зелёный", "бело-синий", "красный")
# how the document writes the colour → its palette name; None — it names none, or two, or one nobody can tell
WRITTEN = {
    "черный": "чёрный", "Чёрный": "чёрный", "ЧЕРНЫЙ,": "чёрный", "черн.": "чёрный", "чр": "чёрный", "чёрная": "чёрный", "BK": "чёрный",
    "ж/з": "жёлто-зелёный", "желто-зеленый": "жёлто-зелёный", "жёлто - зелёный": "жёлто-зелёный", "зелено-желтый": "жёлто-зелёный",
    "бело-синий": "бело-синий", "чёрно-красный": "чёрно-красный", "з/ж": "жёлто-зелёный", "кр.": "красный", "красная": "красный",
    "": None, "цветной": None, "100 м/кор": None, "черный, красный": None, "красный (зеленый)": None, "красный/черный/белый": None,
    "белый/синий": None, "черный/красный": None, "желтый/зеленый": None, "б/к": None, "с-к": None, "кр-ч": None,
    "фиолетовый": "фиолетовый", "темно-зеленый": "тёмно-зелёный", "темно-красный": "темно-красный",
}


@pytest.mark.parametrize(("written", "colour"), WRITTEN.items())
def test_a_document_colour_is_read_by_the_palette(written, colour):
    found = name_colours(f"Провод {MARK} {written} 100м")
    assert (found == (colour,)) if colour else len(found) != 1


def test_every_colour_of_the_palette_is_read_from_a_name():
    for name, _stem, aliases in _PALETTE:
        for word in (name, *aliases):
            if is_wire_name_colour(word):
                assert name_colours(f"Провод ПВАМ 0,35 {word}") in ((name,), ()), word
        assert name_colours(f"Провод ПВАМ 0,35, {name}") == (name,)


def test_words_of_a_wire_name_are_no_colours():
    for text in ("Провод МГТФ 0,12 (цветной МГТФ)", "Силиконовый провод 28AWG", "UL1061 28AWG SR-PVC", "ПуГВ 1,0 1 кор.", "Провод НВ-4 сер. 123",
                 "Провод МС 16-13 0,08 ТУ 16-505.083-78", "Кабель CCCU-4G 28AWG"):
        assert name_colours(text) == (), text
    assert name_colours("Провод ПВ-3 хаки", ("хаки",)) == ("хаки",) and colour_name("Хаки") == "хаки"


# ── the photo ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_photo_two_rows_of_one_mark_each_get_their_own_name():
    lots = [Offer(f"Провод НВ-4 600, 0,20, {colour}", f"партия {grn}", "Провод Монтажный")
            for colour, grn in (("зеленый", "PPM.26.000009"), ("черный", "PPM.26.000003"))]
    for rows in ((), WireRows([{"Марка": MARK, "Цвет": colour} for colour in SEVERAL]).of(MARK)):  # the mark in the base or not
        got = [choose(MARK, (f"Провод НВ-4 600 0,20 {colour}",), rows, lots) for colour in ("черный", "зеленый")]
        assert [(item.name, item.doubt) if item else (lots[0].name, "") for item in got] == [
            ("Провод НВ-4 600, 0,20, черный", ""), ("Провод НВ-4 600, 0,20, зеленый", "")]


# ── base × text × caller ───────────────────────────────────────────────────────────────────────────────────────────


def _lots(*colours: str) -> list[Lot]:
    return [Lot(MARK, f"Провод НВ-4 600, 0,20, {colour}".rstrip(", "), f"PPM.26.00000{index}") for index, colour in enumerate(colours)]


def _receipt(document: str, colours: tuple, lots: list[Lot]) -> tuple[str, str]:
    """What «article-info» leaves in the row: its name by the base or a lot, else the document's; and the doubt."""
    book = base(*colours)
    offers = [Offer(lot.name, lot.grn, lot.item_type) for lot in lots]
    choice = choose(MARK, (document,), book.wire_rows(MARK), offers, book.wire_text)
    return (offers[0].name if offers else document, "") if choice is None else (choice.name, choice.doubt)


def _spec(document: str, colours: tuple, lots: list[Lot]) -> tuple[str, str]:
    shown = resolve_name(MARK, document, "https://shop.example/x", base(*colours), StockNames(lots))
    return shown.name, shown.hint if "— проверьте" in shown.hint else ""


@pytest.mark.parametrize("caller", [_receipt, _spec])
@pytest.mark.parametrize("stock", [(), ("зеленый",), ("зеленый", "черный"), ("",)])
@pytest.mark.parametrize("colours", [(), ONE, SEVERAL], ids=["not-in-base", "one", "several"])
@pytest.mark.parametrize("written", WRITTEN)
def test_the_name_never_says_another_colour(caller, stock, colours, written):
    document, said = f"Провод {MARK} {written}".strip(), WRITTEN[written]
    name, doubt = caller(document, colours, _lots(*stock))
    named = name_colours(name)
    if said:
        assert named in ((said,), ()), name
        assert named == (said,), name  # never dropped either
        assert bool(doubt) == (bool(colours) and said not in colours)
    elif doubt:
        assert " ".join(document.split()) == name  # the document's own words, nothing guessed
    else:
        assert named == () or colours == ONE and named == ONE, name


def test_one_base_row_reads_as_before():
    book, lots = base("чёрный"), [Offer("Провод НВ-4 600, 0,20, черный", "", "Провод Монтажный")]
    for document in ("", f"Провод {MARK}", f"Провод {MARK} черный", f"Провод {MARK} чёрн."):
        assert choose(MARK, (document,), book.wire_rows(MARK), lots) is None
    assert resolve_name(MARK, "", "", book, StockNames()).name == book.name(MARK) == f"Провод {MARK} мм²"


def test_a_wire_of_one_base_colour_is_not_named_by_it_when_the_document_says_another():
    lots = [Offer("Провод НВ-4 600, 0,20, черный", "", "Провод Монтажный")]
    choice = choose(MARK, (f"Провод {MARK} красный",), base("чёрный").wire_rows(MARK), lots)
    assert (choice.name, choice.source) == (f"Провод {MARK} красный", DOCUMENT)
    assert choice.doubt == "цвета «красный» у этой марки в базе нет — проверьте"


def test_other_items_are_not_asked_about_a_colour():
    tubes = [Offer("Трубка ТУТ 3/1,5 черная", "", "Термоусадка")]
    assert choose("ТУТ 3/1,5", ("Трубка ТУТ 3/1,5 красная",), (), tubes) is None
    assert name_problem("XHP-4", "Корпус XHP-4", "Корпус XH чёрный", "Корпус", ()) == ""
    assert name_problem("XHP-4", "Корпус XHP-4 белый", "Корпус XH", "Корпус", ()) == ""
    assert choose("0,5", ("Наконечник для провода синий",), (), [Offer("Наконечник для провода красный", "", "Наконечник")]) is None


@pytest.mark.parametrize("article", ["НВ-4 600 0,20", "HB-4 600 0.2", "нв4 600 0,200", "Провод НВ-4 600 0,20", "НВ-4 600 0,20 черный", "НВ-4 600 0,20, ж/з"])
def test_a_mark_is_found_in_any_spelling(article):
    assert len(base(*SEVERAL).wire_rows(article)) == len(SEVERAL)


@pytest.mark.parametrize("article", ["НВ-4 600 0,35", "НВ-4 0,20", "НВМ 600 0,20", "", "НВ-4 600"])
def test_another_mark_is_not_found(article):
    assert base(*SEVERAL).wire_rows(article) == ()


LAST = ("", f"Провод {MARK}", f"Провод {MARK} черный", f"Провод {MARK} зеленый", f"Провод {MARK} малиновый", f"Провод {MARK} черный/красный")
BASES = {"none": (), "blank": ("",), "black": ("чёрный",), "red": ("красный",), "several": SEVERAL, "odd": ("чёрный", "", "белый/синий")}


@pytest.mark.parametrize("colours", BASES.values(), ids=BASES)
@pytest.mark.parametrize("written", WRITTEN)
@pytest.mark.parametrize(("mark", "kind"), [(MARK, "Провод Монтажный"), (MARK, "Кабель"), ("ПВ-3 0,5", "Провод Монтажный"), ("ПВ-3 0,5", "Кабель"), ("ПВ-3 0,5", "")],
                         ids=["series", "series, a cable", "no series", "no series, a cable", "no series, no type"])
def test_the_invariant_of_a_name_put_by_the_program(colours, written, mark, kind):
    """Never a colour other than the document's, never a dropped one; every other case is a question — for what
    «article-info» offers and, whatever name a request brings, for what «Принять» lets through without a word."""
    book = base(*colours, mark=mark)
    rows, said = book.wire_rows(mark), name_colours(f"{mark} {written}")
    # Outside the series, the base and the word «Провод» nothing says it is a wire: such a line reads as on main.
    documents = [f"Провод {mark} {written}".strip()] + ([f"{mark} {written}".strip()] if colours or mark == MARK else [])
    of_base = tuple(dict.fromkeys(filter(None, map(colour_name, colours))))

    def kept(name: str) -> bool:
        named = name_colours(name)
        return len(said) < 2 and (named == said or not said and len(of_base) == 1 and named == of_base)

    names = [name.replace(MARK, mark).removeprefix("" if kind == "Провод Монтажный" else "Провод ") for name in LAST]
    for document, last, older in product(documents, names, names):
        offers = [Offer(name, "", kind) for name in (last, older) if name]
        # what the callers ask before the base is read: a line it lets by puts no colour and drops none
        if not (worth_reading(mark, document) or any(worth_reading("", offer.name, item_type=kind) for offer in offers)):
            assert not said and not any(name_colours(offer.name) for offer in offers)
            continue
        choice = choose(mark, (document,), rows, offers, book.wire_text)
        name = next((offer.name for offer in offers), document) if choice is None else choice.name
        if choice is not None and choice.doubt:
            assert name == document
        else:
            assert kept(name), (last, older, name)
            assert name_problem(mark, document, name, kind, rows, offers) == "", (last, older, name)  # no second question
        for brought in filter(None, names):
            if not worth_reading(mark, brought, document, item_type=kind):
                assert not said and not name_colours(brought)
            elif not name_problem(mark, document, brought, kind, rows, offers):
                assert kept(brought), (last, older, brought)


def test_a_base_name_reads_back_to_its_colour():
    for colour in ("белый/синий", "кор", "Жёлто-зелёный", "хаки", "black"):
        row = base(colour, "фиолетовый").wire_rows(MARK)[0]
        shown = resolve_name(MARK, f"Провод {MARK} {row.colour}", "", base(colour, "фиолетовый"), StockNames())
        assert name_colours(shown.name, (colour,)) == (row.colour,), shown.name


@pytest.mark.parametrize("name", ["Силиконовый провод 28AWG красный", "МГТФ 0,12 белый", "UL1007 22AWG черный"])
def test_a_wire_is_known_by_its_mark_without_a_type(name):
    assert is_wire(name) and is_wire("", "", name.rsplit(" ", 1)[0])
    assert names_other_colour(name, "", name.rsplit(" ", 1)[0], "")


def test_the_colour_list_of_the_mirror_sheet_is_its_colours():
    book = ReferenceNames([Ref({"Марка": "ПВАМ 0,35", "Цвета": "красный, чёрный"})])
    assert resolve_name("ПВАМ 0,35", "Провод ПВАМ 0,35 черный", "", book, StockNames()).name == "Провод ПВАМ 0,35 мм² чёрный"


# ── the spec ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_spec_takes_the_colour_from_its_own_text():
    book, stock = base(*SEVERAL), StockNames(_lots("зеленый", "черный"))
    by_name = resolve_name(MARK, f"Провод {MARK} черный", "", book, stock)
    assert (by_name.name, by_name.source) == (f"Провод {MARK} мм² чёрный", REF)
    by_article = resolve_name(f"{MARK} красный", "", "", book, stock)
    assert (by_article.name, by_article.source) == (f"Провод {MARK} мм² красный", REF)
    # the estimator changed the wire: the used one says the colour, not the КД article
    changed = resolve_name("ПВАМ 0,35 зеленый", f"{MARK} черный", "", book, stock)
    assert (changed.name, changed.source) == (f"Провод {MARK} мм² чёрный", REF)


def test_a_spec_row_with_the_article_only_shows_the_article_and_says_why():
    shown = resolve_name(MARK, "", "", base(*SEVERAL), StockNames(_lots("зеленый")))
    assert (shown.name, shown.source) == (MARK, SPEC)
    assert shown.hint.endswith(". В спецификации цвет не указан — проверьте")


def test_a_wire_out_of_the_base_takes_only_the_lot_of_its_colour():
    stock, link = StockNames(_lots("зеленый", "черный")), "https://shop.example/x"
    black = resolve_name(MARK, "Провод НВ-4 600 0,20 черный, купить", link, ReferenceNames(), stock)
    assert (black.name, black.source) == ("Провод НВ-4 600, 0,20, черный", STOCK) and "PPM.26.000001" in black.hint
    white = resolve_name(MARK, "Провод НВ-4 600 0,20 белый", link, ReferenceNames(), stock)
    assert white.source == SITE and name_colours(white.name) == ("белый",)


# ── «Принять» ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_server_names_what_is_wrong_with_the_colour():
    rows = base(*SEVERAL).wire_rows(MARK)
    wire = "Провод Монтажный"
    assert name_problem(MARK, f"Провод {MARK} черный", "Провод НВ-4 600, 0,20, зеленый", wire, rows) \
        == "Цвет по УПД: чёрный, в наименовании — зелёный. Подтвердите цвет в строке или впишите другой"
    assert name_problem(f"{MARK} черный", "", "Провод зеленый", wire, rows).startswith("Цвет по артикулу: чёрный, ")
    assert name_problem(MARK, f"Провод {MARK} черный", "Провод НВ-4 600, 0,20, чёрн.", wire, rows) == ""
    assert "в наименовании — без цвета. " in name_problem(MARK, f"Провод {MARK} черный", f"Провод {MARK}", wire, rows)
    assert name_problem(MARK, f"Провод {MARK}", f"Провод {MARK}", wire, rows).startswith("В УПД цвет не указан — проверьте. ")
    assert name_problem(MARK, "", "Провод НВ-4 600, 0,20, зеленый", wire, rows).startswith("Цвет провода не указан — впишите его в наименование. ")
    # neither the base nor a lot knows the mark: only what the row itself says
    assert name_problem("ПВ-9 1", "Провод ПВ-9 1", "Провод ПВ-9 1", wire, ()) == ""
    assert name_problem("ПВ-9 1", "Провод ПВ-9 1 синий", "Провод ПВ-9 1 красный", wire, ()) != ""


# ── the refresh of old lot names ───────────────────────────────────────────────────────────────────────────────────


def _stock_lot(name: str, grn: str, upd_name: str = "") -> StockLot:
    return StockLot(id=uuid4(), version=1, warehouse="ЦАР", grn=grn, package="", article=MARK, series="", name=name,
                    item_type="Провод Монтажный", purpose="", unit="м", storage_location="1F4", inbound=Decimal(1),
                    written_off=Decimal(0), reserved=Decimal(0), source_receiving_ids=(), upd_name=upd_name)


def test_the_refresh_gives_a_lot_no_name_of_another_colour():
    green = _stock_lot("Провод НВ-4 600, 0,20, зеленый", "PPM.26.000009")
    black = _stock_lot(MARK, "PPM.26.000003", f"Провод {MARK} черный")
    unknown = _stock_lot(MARK, "PPM.26.000002")
    twin = _stock_lot(MARK, "PPM.26.000001", f"Провод {MARK} зелен.")
    plan = plan_changes([green, black, unknown, twin], Catalog())
    assert {item.lot_id: item.now for item in plan.changes if item.field == "name"} == {twin.id: green.name}


# ── any other item ─────────────────────────────────────────────────────────────────────────────────────────────────


ITEMS = {"tube": ("ТУТ 3/1,5", "Трубка термоусадочная ТУТ 3/1,5", "Термоусадка"), "housing": ("XHP-4", "Корпус JST XH", "Соединитель"),
         "lug": ("НВИ 1,5-4", "Наконечник для провода", "Наконечник"), "mark of no series": ("ПВ-3 0,5", "ПВ-3 0,5", "Кабель"),
         "multicore": ("ПВС 3x1,5", "Кабель ПВС 3x1,5", "Кабель"), "no type": ("Z-1", "Стяжка", "")}
# Texts and the colours a person reads in them: written by hand here, never by the reader under test.
TEXTS = {"": set(), "черный": {"чёрный"}, "черная": {"чёрный"}, "белая": {"белый"}, "красн.": {"красный"}, "желто-зеленая": {"жёлто-зелёный"},
         "красный с белой полосой": {"красный", "белый"}, "белый/черный": {"белый", "чёрный"}, "«Красная линия» черный": {"красный", "чёрный"},
         "4pin роз.": set(), "хаки": set()}


@pytest.mark.parametrize(("article", "title", "kind"), ITEMS.values(), ids=ITEMS)
def test_no_item_is_named_by_colours_its_document_does_not_say(article, title, kind):
    """The name put says exactly the colours of the line, or none, or it is the document's own text; a line without a colour
    keeps the last lot's name, as on main. The colours of the line are the document's, the article's only when it is silent."""
    checked = 0
    for (written, in_document), in_article, (last, of_last), (older, of_older), card in product(
            TEXTS.items(), ("", "черный", "белая"), TEXTS.items(), TEXTS.items(), ("", "красн.")):
        own = f"{article} {in_article}".strip()
        document = f"{title} {written}".strip()
        line = in_document or TEXTS[in_article]
        lots = [Offer(f"{title} {last}".strip(), "new", kind), Offer(f"{title} {older}".strip(), "old", kind)]
        colours = {lots[0].name: of_last, lots[1].name: of_older, document: in_document}
        # a nomenclature card of another size stands between the lots: its key has no «.» and «/»
        offers = [lots[0], Offer(f"Чужой размер {card}".strip(), "card", kind, lot=False), lots[1]]
        choice = of_its_colour(own, document, lots[0].name, offers)
        name = lots[0].name if choice is None else choice.name
        assert name in colours, name  # never the card's
        if line:
            assert name == document or colours[name] in (set(), line), (document, name)
        else:
            assert name == lots[0].name
        if of_last in (set(), line):
            assert name == lots[0].name  # nothing speaks against it
        elif len(line) == 1 and of_older == line:
            assert name == lots[1].name
        assert name_problem(own, document, name, kind, (), lots) == ""  # what was put is not asked about
        for brought in lots:  # a request that skips the screen
            asked = name_problem(own, document, brought.name, kind, (), lots)
            assert bool(asked) == bool(line and colours[brought.name] - line), (document, brought.name)  # a colour the line does not name
        checked += 1
    assert checked == len(TEXTS) ** 3 * 3 * 2


@pytest.mark.parametrize(("article", "title", "kind"), ITEMS.values(), ids=ITEMS)
def test_the_spec_and_the_refresh_keep_the_same_rule(article, title, kind):
    for (written, in_document), (last, of_last) in product(TEXTS.items(), TEXTS.items()):
        document, name = f"{title} {written}".strip(), f"{title} {last}".strip()
        shown = resolve_name(article, document, "https://shop.example/x", ReferenceNames(), StockNames([Lot(article, name, "PPM.26.000001", kind)]))
        if shown.source == STOCK and in_document:
            assert of_last in (set(), in_document), (document, shown.name)
        assert names_other_colour(name, kind, article, document) == bool(in_document and of_last and of_last != in_document)


def test_a_lot_of_another_size_stands_in_for_nobody():
    """`compact` reads «ТУТ 3.0/1.5» and «ТУТ 30/15» as one article."""
    stock = StockNames([Lot("ТУТ 3,0/1,5", "Трубка 3/1,5 черная"), Lot("ТУТ 30/15", "Трубка 30/15 красная"), Lot("тут 3.0/1.5", "Трубка 3/1,5 красная")])
    assert [offer.name for offer in stock.offers("ТУТ 3.0/1.5")] == ["Трубка 3/1,5 черная", "Трубка 3/1,5 красная"]
    assert resolve_name("ТУТ 3.0/1.5", "Трубка ТУТ 3.0/1.5 красная", "https://shop.example/x", ReferenceNames(), stock).name == "Трубка 3/1,5 красная"
    # a wire: a card of another size does not stand in either
    offers = [Offer("Провод НВ-4 600 0,20 черный"), Offer("Провод НВ-4 60 00,20 зеленый", lot=False), Offer("Провод НВ-4 600 0,20 зелен.")]
    assert choose(MARK, (f"Провод {MARK} зеленый",), (), offers).name == "Провод НВ-4 600 0,20 зелен."
    assert choose(MARK, (f"Провод {MARK} зеленый",), (), offers[:2]).source == DOCUMENT


def test_a_lot_spelled_with_another_punctuation_is_still_of_the_article():
    """Review of #1787: «НВ-4 600, 0,20» in the calculation, «НВ-4 600 0,20» on the lot — the colour of one lot was put
    without the mark, for the lot was found by the loose key only."""
    stock, link = StockNames(_lots("зеленый")), "https://shop.example/x"
    for stored in ("", "Провод НВ-4 600, 0,20 купить"):
        shown = resolve_name("НВ-4 600, 0,20", stored, link, ReferenceNames(), stock)
        assert not name_colours(shown.name) and shown.hint.endswith(". В спецификации цвет не указан — проверьте"), shown
    green = resolve_name("НВ-4 600, 0,20", "Провод НВ-4 600, 0,20 зеленый", link, ReferenceNames(), stock)
    assert (green.name, green.source) == ("Провод НВ-4 600, 0,20, зеленый", STOCK)


def test_a_name_that_leaves_a_colour_out_is_put_never_and_asked_never():
    document, name = "Корпус белый, контакт золото", "Корпус XH белый"
    assert name_problem("XHP-4", document, name, "Соединитель", ()) == ""
    assert of_its_colour("XHP-4", document, name, [Offer(name)]).name == document
    assert name_problem("XHP-4", document, "Корпус XH чёрный", "Соединитель", ()) != ""


def test_a_socket_is_not_pink_and_a_wire_is():
    assert not worth_reading("XHP-4", "Разъём XH 4pin роз.", item_type="Соединитель") and worth_reading("ПВАМ 0,35", "ПВАМ 0,35 роз.")
    assert name_problem("XHP-4", "Разъём XH 4pin роз.", "Разъём XH 4pin чёрный", "Соединитель", ()) == ""
    assert name_colours("Провод ПВАМ 0,35 роз.") == ("розовый",)
