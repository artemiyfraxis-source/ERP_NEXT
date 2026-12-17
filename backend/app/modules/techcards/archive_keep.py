"""«В архив»: что ЭТК уже содержит из архивных операций.

Генератор выбирает операции для нового только из действующих (архивные скрыты), но карточка, в которой операция уже стоит,
сохраняет её шаблон и время при пересборке. Совпадение — по тем же признакам, что у чтения ЭТК (`operation_cards.takes_template`):
id шаблона (в том числе id бывшей стороны (A)/(B)) или код операции без учёта регистра, без «КОД | » и без пометки стороны.
Операция, у которой нет ни кода, ни id шаблона, собрана без карточки (`etk_live.template_for` ей шаблон не даёт): архивной она
не нужна, пометка `undecided` лишь даёт предупреждение; другие архивные операции ей не открываются. Зеркало на фронтенде — `frontend/src/archivedRefs.ts`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.modules.references.domain import archive_key as code_key  # one key for the archive and for the cards
from .operation_cards import FORMER_SIDE_ID


def template_keys(template_id: object) -> set[str]:
    own = str(template_id or "").strip()
    if not own:
        return set()
    former = FORMER_SIDE_ID.match(own)
    return {own, former.group(1)} if former else {own}


def kept_of_card(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """{codes, ids, undecided} of the operations a card holds: its document's operations and the operations of the generator
    form saved in the document (`build_config.ops` with templateId / opNum). The form reads the same document, so both
    sides decide from the same input."""
    codes: set[str] = set()
    ids: set[str] = set()
    undecided = False

    def take(code: object, template_id: object) -> None:
        nonlocal undecided
        key, keys = code_key(code), template_keys(template_id)
        if not key and not keys:
            undecided = True
            return
        if key:
            codes.add(key)
        ids.update(keys)

    document = document if isinstance(document, Mapping) else {}
    for op in document.get("operations") or []:
        if isinstance(op, Mapping):
            take(op.get("code"), op.get("template_id"))
    build_config = document.get("build_config")
    for source in (build_config,):
        for op in (source.get("ops") if isinstance(source, Mapping) else None) or []:
            if isinstance(op, Mapping) and (op.get("opNum") or op.get("templateId") or op.get("code")):
                take(op.get("opNum") or op.get("code"), op.get("templateId"))
    return {"codes": sorted(codes), "ids": sorted(ids), "undecided": undecided}
