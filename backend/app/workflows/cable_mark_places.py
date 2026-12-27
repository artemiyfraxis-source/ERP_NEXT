"""Where the cards name a coax cable by its mark — asked before the mark is changed (port `CableMarkPlaces` of
`references.application._check_mark_kept`).

An ETK finds D1–D3 by the text of its cable (`coax.cableArt`, else `cableName` — `techcard_build.enrich_coax_diameters`):
the D row renamed along with the cable would leave every card with the old text without them, «—» printed, nobody told.
Unlike «Где используется» (`reference_usage` — its readers of the cards are the ones read here) this IS a gate: it reads
every card to the end, without the time budget, and a failure is a failure, not «не найдено».

Read: ЭТК проектов, выданные и нет (документ, исходные данные, правки), наборы КБ, черновики генератора и сборки. A text
names the mark when it holds it as a whole word, whatever the spaces, the dashes and the case («Кабель RG 316, 2 м» —
«RG-316»; «RG-316D» does not)."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.etk_heat_shrink import material_key
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitset_infrastructure import KitsetRow
from app.workflows.reference_usage import READERS, _strings, canonical_key

CARDS = (ProjectTechcardRow, KitsetRow, GeneratorDraftRow, AssemblyDraftRow)


def mark_pattern(mark: str) -> re.Pattern[str]:
    signs = r"[\s\-\u2010-\u2015\u2212]*".join(re.escape(sign) for sign in canonical_key(mark))
    return re.compile(rf"(?<!\w){signs}(?!\w)")


class SqlAlchemyCableMarkPlaces:
    def __init__(self, session: Session) -> None:
        self.session = session

    def places(self, mark: str) -> list[str]:
        """The cards that name `mark`, as «Где используется» calls them: «ЭТК 713К.4 поз. КБ1, выдана»."""
        if not canonical_key(mark):
            return []
        named, found = mark_pattern(mark), []
        for noun, suffix, model, label, columns, extra in READERS:
            if model not in CARDS:
                continue
            statement = select(label, *(column for column, _kind in columns)).select_from(model)
            if extra is not None:
                statement = statement.where(extra)
            for row in self.session.execute(statement.execution_options(yield_per=200)):
                if any(named.search(material_key(text)) for value in row[1:] for text in _strings(value)):
                    found.append(f"{noun} {row[0]}{suffix}")
        return list(dict.fromkeys(found))
