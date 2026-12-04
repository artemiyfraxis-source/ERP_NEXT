import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.modules.techcards.kitsets import (
    KitAssembly, KitComponent, KitLot, Kitset, SupplyRow, customer_is_placeholder, issue_tasks, project_number_valid,
    supply_lines,
)
from app.modules.techcards.kitset_infrastructure import _component, _component_json
from app.modules.techcards.partner_feed import (
    ADDED, ADOPTED, AMBIGUOUS, ASSEMBLY_ADDED, ASSEMBLY_DROPPED, ASSEMBLY_KEPT, COMPOSITION_CHANGES, DIVERGED, DROPPED,
    KEPT, LINKED, REPLACED, ROW_KEPT, SPELLING, MATCHED, MATCHED_SHORT, OURS_ONLY,
    PARTNER_ONLY, PER_MISSING, RUN, RUN_KEPT, UNKNOWN_TYPE, UPDATED, PartnerFeedError, empty_articles,
    customer_key, is_test_counterparty, match_report, missing_per, missing_poll, parse_feed, unknown_types, write_from_partner,
)

NOW = datetime(2026, 12, 4, 12, 0)
EARLIER = datetime(2026, 11, 1, 9, 0)


def component(art, **extra):
    return {"type": "Соединитель", "name": f"Имя {art}", "drawing_name": "X1", "art": art, "per": 2,
            "linear": False, "scrap": 0, "link": "", "supplier": "Чип и Дип", "in_kp": "Да", "tolling": False,
            **extra}


def project(number="708К.1", *, assemblies=None, **extra):
    return {
        "project": number, "customer": "ООО «Ромашка»", "stage": "В работе", "invoiced_at": "2026-11-20",
        "paid_at": None, "version": "abc123", "future_field": {"ignored": True},
        "assemblies": assemblies if assemblies is not None else [
            {"index": "КБ1", "name": "Жгут", "run": 10, "components": [
                component("SMR-02V-B"), component("ПВАМ 0,35 красный", type="Провод", per="1,5", scrap=5),
            ]},
        ],
        **extra,
    }


def feed(*projects):
    return {"generated_at": "2026-12-04T10:00:00+03:00", "projects": list(projects)}


def kitset(number="708К.1", assemblies=(), customer="ООО «Ромашка»"):
    return Kitset(project=number, customer=customer, calc_source="https://docs.google.com/x", assemblies=tuple(assemblies),
                  updated_at=EARLIER, updated_by="Инженер", created_at=EARLIER, version=4, folder_url="https://drive/x")


# ── parse ────────────────────────────────────────────────────────────────


def test_parse_reads_the_feed_and_ignores_extra_fields():
    parsed = parse_feed(json.dumps(feed(project()), ensure_ascii=False))
    assert parsed.generated_at == datetime.fromisoformat("2026-12-04T10:00:00+03:00")
    assert parsed.rejected == ()
    (item,) = parsed.projects
    assert (item.number, item.key, item.version, item.invoiced_at, item.paid_at) == (
        "708К.1", "708К.1", "abc123", date(2026, 11, 20), None)
    (assembly,) = item.assemblies
    assert (assembly.index, assembly.run) == ("КБ1", Decimal("10"))
    wire = assembly.components[1]
    assert (wire.per, wire.scrap, wire.type, wire.tolling, wire.in_kp) == (
        Decimal("1.5"), Decimal("5"), "Провод", False, "Да")
    assert parsed.keys == frozenset({"708К.1"})
    assert item.deadline is None  # the optional field absent: as before


def test_a_malformed_project_is_rejected_alone_with_its_reason():
    bad_per = project("710К.1", assemblies=[{"index": "КБ1", "name": "", "run": 1, "components": [component("A", per="много")]}])
    no_version = project("712К.1", version=None)
    tolling_word = project("714К.1", assemblies=[{"index": "КБ1", "run": 1, "components": [component("A", tolling="Да")]}])
    parsed = parse_feed(feed(project(), bad_per, no_version, tolling_word, "строка", {"customer": "Без номера"}))
    assert [item.number for item in parsed.projects] == ["708К.1"]
    reasons = {item.number: item.reason for item in parsed.rejected}
    assert "per" in reasons["710К.1"] and "version" in reasons["712К.1"] and "tolling" in reasons["714К.1"]
    assert reasons[""]  # no number at all
    # A rejected project is still listed: it does not start counting as gone.
    assert {"710К.1", "712К.1", "714К.1"} <= parsed.keys


def test_live_feed_rows_read_duplicates_empty_article_missing_per_and_float_noise():
    rows = [component("A", drawing_name="X1"), component(" a ", drawing_name="X2"), component("", type=None, per=1),
            component("", type=None), component("M", per=None, type="Расходник"), component("W", per=0.20999999999999996),
            component("K", in_kp="-", linear=1)]
    parsed = parse_feed(feed(project("900К.3", assemblies=_one_kb(*rows, run=0))))
    (assembly,) = parsed.projects[0].assemblies
    assert [row.art for row in assembly.components] == ["A", "a", "M", "W", "K"]  # the same article twice is kept
    assert assembly.empty_articles == 2 and assembly.run == 0
    assert [row.per for row in assembly.components][2:4] == [None, Decimal("0.21")]
    assert assembly.components[4].in_kp == "-"
    assert missing_per(parsed.projects) == [("900К.3", "КБ1", "M")]
    assert empty_articles(parsed.projects) == [("900К.3", "КБ1", 2)]
    big = parse_feed(feed(project("900К.М.1", assemblies=_one_kb(component("A"), run=1000000))))
    assert big.projects[0].assemblies[0].run == 1000000


def _one_kb(*rows, run=1, **extra):
    return [{"index": "КБ1", "name": "", "run": run, "components": list(rows), **extra}]


@pytest.mark.parametrize("bad, reason", [
    ({"version": "v" * 256}, "«version» длиннее 255"),
    ({"stage": "с" * 256}, "«stage» длиннее 255"),
    ({"customer": "О" * 513}, "«customer» длиннее 512"),
    ({"assemblies": _one_kb(component("A", per="1e1000000"))}, "недопустимое число"),
    ({"assemblies": _one_kb(component("A", per="1e-1000000"))}, "недопустимое число"),
    ({"assemblies": _one_kb(component("A", per="1" * 33))}, "не число"),  # written longer than a quantity
    ({"assemblies": _one_kb(component("A", per="Infinity"))}, "недопустимое число"),
    ({"assemblies": _one_kb(component("A", per=100001))}, "недопустимое число"),
    ({"assemblies": _one_kb(component("A", per=-1))}, "недопустимое число"),
    ({"assemblies": _one_kb(component("A", scrap=101))}, "scrap"),
    ({"assemblies": _one_kb(component("A"), run="1.5")}, "не целое"),
    ({"assemblies": _one_kb(component("A"), run=10000001)}, "run"),
    ({"assemblies": _one_kb(component("A"), run=-1)}, "run"),
    ({"assemblies": _one_kb(component("A", name="я" * 1025))}, "name» длиннее 1024"),
    ({"assemblies": _one_kb(component("A" * 256))}, "art» длиннее 255"),
    ({"assemblies": [{"index": "К" * 65, "run": 1, "components": []}]}, "index» длиннее 64"),
])
def test_an_oversized_or_absurd_value_rejects_only_its_project(bad, reason):
    parsed = parse_feed(feed(project("709К.1"), project("710К.1", **bad)))
    assert [item.number for item in parsed.projects] == ["709К.1"]
    (rejected,) = parsed.rejected
    assert rejected.number == "710К.1" and reason in rejected.reason
    assert len(rejected.reason) < 200


def test_an_oversized_number_rejects_the_project_without_a_key():
    parsed = parse_feed(feed(project("709К.1"), project("7" * 256 + "К.1")))
    assert [item.number for item in parsed.projects] == ["709К.1"]
    assert [(item.key, "длиннее 255" in item.reason) for item in parsed.rejected] == [("", True)]


def test_bounded_quantities_still_read():
    parsed = parse_feed(feed(project(assemblies=_one_kb(component("A", per="1e2", scrap=100), run=100000))))
    (assembly,) = parsed.projects[0].assemblies
    assert (assembly.run, assembly.components[0].per, assembly.components[0].scrap) == (100000, 100, 100)


def test_the_same_project_twice_in_short_and_full_form_is_rejected_in_both():
    parsed = parse_feed(feed(project("708К."), project("708К.1"), project("709К.1")))
    assert [item.number for item in parsed.projects] == ["709К.1"]
    assert {item.number for item in parsed.rejected} == {"708К.", "708К.1"}


@pytest.mark.parametrize("payload", ["не json", [], {"projects": None}, {"generated_at": "вчера", "projects": []}])
def test_a_feed_without_a_project_list_is_refused_whole(payload):
    with pytest.raises(PartnerFeedError):
        parse_feed(payload)


def test_unknown_types_are_counted_for_the_report():
    rows = [component("A", type="Гофротруба"), component("B", type="Гофротруба"), component("C", type="")]
    parsed = parse_feed(feed(project(assemblies=[{"index": "КБ1", "run": 1, "components": rows}])))
    assert unknown_types(parsed.projects) == {"Гофротруба": 2, "": 1}


# ── match report ─────────────────────────────────────────────────────────


def test_match_report_sorts_projects_into_groups_and_flags():
    ours = [
        kitset("708К.1", [KitAssembly("КБ1", "Жгут", Decimal("10"))]),
        kitset("720К.", [KitAssembly("КБ1", "", Decimal("1"))]),
        kitset("730К.1", [KitAssembly("КБ1", "", Decimal("1"))], customer="АО «Другой»"),
        kitset("740К.2", [KitAssembly("КБ1", "", Decimal("1")), KitAssembly("КБ9", "", Decimal("1"))]),
        kitset("750К.1", [KitAssembly("КБ1", "", Decimal("1"))]),
    ]
    parsed = parse_feed(feed(
        project("708К.1"), project("720К.1"), project("730К.1"), project("740К.2"), project("000К.1"),
        project("760К.1"),
    ))
    report = match_report(parsed, ours)
    by_key = {entry.key: entry for entry in report.entries}
    assert by_key["708К.1"].status == MATCHED and by_key["708К.1"].flags == ()
    assert by_key["720К.1"].status == MATCHED_SHORT
    assert (by_key["720К.1"].partner, by_key["720К.1"].ours) == ("720К.1", "720К.")
    # Another customer and another КБ set are notes, never flags.
    assert by_key["730К.1"].flags == () and any("заказчик" in note for note in by_key["730К.1"].notes)
    assert by_key["740К.2"].flags == () and by_key["740К.2"].notes == ("КБ: только у нас КБ9",)
    assert by_key["000К.1"].status == PARTNER_ONLY and "не по правилам" in by_key["000К.1"].flags[0]
    assert by_key["760К.1"].status == PARTNER_ONLY and by_key["760К.1"].flags == ()
    assert by_key["750К.1"].status == OURS_ONLY
    assert {entry.key for entry in report.matched} == {"708К.1", "720К.1", "730К.1", "740К.2"}
    assert [entry.key for entry in report.matched_short] == ["720К.1"]
    assert {entry.key for entry in report.flagged} == {"000К.1"}
    assert {entry.key for entry in report.noted} == {"730К.1", "740К.2"}
    assert [entry.key for entry in report.ours_only] == ["750К.1"]


def test_short_form_from_the_partner_folds_onto_our_full_number_and_placeholders_do_not_flag():
    parsed = parse_feed(feed(project("708К.", customer="ООО")))
    (entry,) = match_report(parsed, [kitset("708К.1", [KitAssembly("КБ1", "", Decimal("1"))])]).entries
    assert (entry.status, entry.flags) == (MATCHED_SHORT, ())


def test_rejected_project_is_flagged_in_the_report():
    bad = project("708К.1", version="")
    (entry,) = match_report(parse_feed(feed(bad)), [kitset("708К.1")]).entries
    assert entry.status == MATCHED
    assert any(flag.startswith("не разобран") for flag in entry.flags)


# ── missing projects ─────────────────────────────────────────────────────


def test_three_polls_in_a_row_mark_a_project_missing_and_a_return_clears_it():
    counts = {"708К.1": 0, "709К.1": 0, "710К.1": 0, "711К.1": 0}
    seen = {"708К.1", "709К.1", "710К.1"}
    for poll in range(1, 4):
        result = missing_poll(counts, seen, previous_size=3)
        counts = dict(result.counts)
        assert counts["711К.1"] == poll and counts["708К.1"] == 0
        assert result.became_missing == (("711К.1",) if poll == 3 else ())
    assert missing_poll(counts, seen, previous_size=3).became_missing == ()  # marked once
    back = missing_poll(counts, seen | {"711К.1"}, previous_size=3)
    assert back.counts["711К.1"] == 0 and back.returned == ("711К.1",)


def test_an_empty_feed_marks_nothing():
    result = missing_poll({"708К.1": 2}, set(), previous_size=10)
    assert (result.guard, result.counts, result.became_missing) == ("empty", {"708К.1": 2}, ())


def test_a_drop_of_more_than_30_percent_marks_nothing_but_30_percent_counts():
    counts = {f"{n}К.1": 2 for n in range(701, 711)}
    seven = {f"{n}К.1" for n in range(701, 708)}
    six = {f"{n}К.1" for n in range(701, 707)}
    exactly = missing_poll(counts, seven, previous_size=10)
    assert exactly.guard == "" and exactly.became_missing == ("708К.1", "709К.1", "710К.1")
    guarded = missing_poll(counts, six, previous_size=10)
    assert guarded.guard == "drop" and guarded.became_missing == ()
    assert guarded.counts["710К.1"] == 2 and guarded.counts["701К.1"] == 0
    assert missing_poll(counts, six, previous_size=None).guard == ""  # first poll: nothing to compare with


# ── merge ────────────────────────────────────────────────────────────────


def partner(*assemblies, number="708К.1", customer="ООО «Ромашка»"):
    return parse_feed(feed(project(number, customer=customer, assemblies=list(assemblies)))).projects[0]


def kb(index="КБ1", run=10, *rows, name="Жгут"):
    return {"index": index, "name": name, "run": run, "components": list(rows)}


def row(article, per, *, src=None, scrap="0", src_scrap="0", **extra):
    return KitComponent(article=article, type="Соед", per_unit=Decimal(per), scrap_pct=Decimal(scrap),
                        src_per=None if src is None else Decimal(src),
                        src_scrap=None if src is None else Decimal(src_scrap), **extra)


def test_new_project_is_built_from_the_partner_with_partner_values_stored():
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per=2), component("W", type="Провод", per="1.5", scrap=None))),
                               None, who="Лента партнёра", now=NOW)
    built = merge.kitset
    assert (built.project, built.calc_source, built.version, built.created_at) == ("708К.1", "partner:708К.1", 1, NOW)
    (assembly,) = built.assemblies
    assert assembly.calc_ops == ()  # never reads a Google calc
    connector, wire = assembly.components
    assert (connector.type, connector.per_unit, connector.src_per, connector.supplier, connector.in_kp) == (
        "Соед", Decimal("2"), Decimal("2"), "Чип и Дип", "Да")
    assert (wire.type, wire.scrap_pct, wire.src_scrap) == ("Провод", Decimal("5"), Decimal("5"))  # metre default
    assert [change.kind for change in merge.changes] == [ASSEMBLY_ADDED]
    assert merge.changed


def test_partner_change_is_written_over_the_previous_partner_value():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (row("A", "2", src="2"),))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per=3, scrap=1))), current, who="Лента", now=NOW)
    (merged,) = merge.kitset.assemblies[0].components
    assert (merged.per_unit, merged.src_per, merged.scrap_pct, merged.src_scrap) == (
        Decimal("3"), Decimal("3"), Decimal("1"), Decimal("1"))
    assert {change.kind for change in merge.changes} == {UPDATED}
    assert merge.kitset.version == 5 and merge.kitset.folder_url == "https://drive/x"
    assert merge.changed


def test_a_value_a_person_changed_in_erp_is_kept_and_reported():
    edited = row("A", "4", src="2", scrap="3", src_scrap="0")  # a person typed 4 and 3 %
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (edited,))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per=5, scrap=0))), current, who="Лента", now=NOW)
    (merged,) = merge.kitset.assemblies[0].components
    assert (merged.per_unit, merged.scrap_pct) == (Decimal("4"), Decimal("3"))
    assert (merged.src_per, merged.src_scrap) == (Decimal("5"), Decimal("0"))  # the partner's latest is stored
    assert [(change.kind, change.detail.split(":")[0]) for change in merge.changes] == [
        (KEPT, "на 1 шт"), (KEPT, "% брака")]
    assert not merge.changed


def test_a_row_the_partner_drops_gets_zero_and_keeps_its_place():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("A", "2", src="2"), row("B", "4", src="1"), row("C", "1", src="1"),
    ))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A"), component("C", per=1), component("D", per=7))),
                               current, who="Лента", now=NOW)
    articles = [(item.article, item.per_unit) for item in merge.kitset.assemblies[0].components]
    assert articles == [("A", Decimal("2")), ("B", Decimal("0")), ("C", Decimal("1")), ("D", Decimal("7"))]
    assert [change.kind for change in merge.changes] == [DROPPED, ADDED]
    # The partner lists it again: the stored 0 is the partner's, so its new value is taken.
    again = write_from_partner(partner(kb("КБ1", 10, component("A"), component("B", per=6), component("C", per=1), component("D", per=7))),
                               merge.kitset, who="Лента", now=NOW)
    assert again.kitset.assemblies[0].components[1].per_unit == Decimal("6")


def test_manual_rows_and_a_run_typed_in_erp_stay():
    manual = KitComponent(article="M", type="Соед", per_unit=Decimal("1"), scrap_pct=Decimal("0"), manual=True)
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("90"), (row("A", "2", src="2"), manual), run_manual=True)])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A"))), current, who="Лента", now=NOW)
    (assembly,) = merge.kitset.assemblies
    assert [item.article for item in assembly.components] == ["A", "M"]
    assert assembly.components[1].manual and assembly.components[1].per_unit == Decimal("1")
    assert (assembly.run, assembly.run_manual) == (Decimal("90"), True)
    assert [change.kind for change in merge.changes] == [RUN_KEPT]


def test_partner_run_and_name_win_when_not_typed_in_erp():
    current = kitset(assemblies=[KitAssembly("КБ1", "Старое", Decimal("5"), (row("A", "2", src="2"),),
                                             calc_ops=({"op": "cut"},))])
    merge = write_from_partner(partner(kb("КБ1", 12, component("A"), name="Новое")), current, who="Лента", now=NOW)
    (assembly,) = merge.kitset.assemblies
    assert (assembly.run, assembly.name, assembly.calc_ops) == (Decimal("12"), "Новое", ({"op": "cut"},))
    assert [change.kind for change in merge.changes] == [RUN]


def test_partner_takes_over_a_manual_row_with_the_same_article_keeping_the_persons_numbers():
    manual = KitComponent(article="A", type="Соед", per_unit=Decimal("3"), scrap_pct=Decimal("0"), manual=True)
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (manual,))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per=2))), current, who="Лента", now=NOW)
    (merged,) = merge.kitset.assemblies[0].components
    assert (merged.manual, merged.per_unit, merged.src_per) == (False, Decimal("3"), Decimal("2"))
    assert [change.kind for change in merge.changes] == [KEPT]


def test_first_contact_keeps_a_set_value_of_ours_and_takes_the_partner_value_only_where_ours_is_unset():
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-1")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("A", "1", lot=lot, name="Куплено так", link="https://shop/a"), row("Z", "0"),
    ))])
    # A marker: the partner says 0,01 a piece, we have 1 — ours stays, the partner value is stored and reported.
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per="0.01"), component("Z", per=1))),
                               current, who="Лента", now=NOW, first_contact=True)
    first, unset = merge.kitset.assemblies[0].components
    assert (first.per_unit, first.src_per, first.lot, first.name, first.link) == (
        Decimal("1"), Decimal("0.01"), lot, "Куплено так", "https://shop/a")
    assert (unset.per_unit, unset.src_per) == (1, 1)
    assert [change.kind for change in merge.changes] == [DIVERGED, ADOPTED]
    assert "расхождение нормы" in merge.changes[0].detail and not any(
        change.kind == DIVERGED for change in merge.changes if change.kind in COMPOSITION_CHANGES)
    # From then on the partner applies only while ours equals the stored value: A stays 1, Z follows.
    again = write_from_partner(partner(kb("КБ1", 10, component("A", per="0.02"), component("Z", per=3))),
                               merge.kitset, who="Лента", now=NOW).kitset
    assert [row_.per_unit for row_ in again.assemblies[0].components] == [1, 3]


def test_a_missing_partner_value_never_overwrites_ours():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (row("M", "2", src="2"),))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("M", per=None))), current, who="Лента", now=NOW)
    (kept,) = merge.kitset.assemblies[0].components
    assert (kept.per_unit, kept.src_per) == (2, 2) and not merge.changed
    assert [change.kind for change in merge.changes] == [PER_MISSING]


def test_an_assembly_the_partner_drops_stays_with_rows_zeroed():
    current = kitset(assemblies=[
        KitAssembly("КБ1", "Жгут", Decimal("10"), (row("A", "2", src="2"),)),
        KitAssembly("КБ2", "Кабель", Decimal("3"), (row("B", "2", src="2"),)),
    ])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A"))), current, who="Лента", now=NOW)
    second = merge.kitset.assembly("КБ2")
    assert second is not None and second.components[0].per_unit == 0
    assert [change.kind for change in merge.changes] == [ASSEMBLY_DROPPED, DROPPED]


def test_a_dropped_assembly_of_a_partner_project_never_falls_back_to_the_google_calc():
    ops = ({"op": "резка"},)
    current = kitset(assemblies=[
        KitAssembly("КБ1", "Жгут", Decimal("10"), (row("A", "2", src="2"),)),
        KitAssembly("КБ2", "Кабель", Decimal("3"), (row("B", "2", src="2"),)),  # calc_ops None: not read yet
        KitAssembly("КБ3", "Кабель", Decimal("3"), (row("C", "2", src="2"),), calc_ops=ops),
    ])
    merged = write_from_partner(partner(kb("КБ1", 10, component("A"))), current, who="Лента", now=NOW).kitset
    assert [assembly.calc_ops for assembly in merged.assemblies] == [(), (), ops]


def test_unknown_type_is_kept_and_reported_not_turned_into_pieces():
    merge = write_from_partner(partner(kb("КБ1", 10, component("G", type="Гофротруба"))), None, who="Лента", now=NOW)
    (item,) = merge.kitset.assemblies[0].components
    assert item.type == "Гофротруба"
    assert merge.unknown_types == ("Гофротруба",)
    assert UNKNOWN_TYPE in {change.kind for change in merge.changes}


def test_tolling_rows_are_flagged_and_left_out_of_supply_and_issue():
    merge = write_from_partner(partner(kb("КБ1", 10, component("A"), component("T", tolling=True))), None, who="Лента", now=NOW)
    built = merge.kitset
    assert [item.tolling for item in built.assemblies[0].components] == [False, True]
    assert [line.article for line in supply_lines(built, [])] == ["A"]
    (task,) = issue_tasks(built, set())
    assert [item.article for item in task.items] == ["A"]
    # The flag turning on later is a reported change.
    current = replace(built, version=2)
    again = write_from_partner(partner(kb("КБ1", 10, component("A", tolling=True), component("T", tolling=True))),
                               current, who="Лента", now=NOW)
    assert any(change.kind == UPDATED and "давальческий" in change.detail for change in again.changes)


def test_kitset_json_keeps_partner_fields_and_old_rows_read_as_before():
    plain = KitComponent(article="A", type="Соед", per_unit=Decimal("2"), scrap_pct=Decimal("0"))
    assert set(_component_json(plain)) == {"art", "type", "name", "link", "per", "scrap", "lot"}
    assert _component(_component_json(plain)) == plain
    rich = replace(plain, tolling=True, supplier="Чип и Дип", in_kp="Да", src_per=Decimal("2"), src_scrap=Decimal("0"),
                   drawing_name="X1")
    data = _component_json(rich)
    assert (data["tolling"], data["supplier"], data["in_kp"], data["src_per"], data["src_scrap"], data["drawing_name"]) == (
        True, "Чип и Дип", "Да", "2", "0", "X1")
    assert _component(data) == rich


# ── live feed (04.12.2026): repeated articles, missing «на 1 шт», test customer ──


def _rows_of(kitset_, index="КБ1"):
    return [(row.article, row.drawing_name, row.per_unit) for row in kitset_.assembly(index).components]


def test_repeated_articles_with_different_drawing_names_never_collapse_and_match_by_name():
    first = write_from_partner(partner(kb("КБ1", 10, component("A", drawing_name="X1", per=1),
                                          component("A", drawing_name="X2", per=2))), None, who="Лента", now=NOW).kitset
    assert _rows_of(first) == [("A", "X1", 1), ("A", "X2", 2)]
    # The partner drops X1 and changes X2: X1 goes to 0, X2 follows — never the other way round.
    again = write_from_partner(partner(kb("КБ1", 10, component("A", drawing_name="X2", per=5))), first,
                               who="Лента", now=NOW).kitset
    assert _rows_of(again) == [("A", "X1", 0), ("A", "X2", 5)]


def test_identical_repeated_rows_match_in_order_and_a_dropped_copy_is_zeroed():
    rows = [component("A", drawing_name=None, per=p) for p in (1, 2, 3)]
    first = write_from_partner(partner(kb("КБ1", 10, *rows)), None, who="Лента", now=NOW).kitset
    assert [row[2] for row in _rows_of(first)] == [1, 2, 3]
    again = write_from_partner(partner(kb("КБ1", 10, *rows[:2])), first, who="Лента", now=NOW)
    assert [row[2] for row in _rows_of(again.kitset)] == [1, 2, 0]
    assert [(change.kind, change.article) for change in again.changes if change.kind == DROPPED] == [(DROPPED, "A")]
    same = write_from_partner(partner(kb("КБ1", 10, *rows[:2])), again.kitset, who="Лента", now=NOW)
    assert not same.changed


def test_a_calc_era_row_without_a_drawing_name_still_matches_on_the_article():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (row("A", "2"), row("A", "3")))])
    merged = write_from_partner(partner(kb("КБ1", 10, component("A", drawing_name="X1", per=2),
                                           component("A", drawing_name="X2", per=3))), current, who="Лента", now=NOW)
    assert _rows_of(merged.kitset) == [("A", "X1", 2), ("A", "X2", 3)] and not merged.changed


def test_a_row_without_per_is_kept_at_zero_and_reported_and_a_later_value_wins():
    first = write_from_partner(partner(kb("КБ1", 10, component("M", per=None))), None, who="Лента", now=NOW)
    (made,) = first.kitset.assembly("КБ1").components
    assert (made.per_unit, made.src_per) == (0, None)
    assert [(change.kind, change.article) for change in first.changes if change.kind == PER_MISSING] == [(PER_MISSING, "M")]
    later = write_from_partner(partner(kb("КБ1", 10, component("M", per=4))), first.kitset, who="Лента", now=NOW)
    assert later.kitset.assembly("КБ1").components[0].per_unit == 4 and later.changed


def test_the_partners_test_customer_is_flagged_but_a_real_test_named_company_is_not():
    assert is_test_counterparty("Тестовый контрагент") and is_test_counterparty("ООО Test")
    assert not is_test_counterparty('ООО "Тест-Прибор"') and not is_test_counterparty("ООО «Протестант»")
    report = match_report(parse_feed(feed(project("99999К.1", customer="Тестовый контрагент"))), [])
    assert report.entries[0].flags == ("тестовый заказчик «Тестовый контрагент»",)


def test_a_dash_customer_is_a_placeholder_flagged_on_a_new_project_and_never_written_over_ours():
    assert customer_is_placeholder("-")
    report = match_report(parse_feed(feed(project("901К.1", customer="-"))), [])
    assert report.entries[0].flags == ("заказчик не указан («-»)",)
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), ())])
    merged = write_from_partner(partner(kb("КБ1", 10), customer="-"), current, who="Лента", now=NOW).kitset
    assert merged.customer == "ООО «Ромашка»"



# ── round 4: link first, П-numbers, customer spelling, article spelling, first contact ──


def test_a_p_number_passes_the_erp_check_but_is_flagged_as_not_a_project_number():
    assert project_number_valid("П2599-1.1")
    report = match_report(parse_feed(feed(project("П2599-1.1"), project("57МФ.4"))), [])
    flags = {entry.partner: entry.flags for entry in report.entries}
    assert flags == {"П2599-1.1": ("номер «П2599-1.1» не формата проекта ERP",), "57МФ.4": ()}


def test_a_link_wins_over_the_number_and_a_linked_kitset_is_never_matched_by_number_again():
    ours = [kitset("950К.1", [KitAssembly("КБ1", "Жгут", Decimal("10"))]),
            kitset("708К.1", [KitAssembly("КБ1", "Жгут", Decimal("10"))])]
    parsed = parse_feed(feed(project("708К.1"), project("709К.1")))
    # 708К.1 of the partner is linked to our 950К.1 (renamed); our 708К.1 is linked to the partner's 709К.1.
    report = match_report(parsed, ours, links={"708К.1": "950К.1", "709К.1": "708К.1"})
    by_key = {entry.key: entry for entry in report.entries}
    assert (by_key["708К.1"].status, by_key["708К.1"].ours, by_key["708К.1"].flags) == (LINKED, "950К.1", ())
    assert (by_key["709К.1"].status, by_key["709К.1"].ours) == (LINKED, "708К.1")
    assert report.ours_only == () and len(report.matched) == 2
    # Unlinked 708К.1 of the partner would match our 708К.1 by number — but that kitset is someone else's link.
    taken = match_report(parse_feed(feed(project("708К.1"))), ours, links={"709К.1": "708К.1"})
    (entry,) = [item for item in taken.entries if item.key == "708К.1"]
    assert entry.flags == ("наш проект 708К.1 связан с другим проектом партнёра",)
    gone = match_report(parse_feed(feed(project("708К.1"))), [], links={"708К.1": "950К.1"})
    assert gone.entries[0].status == PARTNER_ONLY and gone.entries[0].flags == ("наш проект по связи (950К.1) не найден",)


@pytest.mark.parametrize("theirs, ours_", [
    ('ООО "Ромашка"', "Ромашка ООО"),
    ("ИП Иванов А.А.", "Иванов А. А."),
    ("АО «Завод „Пример“»", 'АО "Завод "Пример""'),
    ("Петров Сергей ИП", "ИП Сергей Петров"),
])
def test_a_customer_written_otherwise_is_the_same_customer(theirs, ours_):
    assert customer_key(theirs) == customer_key(ours_)
    report = match_report(parse_feed(feed(project("708К.1", customer=theirs))), [kitset(customer=ours_, assemblies=[
        KitAssembly("КБ1", "Жгут", Decimal("10"))])])
    assert report.entries[0].flags == () and report.entries[0].notes == ()


def test_another_customer_is_a_note_never_a_flag():
    report = match_report(parse_feed(feed(project("708К.1", customer="ООО «Другая»"))), [kitset(assemblies=[
        KitAssembly("КБ1", "Жгут", Decimal("10"))])])
    assert report.entries[0].flags == () and "заказчик" in report.entries[0].notes[0]


@pytest.mark.parametrize("ours_art, theirs_art", [
    ("ТРУБКА ТВ-50 17ММ СИНЯЯ", "ТВ-50 17ММ СИНЯЯ"),
    ("ЛАК УР-999", "УР-999"),
    ("ТРУБКА РАДИАНТ ТСП-300 11ММ", "ТСП-300 11ММ"),
    ("ТУТ 7/3,5ММ, СИНЯЯ", "ТУТ 7/3,5ММ СИНЯЯ"),
    ("МАРКЕР СИРЕНЕВЫЙ ТОНКИЙ", "Маркер сиреневый"),
])
def test_an_article_written_otherwise_keeps_our_article_lot_and_place(ours_art, theirs_art):
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-7")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("FIRST", "1", src="1"), row(ours_art, "2", src="2", lot=lot)))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("FIRST", per=1), component(theirs_art, per=3))),
                               current, who="Лента", now=NOW)
    first, same = merge.kitset.assemblies[0].components
    assert (same.article, same.lot, same.per_unit) == (ours_art, lot, 3)
    spelling = [change for change in merge.changes if change.kind == SPELLING]
    assert spelling and f"партнёр «{theirs_art}», у нас «{ours_art}»" in spelling[0].detail
    assert not any(change.kind in (ADDED, DROPPED, REPLACED) for change in merge.changes)


def test_an_ambiguous_spelling_matches_nothing_and_is_reported():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("ТУТ 7/3,5ММ СИНЯЯ ДЛИННАЯ", "1", src="1"), row("ТУТ 7/3,5ММ СИНЯЯ КОРОТКАЯ", "1", src="1")))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("ТУТ 7/3,5ММ, СИНЯЯ", per=1))), current, who="Лента", now=NOW)
    assert [change.kind for change in merge.changes if change.kind == AMBIGUOUS] == [AMBIGUOUS, AMBIGUOUS]
    assert [row_.article for row_ in merge.kitset.assemblies[0].components][-1] == "ТУТ 7/3,5ММ, СИНЯЯ"  # a new row


def test_a_dropped_row_with_a_bound_grn_is_a_replacement_listed_on_its_own():
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-9")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("A", "2", src="2", lot=lot), row("B", "1", src="1")))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("C", per=1))), current, who="Лента", now=NOW)
    kinds = {change.article: change.kind for change in merge.changes if change.kind in (REPLACED, DROPPED)}
    assert kinds == {"A": REPLACED, "B": DROPPED} and merge.changed
    assert "замена" in next(change.detail for change in merge.changes if change.kind == REPLACED)
    assert merge.kitset.assemblies[0].components[0].per_unit == 0


def test_first_contact_leaves_a_kb_only_ours_as_it_is():
    current = kitset(assemblies=[
        KitAssembly("КБ1", "Жгут", Decimal("10"), (row("A", "2", src="2"),)),
        KitAssembly("КБ2", "Кабель", Decimal("3"), (row("B", "2"),)),
    ])
    first = write_from_partner(partner(kb("КБ1", 10, component("A"))), current, who="Лента", now=NOW, first_contact=True)
    assert first.kitset.assembly("КБ2").components[0].per_unit == 2
    assert [change.kind for change in first.changes] == [ASSEMBLY_KEPT] and not first.changed
    later = write_from_partner(partner(kb("КБ1", 10, component("A"))), current, who="Лента", now=NOW)
    assert later.kitset.assembly("КБ2").components[0].per_unit == 0


def test_an_unknown_partner_word_never_replaces_a_kind_of_ours():
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        KitComponent("ТУТ 6/3", "ТУТ", per_unit=Decimal("1"), src_per=Decimal("1")),))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("ТУТ 6/3", type="Оболочка", per=1))), current,
                               who="Лента", now=NOW)
    assert merge.kitset.assemblies[0].components[0].type == "ТУТ" and not merge.changed



# ── round 4 additions: in_kp «-» / «—» is tolling, the optional deadline ──


@pytest.mark.parametrize("in_kp", ["-", "—", " — "])
def test_in_kp_dash_is_customer_material_left_out_of_supply_and_issue(in_kp):
    merge = write_from_partner(partner(kb("КБ1", 10, component("A"), component("T", in_kp=in_kp))), None,
                               who="Лента", now=NOW)
    built = merge.kitset
    assert [item.tolling for item in built.assemblies[0].components] == [False, True]
    assert [line.article for line in supply_lines(built, [])] == ["A"]
    (task,) = issue_tasks(built, set())
    assert [item.article for item in task.items] == ["A"]


@pytest.mark.parametrize("in_kp", ["Да", "да", "", "Нет"])
def test_other_in_kp_words_leave_the_row_ours_to_buy(in_kp):
    assert partner(kb("КБ1", 10, component("A", in_kp=in_kp))).assemblies[0].components[0].tolling is False


@pytest.mark.parametrize("value, expected", [
    ("2026-12-20", date(2026, 12, 20)), ("2026-12-20T00:00:00+03:00", date(2026, 12, 20)), (None, None), ("", None),
])
def test_the_optional_deadline_is_read_as_a_day(value, expected):
    assert parse_feed(feed(project(deadline=value))).projects[0].deadline == expected


@pytest.mark.parametrize("value", ["20.12.2026", 20261220, ["2026-12-20"]])
def test_a_malformed_deadline_rejects_only_its_project(value):
    parsed = parse_feed(feed(project("708К.1", deadline=value), project("709К.1")))
    assert [item.number for item in parsed.projects] == ["709К.1"]
    assert "deadline" in parsed.rejected[0].reason


# ── round 5: dashes, first contact never zeroes a row of ours ──


@pytest.mark.parametrize("dash", ["-", "‐", "‑", "‒", "–", "—", "―", "−", "－"])
def test_any_dash_is_the_same_article(dash):
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (row("QX7-2S", "2", src="2"),))])
    merge = write_from_partner(partner(kb("КБ1", 10, component(f"QX7{dash}2S", per=2))), current, who="Лента", now=NOW)
    (kept,) = merge.kitset.assemblies[0].components
    assert kept.article == "QX7-2S" and kept.per_unit == 2 and merge.changes == ()


@pytest.mark.parametrize("ours_art, theirs_art", [
    ("KLM-4321", "KLM4321"), ("KLM4321", "KLM–4321"), ("KLM-43-21", "KLM4321"), ("KLM—4321", "klm4321"),
])
def test_a_dash_dropped_or_added_is_a_loose_spelling_of_the_same_row(ours_art, theirs_art):
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (row(ours_art, "5", src="5"),))])
    merge = write_from_partner(partner(kb("КБ1", 10, component(theirs_art, per=5))), current, who="Лента", now=NOW)
    (kept,) = merge.kitset.assemblies[0].components
    assert (kept.article, kept.per_unit) == (ours_art, 5)
    assert [change.kind for change in merge.changes] == [SPELLING]


def test_first_contact_keeps_rows_spelled_with_other_dashes_and_their_grn():
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-5")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (
        row("QX7-2S", "2", lot=lot), row("KLM-4321", "5")))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("QX7–2S", per=1), component("KLM4321", per=1))),
                               current, who="Лента", now=NOW, first_contact=True)
    first, second = merge.kitset.assemblies[0].components
    assert (first.article, first.per_unit, first.lot) == ("QX7-2S", 2, lot)
    assert (second.article, second.per_unit) == ("KLM-4321", 5)
    assert not any(change.kind in (ADDED, DROPPED, REPLACED) for change in merge.changes)


def test_first_contact_zeroes_an_unmatched_row_of_ours_without_grn_or_reserve_in_its_place_and_adds_the_partner_row():
    """Owner rule (coordinator, 04.12): keeping both would buy the old part and the partner's new one."""
    old, kept = row("RST-9001", "3"), row("A", "2", src="2")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (old, kept))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("A", per=2), component("UVW-8002", per=4))), current,
                               who="Лента", now=NOW, first_contact=True)
    components = merge.kitset.assemblies[0].components
    assert [(item.article, item.per_unit) for item in components] == [("RST-9001", 0), ("A", 2), ("UVW-8002", 4)]
    assert [(change.kind, change.article) for change in merge.changes] == [(DROPPED, "RST-9001"), (ADDED, "UVW-8002")]
    need = {line.article: line.need for line in supply_lines(merge.kitset, [])}
    assert need["RST-9001"] == 0 and need["UVW-8002"] == 40  # the old part is not bought, the partner's new one is


def test_first_contact_keeps_an_unmatched_row_of_ours_with_a_grn_and_reports_the_replacement():
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-6")
    old = row("RST-9001", "3", lot=lot)
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (old,))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("UVW-8002", per=4))), current, who="Лента", now=NOW,
                               first_contact=True)
    first, added = merge.kitset.assemblies[0].components
    assert first == old and added.article == "UVW-8002"
    (kept,) = [change for change in merge.changes if change.kind == ROW_KEPT]
    assert kept.article == "RST-9001" and "замена: наша строка с ГРН ГРН-6 оставлена" in kept.detail
    assert REPLACED not in {change.kind for change in merge.changes} and DROPPED not in {
        change.kind for change in merge.changes}


def test_first_contact_keeps_an_unmatched_row_of_ours_holding_a_reserve_without_a_grn():
    old = row("RST-9001", "3")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (old,))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("UVW-8002", per=4))), current, who="Лента", now=NOW,
                               first_contact=True, reserved=lambda index, article: (index, article) == ("КБ1", "RST-9001"))
    assert merge.kitset.assemblies[0].components[0] == old
    (kept,) = [change for change in merge.changes if change.kind == ROW_KEPT]
    assert "замена: наша строка с резервом оставлена" in kept.detail


def test_first_contact_splits_ambiguous_rows_of_ours_by_grn_too():
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-7")
    long_, short_ = row("ТУТ 7/3,5ММ СИНЯЯ ДЛИННАЯ", "1", lot=lot), row("ТУТ 7/3,5ММ СИНЯЯ КОРОТКАЯ", "2")
    current = kitset(assemblies=[KitAssembly("КБ1", "Жгут", Decimal("10"), (long_, short_))])
    merge = write_from_partner(partner(kb("КБ1", 10, component("ТУТ 7/3,5ММ, СИНЯЯ", per=1))), current, who="Лента",
                               now=NOW, first_contact=True)
    first, second, added = merge.kitset.assemblies[0].components
    assert first == long_  # bound to a ГРН: kept as it is
    assert (second.article, second.per_unit) == ("ТУТ 7/3,5ММ СИНЯЯ КОРОТКАЯ", 0)  # no ГРН, no reserve: zeroed
    assert added.article == "ТУТ 7/3,5ММ, СИНЯЯ"
    kinds = [change.kind for change in merge.changes]
    assert kinds.count(AMBIGUOUS) == 2 and kinds.count(ROW_KEPT) == 1 and kinds.count(DROPPED) == 1
    # Not the first contact: both are zeroed, the bound one a reported «замена».
    later = write_from_partner(partner(kb("КБ1", 10, component("ТУТ 7/3,5ММ, СИНЯЯ", per=1))), current, who="Лента",
                               now=NOW)
    assert [item.per_unit for item in later.kitset.assemblies[0].components[:2]] == [0, 0]
    assert [change.kind for change in later.changes].count(REPLACED) == 1
