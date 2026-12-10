"""«Проекты» таблицей (UX 09.12.2026): факты строки списка — срок, рабочие дни, изготовлено / отгружено, приход."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.modules.production.plan import SupplySummary
from app.workflows import project_now


def _kitset(project, *runs):
    return SimpleNamespace(project=project, assemblies=[SimpleNamespace(run=Decimal(run)) for run in runs])


def _good(project, accepted, sent):
    return SimpleNamespace(project=project, accepted=Decimal(accepted), sent=Decimal(sent))


def test_made_is_accepted_into_finished_goods_and_shipped_is_what_left_the_plant():
    facts = project_now.project_facts(
        [_kitset("614К.1", "100", "40")], events=(), snapshots=(), cards=(),
        goods=[_good("614К.1", "40", "20"), _good("708К.2", "5", "5")], today=date(2026, 12, 10),
    )["614К.1"]
    assert (facts.ordered, facts.made, facts.shipped) == (Decimal("140"), Decimal("40"), Decimal("20"))
    assert facts.payload()["ordered"] == "140" and facts.payload()["made"] == "40"


def test_deadline_from_the_registry_counts_shop_work_days_and_skips_holidays():
    snapshot = SimpleNamespace(project="713К.4", deadline=date(2026, 12, 25), terminal=False, status="")
    facts = project_now.project_facts(
        [_kitset("713К.4", "25")], events=(), snapshots=[snapshot], cards=(), goods=(), today=date(2026, 12, 10),
        holidays=frozenset({date(2026, 12, 24)}),
    )["713К.4"]
    # 11.12, 14–18.12, 21–23.12 и 25.12 — 10 рабочих дней (24.12 — праздник цеха).
    assert (facts.deadline, facts.work_days_left, facts.terminal) == (date(2026, 12, 25), 10, False)


def test_parts_arrival_shows_only_while_something_is_still_missing():
    waiting = SupplySummary(total=3, stock=1, eta="29.12.2026")
    done = SupplySummary(total=3, stock=3, eta="20.12.2026")
    facts = project_now.project_facts(
        [_kitset("614К.1", "1"), _kitset("708К.2", "1")], events=(), snapshots=(), cards=(), goods=(), today=date(2026, 12, 10),
        supply={"614К.1": waiting, "708К.2": done},
    )
    assert facts["614К.1"].kit_eta == date(2026, 12, 29)
    assert facts["708К.2"].kit_eta is None


def test_a_cancelled_registry_project_is_terminal():
    snapshot = SimpleNamespace(project="500К.1", deadline=None, terminal=True, status="Отменён")
    facts = project_now.project_facts(
        [_kitset("500К.1", "1")], events=(), snapshots=[snapshot], cards=(), goods=(), today=date(2026, 12, 10),
    )["500К.1"]
    assert facts.terminal is True and facts.work_days_left is None
