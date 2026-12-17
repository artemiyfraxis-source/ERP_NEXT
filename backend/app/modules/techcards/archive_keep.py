"""«В архив»: что ЭТК уже содержит из архивных операций.

Генератор выбирает операции для нового только из действующих (архивные скрыты), но карточка, в которой операция уже стоит,
сохраняет её шаблон и время при пересборке. Совпадение — по тем же признакам, что у чтения ЭТК (`operation_cards.takes_template`):
id шаблона (в том числе id бывшей стороны (A)/(B)) или код операции без учёта регистра, без «КОД | » и без пометки стороны.
Операция, у которой нет ни кода, ни id шаблона, не сопоставляется вовсе: тогда карточке оставляют все архивные операции
(`undecided`) и предупреждают, а не теряют операцию молча. Зеркало на фронтенде — `frontend/src/archivedRefs.ts`."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .operation_cards import FORMER_SIDE_ID

_SIDE_MARK = re.compile(r"\s*\((?:[AaBbАаВв])\)\s*$")


def code_key(code: object) -> str:
    """Code as the library and the ETK write it, compared without case, a «КОД | название» tail or a side mark."""
    text = str(code or "").split("|")[0].strip()
    return _SIDE_MARK.sub("", text).strip().casefold()


def template_keys(template_id: object) -> set[str]:
    own = str(template_id or "").strip()
    if not own:
        return set()
    former = FORMER_SIDE_ID.match(own)
    return {own, former.group(1)} if former else {own}


def kept_of_card(document: Mapping[str, Any] | None, inputs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """{codes, ids, undecided} of the operations a card holds: its document's operations and the operations of the saved
    generator form (`inputs` / `build_config`: «ops» with templateId / opNum)."""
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
    for source in (document.get("build_config"), inputs):
        for op in (source.get("ops") if isinstance(source, Mapping) else None) or []:
            if isinstance(op, Mapping) and (op.get("opNum") or op.get("templateId") or op.get("code")):
                take(op.get("opNum") or op.get("code"), op.get("templateId"))
    return {"codes": sorted(codes), "ids": sorted(ids), "undecided": undecided}
