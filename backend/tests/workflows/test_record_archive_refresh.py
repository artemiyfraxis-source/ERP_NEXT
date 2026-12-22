"""«В архив» записи «Базы данных» (L15b): выданная ЭТК, которая называет архивный разъём, после архивации собирается так же —
автоматическое обновление ЭТК не даёт ни ревизии, ни пометки «нужна проверка»; после «Вернуть из архива» — тоже."""

from __future__ import annotations

from datetime import datetime

from app.modules.references.application import RecordArchiveCommand, set_record_archived
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.workflows.etk_refresh import run_refresh
from app.workflows.techcard_build import load_refs
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import (  # noqa: F401  (fixture)
    ARTICLE, _depths, _derive, _revisions, _row, _settle, _store, base,
)

T2 = datetime(2026, 12, 22, 10, 0)


def _connector(sessions):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return next(record for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000)
                    if str(record.fields.get("coaxArticle") or "").casefold() == ARTICLE.casefold())


def _set(sessions, record_id, archive: bool) -> None:
    set_record_archived(RecordArchiveCommand(record_id=record_id, reason="проверка архива", actor=ACTOR, now=T2,
                                             archive=archive), SqlAlchemyReferencesUnitOfWork(sessions))


def test_an_issued_etk_naming_an_archived_connector_is_not_revised(base):
    _store(base, _derive(base))
    _settle(base)
    connector = _connector(base)

    _set(base, connector.id, True)
    report = run_refresh(base, now=T2, everything=True)

    assert report.count("revised", "refreshed", "conflict") == 0, report.text()
    assert [item.revision for item in _revisions(base)] == [1] and not _row(base).review_note
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(base))
    assert any(str(row.get("coaxArticle") or "").casefold() == ARTICLE.casefold() for row in refs.coax_rows)
    assert "0,5" in _depths(_derive(base))  # the build still reads the archived connector's depth

    _set(base, connector.id, False)
    assert run_refresh(base, now=T2, everything=True).count("revised", "refreshed", "conflict") == 0
