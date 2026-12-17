"""«Пересчитать заявку» of the spec (the same run again, ревью #1463 BLOCKER): it writes nothing to the card — no
«вручную» mark — so a run the partner changes later is still taken over."""

from copy import deepcopy

from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.workflows import partner_projects as pp
from app.workflows import project_kitset as flow
from tests.factories import Actor
from tests.workflows.test_partner_projects import LATER, NOW, _feed, _reconcile, _seed, _state, sessions  # noqa: F401


def _with_run(feed, run):
    feed = deepcopy(feed)
    project = next(item for item in feed["projects"] if item["project"] == "591К.3")
    project["version"] = f"run{run}"
    next(kb for kb in project["assemblies"] if kb["index"] == "КБ1")["run"] = run
    return feed


def test_a_recount_with_the_same_run_keeps_the_partner_leading_the_run(sessions):
    _seed(sessions)
    _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, _links, _ = _state(sessions)
    before = kitsets["591К.3"]
    assert not before.assembly("КБ1").run_manual

    result = flow.change_kitset_run(flow.ChangeRunCommand(
        project="591К.3", index="КБ1", run=str(int(before.assembly("КБ1").run)), expected_version=before.version,
        actor=Actor(name="Технолог", department="Производство"), now=NOW,
    ), lambda: SqlAlchemyTechcardsUnitOfWork(sessions), None, None)

    assert result.kitset.version == before.version
    kitsets, _links, _ = _state(sessions)
    after = kitsets["591К.3"]
    assert (after.version, after.assembly("КБ1").run_manual) == (before.version, False)

    _reconcile(sessions, _with_run(_feed(), 12), pp.Mode.FULL, now=LATER)
    kitsets, _links, _ = _state(sessions)
    assert int(kitsets["591К.3"].assembly("КБ1").run) == 12  # taken over, not «тираж в ERP оставлен»
