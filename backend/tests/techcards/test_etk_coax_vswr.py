"""Операция «Контроль КСВН» в ЭТК коаксиальной сборки (владелец 22.10.2026): норма — по комплектующим (КСВ разъёмов,
затухание кабеля), в шаге контроля и в документе `coaxVswrNorm`; нет КСВ — норма не определена, решает ОТК."""
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from app.modules.references.cable_structure import card_from_seed
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import parse_operation_library
from app.workflows.techcard_build import Refs, enrich_coax_vswr_norm, with_technology

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = [*json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))["templates"],
             *json.loads((ROOT / "data" / "techcard-library-erp.json").read_text(encoding="utf-8"))["templates"]]
CARDS = {card.code: card for card in parse_operation_library(TEMPLATES)}
ROWS = (
    {"coaxArticle": "SMA-C174P", "coaxWire": "RG-174", "КСВ": "≤1,43", "Частота до, ГГц": "6"},
    {"coaxArticle": "SMA-C316F", "coaxWire": "RG-316", "КСВ": "≤1,41", "Частота до, ГГц": "18"},
)
CABLE = card_from_seed({"name": "RG-316", "max_operating_ghz": 3, "attenuation": [
    {"freq_mhz": 100, "value": "0,2", "unit": "dB/m"}, {"freq_mhz": 1000, "value": "0,6325", "unit": "dB/m"},
    # to 3 GHz: the band may not run past 2 × the table (review #1124); 0,2·√30 — the √f the old test extrapolated
    {"freq_mhz": 3000, "value": "1,0954", "unit": "dB/m"}]}, 0)


def _config() -> dict:
    ops = [{"type": "coaxPin", "side": "A", "units": 1, "templateId": CARDS["SDR_COAX_pin"].source_id},
           {"type": "coaxVswr", "opKey": "coaxVswr", "units": 1, "templateId": CARDS["CTRL_VSWR_coax"].source_id}]
    return {"mode": "coax", "partQty": 10, "assemblyName": "SMA-Male — SMA-Female RG316 285 мм", "coax": {
        "cableLength": 285, "cableArt": "RG316", "cableName": "RG316",
        "sideA": {"article": "SMA-C174P", "type": "SMA-male", "pinType": "пайка"},
        "sideB": {"article": "SMA-C316F", "type": "SMA-female", "pinType": "пайка"},
    }, "ops": ops}


def _control(document: dict) -> dict:
    [operation] = [item for item in document["operations"] if item["type"] == "coaxVswr"]
    [step] = [step for step in operation["card"]["steps"] if step["kind"] == "Контроль"]
    return step


def test_the_control_step_gives_the_band_and_the_norm_by_components():
    config = enrich_coax_vswr_norm(_config(), ROWS, (CABLE,))
    document = build_etk(config, list(CARDS.values()))
    step = _control(document)
    assert step["text"] == ("Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б) в полосе 1…3000 МГц, метод — по СТО ФРАК-002-2026. "
                            "Норма ≤ 2,05 (по комплектующим: SMA-C174P ≤1,43; SMA-C316F ≤1,41). "
                            "Справочно: затухание S21 на 3000 МГц ≈ 0,31 дБ.")
    assert step["tolerance"] == "≤ 2,05"
    norm = document["coaxVswrNorm"]
    assert norm == config["coax"]["vswrNorm"] and norm["status"] == "ok" and norm["vswrMax"] == 2.05
    assert norm["cable"]["name"] == "RG-316" and norm["lengthM"] == 0.285 and norm["bandMhz"] == [1.0, 3000.0]
    operation = document["operations"][-1]
    assert operation["title"].startswith("CTRL_VSWR_coax") and operation["fields"]["coaxVswrNorm"] == norm


def test_without_vswr_of_a_connector_the_step_hands_the_decision_to_otk():
    rows = (ROWS[0] | {"КСВ": ""}, ROWS[1])
    document = build_etk(enrich_coax_vswr_norm(_config(), rows, ()), list(CARDS.values()))
    step = _control(document)
    assert step["text"] == ("Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б) в полосе 1…6000 МГц, метод — по СТО ФРАК-002-2026; "
                            "норма не определена — у SMA-C174P нет КСВ в БД.КОАКС, решение принимает ОТК.")
    assert step["tolerance"] == "решение ОТК"
    assert document["coaxVswrNorm"]["status"] == "undefined" and document["coaxVswrNorm"]["vswrMax"] is None


def test_without_references_the_norm_is_not_computed_and_not_made_up():
    document = build_etk(_config(), list(CARDS.values()))
    assert "coaxVswrNorm" not in document
    step = _control(document)
    assert "норма не рассчитана" in step["text"] and "≤" not in step["text"] and step["tolerance"] == "решение ОТК"
    assert step["text"].startswith("Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б), метод — по СТО ФРАК-002-2026; ")


def test_enrichment_twice_is_enrichment_once_and_a_stale_norm_goes():
    once = enrich_coax_vswr_norm(_config(), ROWS, (CABLE,))
    assert enrich_coax_vswr_norm(once, ROWS, (CABLE,)) == once
    one_end = deepcopy(once)
    del one_end["coax"]["sideB"]
    assert "vswrNorm" not in enrich_coax_vswr_norm(one_end, ROWS, (CABLE,))["coax"]
    assert enrich_coax_vswr_norm({"mode": "inter", "ops": []}, ROWS, ()) == {"mode": "inter", "ops": []}


def test_with_technology_adds_the_norm_and_the_stamp_follows_the_cable_loss():
    refs = Refs(MappingProxyType({"schema_version": 1}), coax_rows=tuple(MappingProxyType(row) for row in ROWS),
                coax_cards=(CABLE,))
    enriched, _source = with_technology(_config(), refs=refs)
    assert enriched["coax"]["vswrNorm"]["vswrMax"] == 2.05
    lossier = replace(CABLE, attenuation=tuple(replace(point, loss_db_m=point.loss_db_m * 2) for point in CABLE.attenuation))
    assert Refs(refs.snapshot, coax_rows=refs.coax_rows, coax_cards=(lossier,)).stamp != refs.stamp
    assert Refs(refs.snapshot, coax_rows=refs.coax_rows, coax_cards=(CABLE,)).stamp == refs.stamp
    assert Refs(refs.snapshot, coax_rows=refs.coax_rows, coax_cards=(replace(CABLE, max_operating_ghz=None),)).stamp != refs.stamp


# --- «Контроль КСВН» генератора (владелец 22.10: «1 из 50, всю партию или вообще не проверять») ------------------------


def _with_control(control: dict | None, t_op: str = "") -> dict:
    config = _config()
    if control is not None:
        config["coax"]["vswrControl"] = control
    if t_op:
        config["ops"][-1]["tOp"] = t_op
    return config


def _vswr_minutes(document: dict) -> str:
    [operation] = [item for item in document["operations"] if item["type"] == "coaxVswr"]
    [row] = operation["time"]
    return row["norm"]


def test_the_norm_contract_carries_the_control():
    sample = enrich_coax_vswr_norm(_with_control({"mode": "sample", "every": 50}), ROWS, (CABLE,))
    every = enrich_coax_vswr_norm(_with_control({"mode": "all", "every": 7}), ROWS, (CABLE,))
    broken = enrich_coax_vswr_norm(_with_control({"mode": "sample", "every": 1}), ROWS, (CABLE,))
    assert sample["coax"]["vswrNorm"]["control"] == {"mode": "sample", "every": 50}
    assert every["coax"]["vswrNorm"]["control"] == {"mode": "all", "every": None}
    assert broken["coax"]["vswrNorm"]["control"] == {"mode": "sample", "every": 50}  # N < 2 не бывает — 1 из 50
    document = build_etk(sample, list(CARDS.values()))
    assert document["coaxVswrNorm"]["control"] == {"mode": "sample", "every": 50}


def test_the_step_says_which_units_of_the_batch_are_measured():
    every = _control(build_etk(enrich_coax_vswr_norm(_with_control({"mode": "all"}), ROWS, (CABLE,)), list(CARDS.values())))
    sample = _control(build_etk(enrich_coax_vswr_norm(_with_control({"mode": "sample", "every": 50}), ROWS, (CABLE,)),
                                list(CARDS.values())))
    method = "метод — по СТО ФРАК-002-2026"
    assert every["text"].startswith(f"Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б) в полосе 1…3000 МГц, {method}; "
                                    "контроль сплошной — каждое изделие партии. Норма ≤ 2,05")
    assert sample["text"].startswith(f"Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б) в полосе 1…3000 МГц, {method}; контроль выборочный: "
                                     "первое изделие партии и далее каждое 50-е (1 из 50). Норма ≤ 2,05")
    assert every["tolerance"] == sample["tolerance"] == "≤ 2,05"
    # Без справочников норма не рассчитана, но выборка всё равно в шаге.
    bare = _control(build_etk(_with_control({"mode": "sample", "every": 20}), list(CARDS.values())))
    assert "каждое 20-е (1 из 20); норма не рассчитана" in bare["text"]


def test_mode_none_leaves_no_vswr_operation():
    document = build_etk(enrich_coax_vswr_norm(_with_control({"mode": "none"}), ROWS, (CABLE,)), list(CARDS.values()))
    assert [item["type"] for item in document["operations"]] == ["coaxPin"]
    assert all(item.get("type") != "coaxVswr" for item in document["build_config"]["ops"])
    assert document["coaxVswrNorm"]["control"] == {"mode": "none", "every": None}


def test_an_old_config_without_the_setting_reads_as_before():
    config = enrich_coax_vswr_norm(_with_control(None, t_op="60"), ROWS, (CABLE,))
    document = build_etk(config, list(CARDS.values()))
    assert "control" not in config["coax"]["vswrNorm"]
    step = _control(document)
    assert step["text"].startswith("Измерить КСВН с двух концов (S11 — сторона А, S22 — сторона Б) в полосе 1…3000 МГц, метод — по СТО ФРАК-002-2026. "
                                   "Норма ≤ 2,05") and "контроль" not in step["text"]
    assert _vswr_minutes(document) == "10"  # 1 мин × партия 10


def test_sample_time_counts_only_the_sampled_units():
    sample = build_etk(_with_control({"mode": "sample", "every": 4}, t_op="60"), list(CARDS.values()))
    every = build_etk(_with_control({"mode": "all"}, t_op="60"), list(CARDS.values()))
    assert _vswr_minutes(sample) == "3"  # ceil(10 / 4) изделия по 1 мин
    assert _vswr_minutes(every) == "10"
    # Контроль не последним (свой порядок технолога) — результат говорит, что КСВН проверен выборочно.
    moved = _with_control({"mode": "sample", "every": 4})
    moved["ops"].append({"type": "coaxPin", "side": "B", "units": 1, "templateId": CARDS["SDR_COAX_pin"].source_id})
    [operation] = [item for item in build_etk(moved, list(CARDS.values()))["operations"] if item["type"] == "coaxVswr"]
    assert "КСВН проверен выборочно (1 из 4)" in operation["result"][0]["name"]


# --- Полоса нормы не выше рабочей полосы кабеля (владелец 01.12.2026, 831К. КБ1/КБ2) ---------------------------------

SEED = json.loads((ROOT / "data" / "cables" / "coax-cables.json").read_text(encoding="utf-8"))["cables"]
RG58 = card_from_seed(next(item for item in SEED if item["name"] == "RG-58"), 0)
C58P = ({"coaxArticle": "SMA-C58P", "coaxWire": "RG58", "Частота до, ГГц": "12,4",
         "КСВ": "≤1,398 до 12,4 ГГц (1,15 + 0,02·f; ориентир — Радиолаб, серия SMA)"},)


def _config_831(length_mm: int) -> dict:
    config = _config()
    config["coax"].update(cableLength=length_mm, cableArt="RG58C/U", cableName="RG58C/U",
                          sideA={"article": "SMA-C58P", "type": "SMA-male", "pinType": "пайка"},
                          sideB={"article": "SMA-C58P", "type": "SMA-male", "pinType": "пайка"})
    return config


def test_a_cable_without_its_own_card_is_bounded_by_its_family_card_range():
    """A cable with no card of its own gets the band of its family card (RG-58: datasheet loss to 1 GHz, «Диапазон
    частот» 10 МГц – 1 ГГц, no published rating), not the SMA-C58P 12,4 ГГц. The norm stays the connectors' Γ1 + Γ2
    (СТО ФРАК-002 13.2), without the family card's loss."""
    assert RG58.max_operating_ghz is None and float(RG58.span_to_ghz) == 1.0
    for length, in ((510,), (1010,)):
        config = enrich_coax_vswr_norm(_config_831(length), C58P, (RG58,))
        norm = config["coax"]["vswrNorm"]
        assert norm["status"] == "ok" and norm["vswrMax"] == 2.0 and norm["bandMhz"] == [1.0, 1000.0]
        assert norm["cable"] == {"name": "RG58C/U", "lossDbM": None} and norm["s21Db"] is None
        step = _control(build_etk(config, list(CARDS.values())))
        assert "в полосе 1…1000 МГц" in step["text"] and step["tolerance"] == "≤ 2,00"


def test_831k_rg58cu_is_the_shops_baltic_signal_bs1889_rated_to_6_ghz():
    """Owner 01.12.2026: the shop's RG58C/U is Балтик Сигнал BS1889 — its own card «RG-58 C/U», found by the mark and
    by the article; rated 0–6000 МГц by the maker's passport, which beats the web page («до 3 ГГц»): КБ1 0,51 м and
    КБ2 1,01 м get 1…6000 МГц, not the SMA-C58P 12,4 ГГц and not the generic RG-58's 1 ГГц. The loss at 6 ГГц is
    extrapolated from the passport table (to 3000 МГц) as a·√f + b·f through its two highest points (2,7 and 3 ГГц)."""
    cards = tuple(card_from_seed(item, index) for index, item in enumerate(SEED))
    # variant (б), owner 02.12.2026 — BS1889 has a return loss (RL ≥ 20 дБ, Γкаб = 0,1): with the single КСВ ≤1,398 of
    # this fixture N(6 ГГц) gives 2,30 / 2,20; the cable reflection is named in the step
    expected = {510: (2.3, 1.0), 1010: (2.2, 1.99)}
    for length, (vswr, s21) in expected.items():
        config = enrich_coax_vswr_norm(_config_831(length), C58P, cards)
        norm = config["coax"]["vswrNorm"]
        assert norm["bandMhz"] == [1.0, 6000.0] and norm["cable"]["name"] == "RG-58 C/U"
        assert norm["vswrMax"] == vswr and norm["s21Db"] == s21 and norm["cable"]["lossDbM"] == 1.9672
        assert norm["cable"]["returnLossDb"] == 20.0 and norm["normAtMhz"] == 6000.0
        step = _control(build_etk(config, list(CARDS.values())))
        assert "(по комплектующим: SMA-C58P ≤1,4; SMA-C58P ≤1,4; кабель BS1889 RL ≥ 20 дБ)" in step["text"]


def test_the_new_band_is_its_own_row_in_the_revision_changes():
    from app.modules.techcards.etk_derive import document_diff
    old = build_etk(enrich_coax_vswr_norm(_config_831(510), C58P, ()), list(CARDS.values()))
    new = build_etk(enrich_coax_vswr_norm(_config_831(510), C58P, (RG58,)), list(CARDS.values()))
    rows = [item for item in document_diff(old, new) if item["field"] == "Норма КСВН"]
    assert [(item["old"], item["new"]) for item in rows] == [("≤ 2,00 в 1…12400 МГц", "≤ 2,00 в 1…1000 МГц")]
    assert [item for item in document_diff(new, deepcopy(new)) if item["field"] == "Норма КСВН"] == []


def test_the_bs1889_card_is_found_by_its_article_too():
    from dataclasses import replace as with_names
    from app.modules.references.cable_structure import names_from_articles
    from app.modules.references.coax_vswr import cable_card
    cards = [card_from_seed(item, index) for index, item in enumerate(SEED)]
    articles = json.loads((ROOT / "data" / "cables" / "coax-articles.json").read_text(encoding="utf-8"))
    plan = names_from_articles(articles, cards)
    named = [with_names(card, aliases=plan.names[card.name_key].aliases) for card in cards]
    shop = next(card for card in named if card.name == "RG-58 C/U")
    assert any(alias.alias == "BS1889" and alias.supplier == "Балтик Сигнал" for alias in shop.aliases)
    for name in ("BS1889", "RG58C/U", "RG-58 C/U"):
        assert cable_card(named, name) is shop
    assert "RG-58 C/U" not in plan.no_card and not [item for item in plan.refused if "BS1889" in item]


def test_831k_with_sma_c58p_steps_takes_the_connector_vswr_at_6_ghz():
    """Rule А (owner 01.12.2026) with a fake step list of SMA-C58P (≤1,2 до 3 ГГц, ≤1,3 до 6, ≤1,4 до 12,4): on the
    BS1889 card the band ends at 6 ГГц (passport); the ends show 1,3 at the band top. BS1889 has a return loss, so
    variant (б) (owner 02.12.2026): N(f) = КСВН(Γ_A(f) + 0,1 + Γ_B(f)·10^(−2·A(f)·L/20)) is smallest at 3 ГГц, the top
    of the 1,2 step: 1,74 → 1,75 (0,51 м), 1,71 → 1,70 (1,01 м)."""
    cards = tuple(card_from_seed(item, index) for index, item in enumerate(SEED))
    rows = (C58P[0] | {"КСВН по полосам": [{"to_ghz": 3, "vswr": 1.2}, {"to_ghz": 6, "vswr": 1.3},
                                           {"to_ghz": 12.4, "vswr": 1.4}]},)
    for length, vswr, shown in ((510, 1.75, "1,75"), (1010, 1.7, "1,70")):
        config = enrich_coax_vswr_norm(_config_831(length), rows, cards)
        norm = config["coax"]["vswrNorm"]
        assert norm["bandMhz"] == [1.0, 6000.0] and norm["vswrMax"] == vswr and norm["normAtMhz"] == 3000.0
        assert [end["vswrBand"] for end in norm["ends"]] == [{"toGhz": 6.0, "vswr": 1.3}] * 2
        step = _control(build_etk(config, list(CARDS.values())))
        assert (f"Норма ≤ {shown} (по комплектующим: SMA-C58P ≤1,3 до 6 ГГц; SMA-C58P ≤1,3 до 6 ГГц; "
                "кабель BS1889 RL ≥ 20 дБ)") in step["text"]


def test_a_rebuild_that_moves_only_the_norm_is_an_acceptance_only_change():
    """«Обновить норму ОТК» (владелец 02.12.2026): the real builder's output differs in the norm, its step wording and
    the generator config only — that qualifies; a different cable length (cutting) does not."""
    from app.modules.techcards.etk_read import acceptance_only_change

    cards = list(CARDS.values())
    pinned = build_etk(enrich_coax_vswr_norm(_config(), ROWS, (CABLE,)), cards)
    looser = build_etk(enrich_coax_vswr_norm(_config(), (ROWS[0] | {"КСВ": "≤1,60"}, ROWS[1]), (CABLE,)), cards)
    customer = _config()
    customer["coax"]["vswrCustomer"] = {"vswrMax": "1,5", "fromMhz": 1000, "toMhz": 3000, "basis": "КД"}
    by_customer = build_etk(enrich_coax_vswr_norm(customer, ROWS, (CABLE,)), cards)
    longer = _config()
    longer["coax"]["cableLength"] = 300
    cut_changed = build_etk(enrich_coax_vswr_norm(longer, (ROWS[0] | {"КСВ": "≤1,60"}, ROWS[1]), (CABLE,)), cards)

    assert looser["coaxVswrNorm"]["vswrMax"] != pinned["coaxVswrNorm"]["vswrMax"]
    assert acceptance_only_change(pinned, looser) and acceptance_only_change(pinned, by_customer)
    assert not acceptance_only_change(pinned, cut_changed)
    assert not acceptance_only_change(pinned, deepcopy(pinned))  # nothing changed — nothing to move
    assert not acceptance_only_change(pinned, {}) and not acceptance_only_change(None, looser)
    # Only the «Контроль» step wording of «Контроль КСВН» is acceptance data: another step of it is compared as is.
    reworded = deepcopy(looser)
    [operation] = [item for item in reworded["operations"] if item["type"] == "coaxVswr"]
    other = [step for step in operation["card"]["steps"] if step["kind"] != "Контроль"]
    assert other, operation["card"]["steps"]
    other[0]["text"] += " Перед замером протереть разъёмы."
    assert not acceptance_only_change(pinned, reworded)
