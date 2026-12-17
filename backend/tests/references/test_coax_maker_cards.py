"""Кабели по изготовителю и артикулу (владелец 01.12.2026: «надо учесть, чтобы выбирать какой провод; я же просил
заполнять БД как раз для этого»): карточка изготовителя с данными его документа, выбор её в сборке, карточка типа —
запасной вариант; «КСВН по полосам» разъёмов."""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.modules.references.cable_structure import (
    ATTENUATION_UNITS, alias_dia_rows, cards_from_seed, chosen_card, names_from_articles, type_card,
)
from app.modules.references.coax_vswr import assembly_cable_card
from app.modules.references.coax_vswr_bands import (
    VSWR_BANDS_COLUMN, VSWR_BANDS_SOURCE_COLUMN, bands_label, bands_problem, bands_text, parse_vswr_bands, seed_changes,
    seed_entries,
)
from app.modules.references.domain import ReferenceValidationError
from app.modules.references.load_cables import ARTICLES_FILE, BANDS_FILE, DEFAULT_FILE, read_seed
from app.workflows.techcard_build import enrich_coax_vswr_norm

BS1889 = "RG-58 C/U"  # the shop's RG-58 C/U is Baltic Signal BS1889 (PR #1084 has the same card)
PASSPORT = "https://baltic-signal.ru/upload/shop_3/1/1/4/item_1146/shop_property_file_1146_1409.pdf"


def _type(name="RG-58", **extra):
    return {"name": name, "max_operating_ghz": 1, "sources": ["https://belden.com/8262"],
            "attenuation": [{"freq_mhz": 100, "value": 4.9, "unit": "dB/100ft", "source": "https://belden.com/8262"}], **extra}


def _maker(**extra):
    return {"name": BS1889, "maker": "Baltic Signal", "article": "BS1889", "type": "RG-58",
            "rated_span": {"from_mhz": 0, "to_ghz": 6}, "sources": [PASSPORT],
            "documents": [{"title": "Паспорт", "url": PASSPORT, "kind": "passport"}],
            "construction": {"core": {"material": "медь лужёная витая", "d_mm": 0.92},
                             "dielectric": {"material": "ПЭ сплошной", "d_mm": 2.95},
                             "shield": {"type": "оплётка алюминий омеднённый лужёный", "d_mm": 3.5}},
            "attenuation": [{"freq_mhz": 150, "value": 19.3, "unit": "dB/100m", "source": PASSPORT},
                            {"freq_mhz": 3000, "value": 114, "unit": "dB/100m", "source": PASSPORT}], **extra}


def test_a_maker_card_carries_its_maker_article_rated_span_and_documents():
    base, card = cards_from_seed([_type(), _maker()])
    assert (card.maker, card.article, card.base_type, card.is_maker_card) == ("Baltic Signal", "BS1889", "RG-58", True)
    assert (card.min_operating_mhz, card.max_operating_ghz) == (Decimal(0), Decimal(6))
    assert [(doc.kind, doc.url) for doc in card.documents] == [("passport", PASSPORT)]
    # dB/100 m as published, dB/m derived
    assert [(point.unit, point.loss_db_m) for point in card.attenuation] == [("dB/100m", Decimal("0.1930")), ("dB/100m", Decimal("1.1400"))]
    assert type_card(card, [base, card]) is base and type_card(base, [base, card]) is base and not base.is_maker_card


@pytest.mark.parametrize("change, message", [
    ({"article": ""}, "и изготовитель, и артикул"),
    ({"type": ""}, "укажите тип кабеля"),
    ({"sources": [], "documents": []}, "нет источника"),
    ({"attenuation": [{"freq_mhz": 150, "value": 19.3, "unit": "dB/100m"}]}, "нет источника"),
    ({"attenuation": [{"freq_mhz": 150, "value": 19.3, "unit": "dB/100 yd", "source": PASSPORT}]}, "единица затухания"),
    ({"documents": [{"title": "Паспорт", "url": "файл.pdf"}]}, "нет ссылки"),
    ({"rated_span": {"from_mhz": 7000, "to_ghz": 6}}, "выше конца"),
])
def test_the_loader_refuses_a_maker_card_without_what_the_document_gives(change, message):
    with pytest.raises(ReferenceValidationError, match=message):
        cards_from_seed([_type(), _maker(**change)])


def test_the_loader_refuses_a_maker_card_of_an_unknown_type_or_a_repeated_article():
    with pytest.raises(ReferenceValidationError, match="нет карточки типа «RG-59»"):
        cards_from_seed([_type(), _maker(type="RG-59")])
    with pytest.raises(ReferenceValidationError, match="повторяется"):
        cards_from_seed([_type(), _maker(), _maker(name="RG-58 C/U BS1889 (2)")])
    with pytest.raises(ReferenceValidationError, match="только карточке изготовителя"):
        cards_from_seed([_type(type="RG-58")])


def test_the_committed_maker_cards_are_sourced_in_known_units():
    cards = cards_from_seed(read_seed(DEFAULT_FILE))
    makers = [card for card in cards if card.is_maker_card]
    assert {card.article for card in makers} >= {"BS1889", "BS1872", "BS1896", "BS1919", "BS3036", "BS8046", "BS2402"}
    for card in makers:
        assert card.sources and any(doc.kind == "passport" for doc in card.documents), card.name
        assert card.attenuation and all(point.source and point.unit in ATTENUATION_UNITS for point in card.attenuation)
        assert card.max_operating_ghz and not type_card(card, cards).is_maker_card
    bs1889 = next(card for card in makers if card.article == "BS1889")
    # the passport beats the web page (owner 01.12.2026): «Рабочая частота 0–6000 МГц», the page's «до 3 ГГц» in the
    # note; 114 дБ/100 м at 3000 МГц, return loss ≥ 20 дБ
    assert bs1889.name == BS1889 and bs1889.max_operating_ghz == 6 and bs1889.params["return_loss_db"] == 20
    assert "до 3 ГГц" in bs1889.max_operating_note and bs1889.span_to_ghz == 6
    assert bs1889.attenuation[-1].freq_mhz == 3000 and bs1889.attenuation[-1].loss_db_m == Decimal("1.14")


def _committed():
    cards = cards_from_seed(read_seed(DEFAULT_FILE))
    plan = names_from_articles(read_seed(ARTICLES_FILE), cards)
    assert not plan.refused
    from dataclasses import replace
    return [replace(card, full_name=plan.names[card.name_key].full_name, aliases=plan.names[card.name_key].aliases)
            for card in cards]


def test_a_supplier_offer_whose_specification_is_the_makers_passport_names_the_makers_card():
    cards = _committed()
    by_name = {card.name: card for card in cards}
    aliases = {alias.alias for alias in by_name[BS1889].aliases}
    assert {"Кабель RG-58 C/U (черный)", "1893", "BS1889"} <= aliases
    # 831К. КБ1/КБ2: the BOM cable «RG58C/U» (ГСМ Репитеры, арт. 1893) → Baltic Signal BS1889
    assert assembly_cable_card(cards, {"cableArt": "RG58C/U", "cableName": "RG58C/U"}).name == BS1889
    # a BOM that names the type stays on the type card
    assert assembly_cable_card(cards, {"cableArt": "RG316"}).name == "RG-316"
    assert assembly_cable_card(cards, {"cableArt": "Кабель RG-316 50 Ом"}).name == "RG-316 Baltic Signal BS3036"


def test_the_technologists_choice_wins_and_a_missing_choice_falls_back_to_the_type_card():
    cards = _committed()
    chosen = {"cableArt": "RG316", "cableCard": "RG-316 Baltic Signal BS3036"}
    assert assembly_cable_card(cards, chosen).article == "BS3036"
    assert chosen_card(cards, "rg-316 baltic signal bs3036").article == "BS3036"
    # the base no longer has the picked card — the BOM cable's card, here the type card
    assert assembly_cable_card(cards, {"cableArt": "RG316", "cableCard": "RG-316 Нет такого"}).name == "RG-316"
    assert assembly_cable_card(cards, {"cableCard": "", "cableArt": ""}) is None


def test_the_norm_uses_the_picked_cards_loss_and_rated_frequency():
    cards = _committed()
    rows = ({"coaxArticle": "SMA-C58P", "coaxWire": "RG-58", "КСВ": "≤1,2", "Частота до, ГГц": "12,4"},)
    config = {"mode": "coax", "coax": {"cableLength": 510, "cableArt": "RG58C/U", "cableName": "RG58C/U",
                                       "sideA": {"article": "SMA-C58P"}, "sideB": {"article": "SMA-C58P"}}}
    norm = enrich_coax_vswr_norm(config, rows, cards)["coax"]["vswrNorm"]
    assert norm["cable"]["name"] == BS1889 and norm["bandMhz"][1] == 6000.0 and norm["cable"]["lossDbM"] > 0
    picked = enrich_coax_vswr_norm({**config, "coax": {**config["coax"], "cableCard": "RG-58"}}, rows, cards)
    # the type card (Belden 8262): another loss, no rated frequency — the top of its range, 1 ГГц (#1084)
    assert picked["coax"]["vswrNorm"]["cable"]["name"] == "RG-58" and picked["coax"]["vswrNorm"]["bandMhz"][1] == 1000.0
    assert picked["coax"]["vswrNorm"]["cable"]["lossDbM"] != norm["cable"]["lossDbM"]


def test_a_maker_card_without_a_d_row_gives_its_names_its_own_diameters():
    cards = _committed()
    index = {"rg316": {"Кабель": "RG-316", "D1": "0,5", "D2": "1,48", "D3": "1,95"}}
    rows = {row["Кабель"]: row for row in alias_dia_rows(index, cards)}
    assert rows["Кабель RG-316 50 Ом"] == {"Кабель": "Кабель RG-316 50 Ом", "D1": "0,5", "D2": "1,48", "D3": "1,95"}
    assert rows["1893"] == {"Кабель": "1893", "D1": "0,92", "D2": "2,95", "D3": "3,5"}  # BS1889 passport


# --- «КСВН по полосам» ---

def test_bands_are_stored_as_the_step_list_the_norm_reads():
    text = bands_text([(3, 1.09), (1, 1.07), (6, 1.22)])
    assert json.loads(text) == [{"to_ghz": 1, "vswr": 1.07}, {"to_ghz": 3, "vswr": 1.09}, {"to_ghz": 6, "vswr": 1.22}]
    assert parse_vswr_bands(text) == ((1.0, 1.07), (3.0, 1.09), (6.0, 1.22))
    assert bands_label(text) == "≤1,07 до 1 ГГц; ≤1,09 до 3 ГГц; ≤1,22 до 6 ГГц"
    # the one shared parser (the norm's `coax_vswr.vswr_bands`) skips a bad step; the editor's warning names it
    for unreadable in ("≤1,3", "[{\"to_ghz\": 1}]", "[{\"to_ghz\": 1, \"vswr\": 0.9}]", "{}"):
        assert parse_vswr_bands(unreadable) == () and bands_label(unreadable) == ""
        assert bands_problem(unreadable)
    twice = '[{"to_ghz": 1, "vswr": 1.1}, {"to_ghz": 1, "vswr": 1.2}, {"to_ghz": 3}]'
    assert parse_vswr_bands(twice) == ((1.0, 1.2),) and "повторяется" in bands_problem(twice)
    assert bands_problem(text) == "" and bands_problem("") == ""


def test_the_seed_fills_only_empty_cells_of_its_article_and_cable():
    entries = seed_entries({"connectors": [
        {"article": "SMA-C174P", "cables": ["RG-316"], "bands": [{"to_ghz": 12, "vswr": 1.15}], "source": "аналог АМЭЛ"}]})
    empty = {"Артикул": "SMA-C174P", "Провод": "RG-316"}
    cell = '[{"to_ghz": 12, "vswr": 1.15}]'
    assert seed_changes(empty, entries) == ({VSWR_BANDS_COLUMN: cell, VSWR_BANDS_SOURCE_COLUMN: "аналог АМЭЛ"}, "")
    assert seed_changes({**empty, "Провод": "RG-174"}, entries) == ({}, "")  # another cable: no analog
    assert seed_changes({**empty, VSWR_BANDS_COLUMN: cell, VSWR_BANDS_SOURCE_COLUMN: "x"}, entries) == ({}, "")
    changes, problem = seed_changes({**empty, VSWR_BANDS_COLUMN: '[{"to_ghz": 6, "vswr": 1.1}]'}, entries)
    assert changes == {} and "оставлено" in problem
    with pytest.raises(ValueError, match="нет источника"):
        seed_entries({"connectors": [{"article": "X", "bands": [{"to_ghz": 1, "vswr": 1.1}]}]})
    with pytest.raises(ValueError, match="не читаются"):
        seed_entries({"connectors": [{"article": "X", "source": "s", "bands": [{"to_ghz": 1, "vswr": 0.9}]}]})


def test_the_committed_bands_file_is_valid_and_gives_sma_c58p_its_analog():
    entries = {entry["article"]: entry for entry in seed_entries(json.loads(BANDS_FILE.read_text(encoding="utf-8")))}
    assert bands_label(entries["SMA-C58P"]["text"]) == "≤1,2 до 12 ГГц" and "аналог АМЭЛ" in entries["SMA-C58P"]["source"]
    assert bands_label(entries["59K13O-1M4A4"]["text"]) == "≤1,07 до 1 ГГц; ≤1,09 до 3 ГГц; ≤1,22 до 6 ГГц"


# --- 0225: the columns and their constraints ---

def test_migration_adds_maker_columns_and_refuses_half_a_maker(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    database = tmp_path / "erp.db"
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database.as_posix()}")
    command.upgrade(config, "0224_production_qc_reviews")
    insert = ("INSERT INTO coax_cables (id, name, name_key, family, span_note, fc_note, max_operating_note, notes,"
              " param_notes, sources, confidence, verified, changes, position, imported_at{extra})"
              " VALUES (?, ?, ?, '', '', '', '', '', '{{}}', '[]', '', 1, '[]', 0, '2026-12-01'{values})")
    with sqlite3.connect(database) as connection:
        connection.execute(insert.format(extra="", values=""), ("c1", "RG-58", "rg58"))
        before = connection.execute("SELECT * FROM coax_cables").fetchall()
    command.upgrade(config, "0225_coax_cable_makers")
    maker = insert.format(extra=", maker, article, base_type", values=", ?, ?, ?")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT maker, article, base_type, documents FROM coax_cables").fetchall() == [("", "", "", None)]
        connection.execute(maker, ("c2", BS1889, "rg58c/ubalticsignalbs1889", "Baltic Signal", "BS1889", "RG-58"))
        for bad in (("c3", "A", "a", "Baltic Signal", "", "RG-58"),            # maker without article
                    ("c4", "B", "b", "Baltic Signal", "BS1", ""),               # maker without its type
                    ("c5", "C", "c", "Baltic Signal", "BS1889", "RG-58")):      # the same article twice
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(maker, bad)
    command.downgrade(config, "0224_production_qc_reviews")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT * FROM coax_cables").fetchall() == before


def test_rg174_of_the_shop_has_a_norm_up_to_3_ghz():
    """ВАЦ 17.12.2026: «Своя сборка» на RG-174 длиной 10 м осталась без нормы — у карточки типа затухание до 1 ГГц, а полоса
    кабеля цеха 3 ГГц. Паспорт Baltic Signal BS5501 (ГСМ арт. 1640) даёт таблицу до 3000 МГц."""
    from app.modules.references.coax_vswr import vswr_norm

    cards = _committed()
    card = next(card for card in cards if card.article == "BS5501")
    assert type_card(card, cards).name == "RG-174" and card.max_operating_ghz == 3
    assert {"Кабель RG-174 50 Ом", "1640"} <= {alias.alias for alias in card.aliases}
    assert len(card.attenuation) == 14 and card.attenuation[-1].loss_db_m == Decimal("1.943")
    rows = [{"Артикул": "X", "КСВ": "1,15", "Частота до, ГГц": "18"}, {"Артикул": "Y", "КСВ": "1,27", "Частота до, ГГц": "6"}]
    norm = vswr_norm([("A", "X"), ("B", "Y")], rows, card, card.name, 10000)
    assert norm["status"] == "ok" and norm["bandMhz"] == [1.0, 3000.0] and norm["vswrMax"] == 1.4
    # a BOM that names only the type stays on the type card
    assert assembly_cable_card(cards, {"cableArt": "RG174"}).name == "RG-174"
