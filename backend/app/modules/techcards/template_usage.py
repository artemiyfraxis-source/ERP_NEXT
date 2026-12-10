"""«Где используется» карточки операции в «Шаблонах техкарт» (RD9, аудит 09.12 § 3.10): какие ЭТК берут операцию из этого
шаблона и что сделает сохранение шаблона — до сохранения, словами и числом.

Операция идёт за шаблоном по тому же правилу, по которому её карточку заполняет чтение ЭТК и автоматическая ревизия
(`etk_live.follows_template`): не правлена вручную в этой ЭТК и собрана из шаблона. Правка шаблона доходит до такой
операции: у выданной ЭТК — новой ревизией (автоматическое обновление ЭТК), у черновика — на месте. Операция, правленная
вручную, остаётся как есть (журнал ревизий пометит, что шаблон изменился после правки)."""

from __future__ import annotations

import os
from typing import Any

from .etk_live import follows_template
from .operation_cards import takes_template
from .project_cards import TechcardStatus
from .template_sheets import TemplateSheetNotFound

_CODE_PREFIX = " | "
# The flag of the automatic revisions (`app.workflows.etk_refresh.ENV_FLAG`; a module does not import a workflow): without
# it a template change reaches an issued ETK only when the ETK is rebuilt — the screen says so instead of «новой ревизией».
AUTO_REVISION_FLAG = "ETK_AUTO_REVISION"


def _label(op: dict[str, Any], position: int) -> str:
    """«Опрессовка терминалов — XHP-4»: название карточки без «КОД | », с разъёмом, если он есть."""
    card = op.get("card") if isinstance(op.get("card"), dict) else {}
    name = str(op.get("title") or card.get("name") or op.get("code") or f"Операция {position}").strip()
    if _CODE_PREFIX in name:
        name = name.split(_CODE_PREFIX, 1)[1].strip() or name
    connector = str(op.get("connector") or "").strip()
    return f"{name} — {connector}" if connector and connector not in name else name


def operation_usage(uow, source_id: str) -> dict[str, Any]:
    """Шаблон, ЭТК с его операциями (по каждой: номер, название, идёт ли за шаблоном) и итог: сколько выданных ЭТК получит
    новую ревизию, сколько останется как есть (правлены вручную), сколько черновиков обновится."""
    source_id = str(source_id or "").strip()
    with uow:
        row = uow.operation_cards.sheet(source_id)
        if row is None:
            raise TemplateSheetNotFound(f"Шаблон «{source_id}» не найден.")
        # Plain values, read inside the unit of work: the row is detached after it (DetachedInstanceError otherwise).
        template_id, code = str(row.id), str(row.code or "")
        template = {"id": template_id, "code": code, "title": row.title}
        found = uow.operation_cards.card_documents_using(template_id, code)
    cards: list[dict[str, Any]] = []
    for card_id, project, item, product, status, revision, manual, document in found:
        operations = [op for op in document.get("operations") or [] if isinstance(op, dict)]
        ops = [{
            "position": int(op.get("position") or index),
            "label": _label(op, index),
            "follows": follows_template(op, manual),
        } for index, op in enumerate(operations, start=1) if takes_template(op, template_id, code)]
        cards.append({
            "card_id": str(card_id), "project": project, "item_index": item, "product_name": product,
            "status": status, "revision": revision, "operations": ops,
            "follows": any(op["follows"] for op in ops),
        })
    issued = [card for card in cards if card["status"] == TechcardStatus.ISSUED.value]
    return {
        "template": template,
        "cards": cards,
        "issued_follow": sum(1 for card in issued if card["follows"]),
        "issued_edited": sum(1 for card in issued if not card["follows"]),
        "drafts_follow": sum(1 for card in cards if card["status"] != TechcardStatus.ISSUED.value and card["follows"]),
        "auto_revision": os.getenv(AUTO_REVISION_FLAG, "").strip() == "1",
    }
