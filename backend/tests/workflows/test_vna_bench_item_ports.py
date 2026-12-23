"""Each side of a measured СИ fits what is on its port (owner's bench, 22.12.2026): ST-311 «SMA вилка – TNC вилка» stood with
its TNC plug on «Без перехода», against the 3,5 мм plug of the permanent adapter, and the window said «Готов к замеру». A side
that cannot be put together is refused by the plan and by the start, in words and with what closes the gap — the adapters, or
a pair with the one that has no file yet; a card that does not state its connector is only warned of. The files are on the
shop's own grid (1 МГц – 18 ГГц, 2001 points), which has no point at 11 or 4 ГГц."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.adapter_files import adapter_file_problem
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.instrument_characterization import STEP_TOLERANCE_GHZ
from app.modules.production.instrument_control import next_control_date
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_bench import adapter_profile, session_grid
from app.workflows import vna_bench_api as bench_api
from app.workflows.vna_stand import mating_key, series_text
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, calibrate, calibrate_from_waiting, env, gamma, port,  # noqa: F401
                                                post, state, straight, touchstone)
from tests.workflows.test_vna_bench_api_more import _port_adapters, _stand_card
from tests.workflows.test_vna_bench_chain_token import only_worn, press, shown, stored, worn_to
from tests.workflows.test_vna_bench_stand import declare
from tests.workflows.test_vna_fixture_chain import profile_points
from tests.workflows.test_vna_pair_bench import pair_bench

FF = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
NORMS = {"TNC": ("mil-55339-40b-43b",) * 2, "N": ("planar-c50smnm-2",) * 2, "BNC": ("mil-55339-45b", "mil-55339-46b")}
SIDE_2 = "Сторона 2 изделия ({} вилка) не стыкуется с портом 2 (СИ.007, 3,5 мм вилка) — "


def file_of(env, card_id, number, points=None, bad_from_hz=None):  # noqa: F811
    """The card's own «Замер ВАЦ» file, an ideal through, measured on the shop's grid as the bench does it."""
    points = points or profile_points(env)
    s11 = [gamma(1.6) if bad_from_hz and f > bad_from_hz else 0j for f in points]
    file_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(
            id=file_id, instrument_id=card_id, kind="Прочее", uploaded_at=env["clock"].now,
            file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p",
            content=touchstone(points, s11, [1 + 0j] * len(points)), uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return file_id


def adapter(env, number, ends, norm, measured=False):  # noqa: F811
    """A registry adapter by its two connectors; `measured` — with its own file."""
    card_id = _stand_card(env, number, f"Переход {number}", RfDetails(ends, "adapter", True, "Паспорт", norm_id=norm))
    if measured:
        file_of(env, card_id, number)
    return str(card_id)


def owners_bench(env, series="TNC", measured=(False, False)):  # noqa: F811
    """The permanent 3,5 мм adapters СИ.006/007 on both ports (a вилка outside), СИ.008 — 3,5 мм розетка – розетка, the item
    ВО.311 — SMA вилка – `series` вилка, and two adapters SMA розетка – `series` розетка, ВО.041 and ВО.042 (`measured`:
    which of them have a file)."""
    _port_adapters(env)
    calibrate(env)
    own, closing = NORMS[series]
    ff = _stand_card(env, "СИ.008", "Переход ADP1A-35F-35F", FF)
    file_of(env, ff, "СИ.008")
    item = adapter(env, "ВО.311", (port("SMA"), port(series)), own)
    pair = [adapter(env, number, (port("SMA", male=False), port(series, male=False)), closing, file)
            for number, file in zip(("ВО.041", "ВО.042"), measured)]
    return SimpleNamespace(ff=str(ff), item=item, closing=pair, target=dict(
        kind="instrument", instrument_id=item, left=[dict(instrument_id=str(ff))]))


def refusal(found):
    return found["refusal"] and (found["refusal"]["code"], found["refusal"]["message"])


def unused(env, *ids):  # noqa: F811
    with env["sessions"]() as session:
        for key in ids:
            session.get(ProductionInstrumentRow, UUID(key)).status = "Не используется"
        session.commit()


# ---- the owner's bench ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("series", ["TNC", "N", "BNC"])
def test_a_plug_on_the_plug_of_the_port_is_refused_with_what_closes_the_gap(env, series):  # noqa: F811
    """Exactly the owner's bench: port 1 is right, port 2 «Без перехода» — a `series` вилка against a 3,5 мм вилка."""
    stand = owners_bench(env, series)
    found = shown(env, stand.target)
    text = SIDE_2.format(series) + (f"подходит переход SMA розетка – {series} розетка (ВО.041, ВО.042), но файла замера у него "
                                    "нет: измерьте изделие в паре с ним")
    assert refusal(found) == ("no_adapter", text)
    assert [(p["port"], p["instrument_id"]) for p in found["refusal"]["problems"]] == [(2, None)]   # no adapter is to blame
    one, two = found["stand"]["ports"]
    assert (one["port"], one["on_port"], one["port_face"], one["item_face"], one["fits"], one["reason"], one["adapters"]) == (
        1, "СИ.008", "3,5 мм розетка", "SMA вилка", True, "", [])
    assert (two["port"], two["on_port"], two["port_face"], two["item_face"], two["fits"], two["reason"]) == (
        2, "СИ.007", "3,5 мм вилка", f"{series} вилка", False, text)
    assert [(a["number"], a["measured"], a["reversed"]) for a in two["adapters"]] == [
        ("ВО.041", False, True), ("ВО.042", False, True)]
    assert (found["stand"]["can_build"], found["stand"]["reason"]) == (False, text)
    # The window offers the pair beside this refusal (#1578).
    assert found["pair_series"] == series and [c["number"] for c in found["pair_choices"]] == ["ВО.041", "ВО.042"]
    before = stored(env)
    assert press(env, stand.target, expect=409)["detail"] == dict(code="no_adapter", message=text)   # not only the button
    assert only_worn(env, before) and env["stub"].poll() is None
    # What the refusal says to do can be done: the partner sits on port 2 by its own SMA розетка.
    paired = {**stand.target, "pair_with": stand.closing[0]}
    found = shown(env, paired)
    assert refusal(found) is None and found["stand"]["can_build"] is True
    assert [(p["on_port"], p["item_face"], p["fits"]) for p in found["stand"]["ports"]] == [
        ("СИ.008", "SMA вилка", True), ("СИ.007", "SMA розетка", True)]
    press(env, paired)


@pytest.mark.parametrize("series", ["TNC", "N", "BNC"])
def test_the_adapter_that_closes_the_gap_is_proposed_and_measured_through(env, series):  # noqa: F811
    stand = owners_bench(env, series, measured=(False, True))
    found = shown(env, stand.target)
    assert refusal(found) == ("no_adapter", SIDE_2.format(series) + f"поставьте переход SMA розетка – {series} розетка (ВО.042)")
    assert [a["number"] for a in found["stand"]["ports"][1]["adapters"]] == ["ВО.042", "ВО.041"]   # the measured one first
    # The same search as the suggestion for an empty bench: it puts the right adapters on both ports by itself.
    suggested = shown(env, dict(kind="instrument", instrument_id=stand.item))["fixture_suggestion"]
    assert suggested["left"] == [dict(instrument_id=stand.ff, reversed=False)]
    assert suggested["right"] == [dict(instrument_id=stand.closing[1], reversed=True)]
    whole = {**stand.target, "right": suggested["right"]}
    found = shown(env, whole)
    assert refusal(found) is None and found["stand"]["can_build"] is True and found["stand"]["reason"] == ""
    assert [(p["on_port"], p["port_face"], p["fits"]) for p in found["stand"]["ports"]] == [
        ("СИ.008", "3,5 мм розетка", True), ("ВО.042", f"{series} розетка", True)]
    press(env, whole)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"] and "stand" not in item["plan"]   # the answer only: a stored plan is what it was


def test_the_owners_live_pair_of_22_12_a_plug_partner_on_a_plug_port(env):  # noqa: F811
    """Production planned it and the stand said «Готов к замеру»: ВО.311 «SMA вилка – TNC вилка» in a pair with ВО.055
    «SMA вилка – TNC розетка», a F–F on port 1, nothing on port 2 — the partner's вилка against the вилка of СИ.007."""
    stand = owners_bench(env)
    second = _stand_card(env, "СИ.010", "Переход ADP1A-35F-35F", FF)
    file_of(env, second, "СИ.010")
    plug = adapter(env, "ВО.055", (port("SMA"), port("TNC", male=False)), NORMS["TNC"][0])
    pair = {**stand.target, "pair_with": plug}
    found = shown(env, pair)
    text = ("ВО.055 (SMA вилка) не стыкуется с портом 2 (СИ.007, 3,5 мм вилка) — поставьте переход 3,5 мм розетка – 3,5 мм "
            "розетка (СИ.010) или возьмите в пару переход SMA розетка – TNC розетка (ВО.041, ВО.042)")
    assert refusal(found) == ("no_adapter", text) and found["stand"]["can_build"] is False
    one, two = found["stand"]["ports"]
    assert (one["fits"], two["fits"], two["item_face"], two["port_face"]) == (True, False, "SMA вилка", "3,5 мм вилка")
    # On the port only what reaches it: the F–F that is still free, never a partner of the pair.
    assert [a["number"] for a in two["adapters"]] == ["СИ.010"] and "fixture_suggestion" not in found
    before = stored(env)
    assert press(env, pair, expect=409)["detail"] == dict(code="no_adapter", message=text) and only_worn(env, before)
    # The item's own side: another partner would not help it, only an adapter on port 1.
    bare = shown(env, {**pair, "left": None})["stand"]["ports"][0]
    assert bare["reason"] == ("ВО.311 (SMA вилка) не стыкуется с портом 1 (СИ.006, 3,5 мм вилка) — поставьте переход 3,5 мм "
                              "розетка – 3,5 мм розетка (СИ.008, СИ.010)")
    # Way out 1: the F–F on port 2.
    assert refusal(shown(env, {**pair, "right": [dict(instrument_id=str(second))]})) is None
    # Way out 2: the partner whose SMA is a розетка, on the very same stand.
    clean = shown(env, {**stand.target, "pair_with": stand.closing[0]})
    assert refusal(clean) is None and clean["stand"]["can_build"] is True and "fixture_suggestion" not in clean
    assert clean["connection_hint"] == (
        "Пара ВО.311 (SMA→TNC) + ВО.041 (TNC→SMA), свинчена по TNC; SMA ВО.311 — к порту 1 через СИ.008 → СИ.006, SMA ВО.041 "
        "— к порту 2 через СИ.007")


def test_both_sides_are_named_when_nothing_is_on_the_ports_yet(env):  # noqa: F811
    stand = owners_bench(env, measured=(True, False))
    found = shown(env, dict(kind="instrument", instrument_id=stand.item))
    assert found["refusal"]["code"] == "no_adapter" and [(p["port"], p["text"]) for p in found["refusal"]["problems"]] == [
        (1, "Сторона 1 изделия (SMA вилка) не стыкуется с портом 1 (СИ.006, 3,5 мм вилка) — поставьте переход 3,5 мм розетка – "
            "3,5 мм розетка (СИ.008)"),
        (2, SIDE_2.format("TNC") + "поставьте переход SMA розетка – TNC розетка (ВО.041)")]
    assert found["fixture_suggestion"]["left"] and found["fixture_suggestion"]["right"]   # the window fills both from here


# ---- what the refusal advises -----------------------------------------------------------------------------------------

def test_nothing_in_the_registry_is_said_by_the_connectors_and_a_pair_partner_is_named(env):  # noqa: F811
    _port_adapters(env)
    calibrate(env)
    ff = _stand_card(env, "СИ.008", "Переход ADP1A-35F-35F", FF)
    file_of(env, ff, "СИ.008")
    item = adapter(env, "ВО.311", (port("SMA"), port("TNC")), NORMS["TNC"][0])
    target = dict(kind="instrument", instrument_id=item, left=[dict(instrument_id=str(ff))])
    none = SIDE_2.format("TNC") + "в реестре нет перехода 3,5 мм розетка – TNC розетка"
    found = shown(env, target)
    assert refusal(found) == ("no_adapter", none)
    assert found["stand"]["ports"][1]["adapters"] == [] == found["pair_choices"] and found["pair_series"] == "TNC"
    # Its SMA is a вилка: it does not close the gap by itself, yet the item is measured in a pair with it.
    partner = adapter(env, "ВО.055", (port("SMA"), port("TNC", male=False)), NORMS["TNC"][0])
    found = shown(env, target)
    assert refusal(found) == ("no_adapter", none + "; изделие можно измерить в паре с переходом SMA вилка – TNC розетка (ВО.055)")
    assert len(found["refusal"]["problems"]) == 1
    unused(env, partner)
    assert refusal(shown(env, target)) == ("no_adapter", none)   # no card out of use is advised


def test_a_card_out_of_use_is_neither_offered_nor_taken_for_a_pair(env):  # noqa: F811
    """Production, 22.12.2026: two of the six partners offered for «SMA вилка – TNC вилка» were «Не используется»."""
    stand = owners_bench(env)
    unused(env, stand.closing[0])
    found = shown(env, stand.target)
    assert [c["number"] for c in found["pair_choices"]] == ["ВО.042"] and found["pair_series"] == "TNC"
    assert "(ВО.042)" in found["refusal"]["message"] and "ВО.041" not in found["refusal"]["message"]
    paired, before = {**stand.target, "pair_with": stand.closing[0]}, stored(env)
    text = "ВО.041 — отмечен «Не используется»: в пару его не ставят, выберите другой переход"
    assert refusal(shown(env, paired)) == ("pair_invalid", text)
    assert press(env, paired, expect=409)["detail"] == dict(code="pair_invalid", message=text) and only_worn(env, before)
    unused(env, stand.closing[1])
    found = shown(env, stand.target)
    assert found["pair_choices"] == [] and refusal(found) == ("no_adapter", SIDE_2.format("TNC") + (
        "годного перехода нет: ВО.041 — отмечен «Не используется», ВО.042 — отмечен «Не используется»"))


def test_fitting_adapters_that_may_not_stand_there_are_named_with_the_reason(env):  # noqa: F811
    stand = owners_bench(env, measured=(True, True))
    unused(env, stand.closing[0])
    worn_to(env, stand.closing[1], 500, resource=500)
    found = shown(env, stand.target)
    assert refusal(found) == ("no_adapter", SIDE_2.format("TNC") + (
        "годного перехода нет: ВО.041 — отмечен «Не используется», ВО.042 — ресурс исчерпан: 500 из 500; изделие можно "
        "измерить в паре с переходом SMA розетка – TNC розетка (ВО.042)"))   # a partner is not asked for its resource
    assert found["stand"]["ports"][1]["adapters"] == []


def test_the_sma_side_is_never_sent_to_a_pair(env):  # noqa: F811
    """A pair is split at its joint of the other series; the SMA side needs an adapter that has been measured itself."""
    _port_adapters(env)
    calibrate(env)
    ff = _stand_card(env, "СИ.008", "Переход ADP1A-35F-35F", FF)   # no file
    item = adapter(env, "ВО.311", (port("SMA"), port("TNC")), NORMS["TNC"][0])
    tnc = adapter(env, "ВО.041", (port("SMA", male=False), port("TNC", male=False)), NORMS["TNC"][0], measured=True)
    target = dict(kind="instrument", instrument_id=item, right=[dict(instrument_id=tnc, reversed=True)])
    side_1 = "Сторона 1 изделия (SMA вилка) не стыкуется с портом 1 (СИ.006, 3,5 мм вилка) — "
    assert refusal(shown(env, target)) == ("no_adapter", side_1 + (
        "подходит переход 3,5 мм розетка – 3,5 мм розетка (СИ.008), но файла замера у него нет: сначала померьте его"))
    unused(env, str(ff))   # nothing closes it — and still no pair, though ВО.041 is a partner of the other side
    assert refusal(shown(env, target)) == ("no_adapter", side_1 + "годного перехода нет: СИ.008 — отмечен «Не используется»")


def test_a_wrong_adapter_on_the_side_keeps_its_own_refusal_and_the_stand_says_what_fits(env):  # noqa: F811
    stand = owners_bench(env, measured=(True, False))
    straight_ = adapter(env, "ВО.048", (port("SMA"), port("SMA", male=False)), "mil-55339-55", measured=True)
    found = shown(env, {**stand.target, "right": [dict(instrument_id=straight_)]})
    assert refusal(found) == ("not_mating", "ВО.048 не стыкуется с ВО.311 — проверьте порядок или «сторона 1 к ВАЦ»")
    assert found["stand"]["can_build"] is False and found["stand"]["reason"] == (
        "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.048, SMA вилка) — поставьте переход SMA розетка – TNC "
        "розетка (ВО.041)")


def test_the_side_meets_the_last_adapter_of_a_longer_chain(env):  # noqa: F811
    """Two in a row on port 2: СИ.010 (3,5 мм розетка – розетка) on the port, then a SMA вилка – вилка that the TNC of the
    item cannot reach; what is missing is looked for after the last one."""
    stand = owners_bench(env, measured=(True, False))
    second = _stand_card(env, "СИ.010", "Переход ADP1A-35F-35F", FF)
    file_of(env, second, "СИ.010")
    plugs = adapter(env, "ВО.047", (port("SMA"), port("SMA")), "mil-55339-55", measured=True)
    chain = [dict(instrument_id=str(second)), dict(instrument_id=plugs)]
    found = shown(env, {**stand.target, "right": chain})
    two = found["stand"]["ports"][1]
    assert (two["on_port"], two["port_face"], two["fits"]) == ("ВО.047", "SMA вилка", False)
    assert [a["number"] for a in two["adapters"]] == ["ВО.041", "ВО.042"]
    whole = shown(env, {**stand.target, "right": [*chain, dict(instrument_id=stand.closing[0], reversed=True)]})
    assert refusal(whole) is None and whole["stand"]["ports"][1]["on_port"] == "ВО.041"


def test_a_pair_that_does_not_reach_its_port_is_refused_too(env):  # noqa: F811
    pair = pair_bench(env)
    with env["sessions"]() as session:
        registry = RfRepository(session)
        partner = registry.get(UUID(str(pair.b)))
        registry.save(UUID(str(pair.b)), replace(partner, norm_id="", interfaces=tuple(
            replace(p, body="вилка", center="штырь") if p.series == "SMA" else p for p in partner.interfaces)))
        session.commit()
    found = shown(env, pair.target)
    assert refusal(found) == ("no_adapter", "СИ.051 (SMA вилка) не стыкуется с портом 2 (СИ.101, 3,5 мм вилка) — в реестре нет "
                                            "перехода 3,5 мм розетка – SMA розетка")
    before = stored(env)
    assert press(env, pair.target, expect=409)["detail"]["code"] == "no_adapter" and only_worn(env, before)


@pytest.mark.parametrize("missing", ["item", "cable"])
def test_a_connector_nobody_stated_is_warned_of_and_never_refused(env, missing):  # noqa: F811
    """Owner: warn while the shop tests. An item without its connectors, or a port part without them, is measured."""
    straight(env)
    with env["sessions"]() as session:
        registry = RfRepository(session)
        key = env["ids"]["dut" if missing == "item" else "cable2"]
        registry.save(key, replace(registry.get(key), interfaces=(), confirmed=False, norm_id=""))
        session.commit()
    calibrate(env)
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    found = shown(env, target)
    assert refusal(found) is None and found["stand"]["can_build"] is None and found["stand"]["reason"] == ""
    said = (["Сторона 1 изделия: тип разъёма не указан — проверьте сами, что он стыкуется",
             "Сторона 2 изделия: тип разъёма не указан — проверьте сами, что он стыкуется"] if missing == "item" else
            ["На порту 2 (СИ.101): тип разъёма не указан — проверьте сами, что он стыкуется"])
    assert [p["reason"] for p in found["stand"]["ports"] if p["fits"] is None] == said
    assert found["adapter_note"] == "; ".join(said)   # the window of today prints this field
    press(env, target)
    env["stub"].drive()
    assert "adapter_note" not in state(env)["session"]["items"][-1]["plan"]


@pytest.mark.parametrize("role", ["adapter", "unknown", "load"])
def test_a_card_with_one_connector_is_warned_of_once_and_a_load_never(env, role):  # noqa: F811
    """Review of #1598: one connector of two was neither checked nor said. A load has one by nature."""
    item = _stand_card(env, "ВО.090", "Изделие", RfDetails((port(),), role, False, ""))
    calibrate(env)
    found = shown(env, dict(kind="instrument", instrument_id=str(item)))
    text = "" if role == "load" else "У карточки ВО.090 указан один разъём из двух — проверьте сами, что изделие стыкуется"
    assert found["refusal"] is None and found["stand"]["can_build"] is None
    assert [p["reason"] for p in found["stand"]["ports"]] == [text, text]
    assert (found.get("adapter_note") or "") == text


def test_sma_35_and_292_are_one_mating_family_and_no_other_series_is():
    assert {mating_key(s) for s in ("SMA", "3.5mm", "3,5 мм", "2.92mm", "2,92 мм")} == {"SMA"}
    others = ("N", "TNC", "BNC", "RP-SMA", "F", "тип III")
    assert len({mating_key(s) for s in others}) == len(others) and "SMA" not in {mating_key(s) for s in others}
    assert [series_text(s) for s in ("SMA", "3.5mm", "3,5 мм", "2.92mm", "TNC")] == ["SMA", "3,5 мм", "3,5 мм", "2,92 мм", "TNC"]


# ---- an adapter measured on the shop's grid reaches the band of its series ---------------------------------------------

@pytest.mark.parametrize("series, top, last", [("TNC", 11.0, 10.9984), ("BNC", 4.0, 3.9968)])
def test_the_file_of_the_shop_grid_serves_an_item_up_to_the_limit_of_the_series(env, series, top, last):  # noqa: F811
    """The grid has no point at `top`: the file ends at `last`, the item goes to `top`. The label and the passport call that
    adapter «до `top` ГГц» by STEP_TOLERANCE_GHZ, and the bench by the same number; past it the refusal stays."""
    stand = owners_bench(env, series, measured=(True, False))
    points = [f for f in profile_points(env) if f <= top * 1e9]
    assert round(points[-1] / 1e9, 4) == last < top
    through = {**stand.target, "right": [dict(instrument_id=stand.closing[0], reversed=True)]}
    found = shown(env, through)
    assert refusal(found) is None and found["band_mhz"][1] == top * 1000

    def problem(top_ghz):
        with app.state.production_uow_factory() as uow:
            card = uow.instruments.get(UUID(stand.closing[0]))
            (_, file_id), = RfRepository(uow.session).latest_characterization_file_ids([card.id])
            return adapter_file_problem(uow, card, RfRepository(uow.session).get(card.id), file_id, env["clock"].now.date(),
                                        top_ghz * 1e9, "S50180", profile_points(env))
    assert problem(points[-1] / 1e9 + STEP_TOLERANCE_GHZ - 1e-6) == ""
    beyond = points[-1] / 1e9 + STEP_TOLERANCE_GHZ + 1e-6
    said = lambda ghz: f"{ghz:.2f}".rstrip("0").rstrip(".").replace(".", ",")  # noqa: E731
    assert problem(beyond) == (f"переход ВО.041 пригоден до {said(last)} ГГц, а полоса изделия — до {said(beyond)} ГГц "
                               "(СТО 12.5.3)")


FINER = 8.964   # МГц: 2009 points, with one at 3,9988 and at 10,9994 ГГц — above the last point of a file of the shop's grid


@pytest.mark.parametrize("step, last", [(None, 3.9968), (FINER, 3.9988)])
def test_a_finer_session_keeps_the_old_answer_for_a_file_that_ends_short_of_it(env, monkeypatch, step, last):  # noqa: F811
    """Review of #1598. An own assembly with BNC on both ends goes to 4 ГГц, the files of its adapters end at 3,9968. On the
    shop's grid every point has its data: corrected. A finer grid asks for a point the file lacks: the program's own chain is
    refused, one set by hand is measured without the correction after a confirmation — as before the tolerance."""
    rows = tuple({**one, "Тип/Серия": "BNC-female", "Частота до, ГГц": "4"} for one in ADHOC_ROWS)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    post(env, "/sessions", {"step_mhz": step} if step else {})
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    assert round([f for f in profile_points(env) if f <= 4e9][-1] / 1e9, 4) == last
    shop = [f for f in session_grid(adapter_profile()) if f <= 4e9]
    ids = [adapter(env, number, (port("SMA"), port("BNC")), NORMS["BNC"][0]) for number in ("ВО.071", "ВО.072")]
    for key, number in zip(ids, ("ВО.071", "ВО.072")):
        file_of(env, UUID(key), number, points=shop)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    own, by_hand = shown(env, target), shown(env, {**target, "chain1": [ids[0]], "chain2": [ids[1]]})
    assert by_hand["refusal"] is None and by_hand["band_mhz"][1] == 4000
    short = ("переход {} пригоден до 3,9968 ГГц, а полоса изделия — до 4 ГГц (СТО 12.5.3)").format
    if step is None:
        assert own["refusal"] is None and by_hand["chain"]["warnings"] == []
        assert [a["characterized"] for a in by_hand["adapters"]] == [True, True]
    else:
        assert own["refusal"]["code"] == "adapter_uncharacterized" and short("ВО.071") in own["refusal"]["message"]
        assert by_hand["chain"]["warnings"] == [f"Поправка на {number} не учтена: {short(number)}; его отражение войдёт в "
                                                "результат" for number in ("ВО.071", "ВО.072")]
        assert press(env, {**target, "chain1": [ids[0]], "chain2": [ids[1]]}, expect=409)["detail"]["code"] == "chain_confirm"
        press(env, {**target, "chain1": [ids[0]], "chain2": [ids[1]], "chain_confirmed": True})
        env["stub"].drive()
        assert state(env)["session"]["items"][-1]["verdict"]


def test_a_real_shortfall_is_refused_as_before(env):  # noqa: F811
    """The adapter is over its norm from 6,5 ГГц: fit to 6. The operator may lower the item's band to it, not past it."""
    stand = owners_bench(env)
    file_of(env, UUID(stand.closing[0]), "ВО.041", bad_from_hz=6.5e9)
    through = {**stand.target, "right": [dict(instrument_id=stand.closing[0], reversed=True)]}
    said = "Сначала померьте переход ВО.041 заново: переход ВО.041 пригоден до 6 ГГц, а полоса изделия — до {} ГГц (СТО 12.5.3)"
    assert refusal(shown(env, through)) == ("adapter_uncharacterized", said.format("11"))
    assert refusal(shown(env, {**through, "fmax_ghz": 6.06})) == ("adapter_uncharacterized", said.format("6,06"))
    assert refusal(shown(env, {**through, "fmax_ghz": 6.0})) is None


@pytest.mark.parametrize("ends_at", [10.96e9, 10.99e9])
def test_every_session_point_still_needs_a_point_of_the_file(env, ends_at):  # noqa: F811
    """The tolerance is about the limit of the band, never about data: a file that ends short of a session point corrects
    nothing there, so the chain is refused — though its end is within the tolerance of 11 ГГц."""
    stand = owners_bench(env)
    file_of(env, UUID(stand.closing[0]), "ВО.041", points=[f for f in profile_points(env) if f <= ends_at])
    found = shown(env, {**stand.target, "right": [dict(instrument_id=stand.closing[0], reversed=True)]})
    assert found["refusal"]["code"] == "invalid" and "Оснастка ВО.041" in found["refusal"]["message"], found["refusal"]


# ---- the partner's card on the stand (#1578) ----------------------------------------------------------------------------

def test_a_pair_partner_carries_the_card_line_of_a_stand_link(env):  # noqa: F811
    """«до 11 ГГц · ресурс 88 из 500 · контроль до …» under the names of a stand link: the same card declared on the stand
    says the very same; no data is null. The control counts from the stored stamp of the measurement (0271), not from the
    day in the file name."""
    stand = owners_bench(env, measured=(True, False))
    measured = env["clock"].now.replace(tzinfo=None) - timedelta(days=40)
    with env["sessions"]() as session:
        session.scalar(select(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == UUID(stand.closing[0]))).measured_local = measured
        session.commit()
    worn_to(env, stand.closing[0], 88, resource=500)
    one, two = shown(env, stand.target)["pair_choices"]
    line = ("f_max_ghz", "resource_used", "resource_limit", "control_due")
    assert {key: one[key] for key in line} == dict(f_max_ghz=11.0, resource_used=88, resource_limit=500,
                                                   control_due=next_control_date(measured.date()).isoformat())
    assert (two["number"], two["control_due"], two["resource_used"]) == ("ВО.042", None, 0)   # not measured, never mated
    declare(env, 2, [stand.closing[0]])
    link, = state(env)["stand"]["links"][1]["links"]
    assert {key: link[key] for key in line} == {key: one[key] for key in line}
    # A series with neither a resource nor a norm: null, never a zero.
    item = adapter(env, "ВО.312", (port("SMA"), port("тип III")), "")
    adapter(env, "ВО.043", (port("SMA", male=False), port("тип III", male=False)), "")
    bare, = shown(env, dict(kind="instrument", instrument_id=item))["pair_choices"]
    assert (bare["number"], bare["resource_used"], bare["resource_limit"], bare["control_due"]) == ("ВО.043", None, None, None)
