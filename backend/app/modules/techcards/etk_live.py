"""Live operation cards of a stored ETK (owner, 17.10.2026: «если карта берётся без изменений — она должна идти из базы
данных, а не копией»).

The ETK document keeps a filled copy of every operation card (`etk_builder`). On read, an operation that nobody edited
by hand shows the card of its template as the template is now: when the template changed after the build, the card is
filled again by the same builder from the document's own `build_config` — the revision, route, kit rows, norms and
quantities of the document stay as stored, only `card` is replaced. Each operation of the view says where its card came
from (`card_source`): «template» — the template (unchanged since the build, or filled anew), «edited» — corrected in
this ETK by hand («Править операцию»), «snapshot» — the copy made at the build (no template in the library any more, an
imported ETK without a build config, or filling failed).

Which template version a build saw is stamped in `document.source.templates` ({template id: version}); a document
built before the stamp counts a template as changed when its ERP edit is newer than the card's last update."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import json
from typing import Any

from .etk_builder import (
    COMBINED_DEFECTS, PICKED_LINE, TEMPLATE_LINE, build_etk, traced_lines, with_coax_connectors,
)
from .etk_wording import END_LETTERS_AB, NATIVE_B, end_letters, end_phrases, stored_end_phrases
from .operation_cards import OperationCardTemplate
from .project_cards import TechcardValidationError, operation_aliases, operation_key, resolved_operation_key

TEMPLATE = "template"
EDITED = "edited"
SNAPSHOT = "snapshot"
# View-only keys of an operation: never stored back into the document.
VIEW_KEYS = ("card_source", "card_changed_at")
_COMBINED_CODES = tuple(component for _, component, _ in COMBINED_DEFECTS)


def template_version(card: OperationCardTemplate) -> str:
    """A short hash of what the template puts into a card — any edit (ERP record edit, saved template sheet, library
    reload) gives a new version."""
    content = {key: value for key, value in card.document().items() if key != "images"}
    return hashlib.sha1(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def _operations(document: Mapping[str, Any] | None) -> list[Any]:
    value = document.get("operations") if isinstance(document, Mapping) else None
    return value if isinstance(value, list) else []


def referenced(documents: Iterable[Mapping[str, Any] | None]) -> tuple[set[str], set[str]]:
    """Template ids and codes the documents' operations name (plus the cards whose defects combined cards add) — what
    a read of their live cards needs from the library."""
    ids: set[str] = set()
    codes: set[str] = set()
    for document in documents:
        for op in _operations(document):
            if not isinstance(op, Mapping):
                continue
            if str(op.get("template_id") or "").strip():
                ids.add(str(op["template_id"]).strip())
            if str(op.get("code") or "").strip():
                codes.add(str(op["code"]).strip())
    if ids or codes:
        codes.update(_COMBINED_CODES)
    return ids, codes


def load_templates(repository: Any, documents: Sequence[Mapping[str, Any] | None]) -> list[OperationCardTemplate]:
    """The library templates the documents need, read once (in the library's order, as a build reads them)."""
    ids, codes = referenced(documents)
    if not ids and not codes or repository is None:
        return []
    matching = getattr(repository, "matching", None)
    if callable(matching):
        return list(matching(ids, codes))
    return [card for card in repository.list() if card.source_id in ids or card.code in codes]


def template_for(op: Mapping[str, Any], by_id: Mapping[str, OperationCardTemplate],
                  templates: Sequence[OperationCardTemplate]) -> OperationCardTemplate | None:
    """The operation's template by its id; gone (a library reload renamed it, 0192 merged the (A)/(B) sides) — by its
    code (one template per code). An operation built without a card (its template was missing then) gets none: the ETK
    stays as it was built."""
    template_id = str(op.get("template_id") or "").strip()
    if template_id in by_id:
        return by_id[template_id]
    code = str(op.get("code") or "").strip()
    if not template_id or not code or not isinstance(op.get("card"), Mapping):
        return None
    return next((card for card in templates if card.code == code), None)


def _after(left: datetime, right: datetime) -> bool:
    if (left.tzinfo is None) != (right.tzinfo is None):
        left, right = left.replace(tzinfo=None), right.replace(tzinfo=None)
    return left > right


def seen_versions(
    document: Mapping[str, Any] | None, templates: Sequence[OperationCardTemplate], built_at: datetime | None,
) -> dict[str, str]:
    """{template id: version} the document's cards were filled from: the build's stamp, else (a document built before
    the stamp) the current version of each template not edited in ERP after `built_at`, «» — edited after it."""
    source = document.get("source") if isinstance(document, Mapping) else None
    stamped = source.get("templates") if isinstance(source, Mapping) else None
    if isinstance(stamped, Mapping):
        return {str(key): str(value) for key, value in stamped.items()}
    by_id = {card.source_id: card for card in templates}
    seen: dict[str, str] = {}
    for op in _operations(document):
        if not isinstance(op, Mapping):
            continue
        template = template_for(op, by_id, templates)
        template_id = str(op.get("template_id") or "").strip()
        if template is None or not template_id:
            continue
        newer = template.changed_at is not None and built_at is not None and _after(template.changed_at, built_at)
        seen[template_id] = "" if newer else template_version(template)
    return seen


def stamp_templates(document: dict[str, Any], templates: Sequence[OperationCardTemplate]) -> dict[str, Any]:
    """The built document with the versions of the templates its operations were filled from."""
    by_id = {card.source_id: card for card in templates}
    versions = {
        str(op["template_id"]).strip(): template_version(by_id[str(op["template_id"]).strip()])
        for op in _operations(document)
        if isinstance(op, Mapping) and str(op.get("template_id") or "").strip() in by_id
    }
    source = document.get("source") if isinstance(document.get("source"), Mapping) else {}
    return {**document, "source": {**source, "templates": versions}}


def _edited_at(op: Mapping[str, Any]) -> str:
    edited = op.get("edited")
    raw = str(edited.get("at") or "") if isinstance(edited, Mapping) else ""
    try:
        return datetime.strptime(raw, "%d.%m.%Y %H:%M").isoformat()
    except ValueError:
        return ""


def _key(op: Mapping[str, Any]) -> str | None:
    try:
        return operation_key(dict(op))
    except TechcardValidationError:
        return None


def _hand_edited(op: Mapping[str, Any], manual: set[str] | frozenset[str]) -> bool:
    """Corrected in this ETK by hand («Править операцию»): its card no longer follows the template."""
    return bool(op.get("edited")) or _key(op) in manual


def follows_template(op: Mapping[str, Any], manual_keys: Iterable[str]) -> bool:
    """The operation's card comes from its template — the rule `live_document` applies, and so the operations a template
    change reaches (a draft is filled anew, an issued ETK gets an automatic revision); a hand-edited one keeps its card."""
    return isinstance(op, Mapping) and not _hand_edited(op, set(manual_keys)) and bool(str(op.get("template_id") or "").strip())


def live_document(
    document: Mapping[str, Any] | None, *, manual_keys: Iterable[str], templates: Sequence[OperationCardTemplate],
    built_at: datetime | None, refill_all: bool = False, stored: bool = False,
) -> Mapping[str, Any] | None:
    """A copy of the document whose operations carry the live card and `card_source` / `card_changed_at`.
    `stored` — an issued card: the cards stay as stored (a template change is a revision, not a silent refill), the
    labels come from the stored stamps (`edited`, `template_id`, `build_config`), the template's date is not read.
    `refill_all` — fill every template card anew even when the template did not change (tests: the builder's
    filling reproduces the stored copy)."""
    operations = _operations(document)
    if not operations:
        return document
    manual = set(manual_keys)
    by_id = {card.source_id: card for card in templates}
    seen = seen_versions(document, templates, built_at)
    config = document.get("build_config")
    stamped = (document.get("source") or {}).get("templates") if isinstance(document.get("source"), Mapping) else None
    result: list[Any] = []
    refill: dict[int, OperationCardTemplate] = {}
    for index, op in enumerate(operations):
        if not isinstance(op, Mapping):
            result.append(op)
            continue
        view = dict(op)
        if _hand_edited(op, manual):
            view.update(card_source=EDITED, card_changed_at=_edited_at(op))
            result.append(view)
            continue
        template_id = str(op.get("template_id") or "").strip()
        if not template_id:
            result.append(view)  # an own operation of «Ручная сборка»: its card is its own, no template to follow
            continue
        if stored:
            # the stamp of the build (`source.templates`): the card was filled from its template; else snapshot
            from_template = isinstance(config, Mapping) and (
                template_id in stamped if isinstance(stamped, Mapping) else template_for(op, by_id, templates) is not None)
            view.update(card_source=TEMPLATE if from_template else SNAPSHOT, card_changed_at="")
            result.append(view)
            continue
        template = template_for(op, by_id, templates)
        if template is None or not isinstance(config, Mapping):
            view.update(card_source=SNAPSHOT, card_changed_at="")
        else:
            view.update(card_source=TEMPLATE,
                        card_changed_at=template.changed_at.isoformat() if template.changed_at else "")
            if refill_all or seen.get(template_id) != template_version(template):
                refill[index] = template
        result.append(view)
    if refill:
        rebuilt = _rebuilt_cards(document, templates, refill, result)
        for index in refill:
            card = rebuilt.get(index)
            if card is None:
                result[index].update(card_source=SNAPSHOT, card_changed_at="")
            else:
                result[index]["card"] = card
    if isinstance(config, Mapping):
        result = [with_coax_connectors(op, config) if isinstance(op, Mapping) else op for op in result]
    return {**document, "operations": result}


def _rebuilt_cards(
    document: Mapping[str, Any], templates: Sequence[OperationCardTemplate],
    refill: Mapping[int, OperationCardTemplate], operations: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    """The cards of the `refill` operations filled by the builder from the document's build config and the current
    templates; an operation the build no longer gives the same way (key, template) — none."""
    cards = list(templates)
    known = {card.source_id for card in cards}
    for index, template in refill.items():
        template_id = str(operations[index].get("template_id") or "").strip()
        if template_id and template_id not in known:
            cards.append(replace(template, source_id=template_id))
            known.add(template_id)
    try:
        built = build_etk(document["build_config"], cards)
        built["operation_key_aliases"] = operation_aliases(document, built)
    except Exception:  # noqa: BLE001 — a config the builder no longer takes keeps the stored copies
        return {}
    by_key = {_key(op): op for op in _operations(built) if isinstance(op, Mapping)}
    found: dict[int, dict[str, Any]] = {}
    for index in refill:
        op = operations[index]
        key = _key(op)
        twin = by_key.get(resolved_operation_key(key, built)) if key is not None else None
        if (twin is not None and isinstance(twin.get("card"), Mapping)
                and str(twin.get("template_id") or "") == str(op.get("template_id") or "")):
            found[index] = deepcopy(dict(twin["card"]))
    return found


def fresh_card(
    document: Mapping[str, Any] | None, key: str, templates: Sequence[OperationCardTemplate],
) -> Mapping[str, Any] | None:
    """The card of one operation filled from its current template now — a hand edit of the operation set aside. None
    when the builder cannot fill it (no template, no build config). Its steps and tooling lines name the template's line
    they were filled from (`etk_builder.TEMPLATE_LINE`) — what `template_record` writes back by."""
    operations = [
        {name: value for name, value in op.items() if name != "edited"} if isinstance(op, Mapping) and _key(op) == key
        else op for op in _operations(document)
    ]
    if not operations:
        return None
    with traced_lines():
        live = live_document({**document, "operations": operations}, manual_keys=(), templates=templates, built_at=None,
                             refill_all=True)
    for op in _operations(live):
        if isinstance(op, Mapping) and _key(op) == key and op.get("card_source") == TEMPLATE:
            card = op.get("card")
            return {**card, TEMPLATE_LINE: True} if isinstance(card, Mapping) else None
    return None


# ── «Сохранить также в шаблон»: the edited ETK card back into its template ──

def _same(left: object, right: object) -> bool:
    return str(left or "").strip() == str(right or "").strip()


def _tool_key(tool: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(tool.get(field) or "").strip() for field in (
        "section", "name", "inventory_number", "program", "parameters", "norm", "unit"))


_TOOL_TEXTS = ("name", "parameters", "norm")
_TOOL_COLUMNS = ("name", "inventory_number", "program", "parameters", "norm", "unit")
_EDITED_LIKE = 0.6  # how alike a text the technologist edited is to the text it was


def _template_texts(template: OperationCardTemplate) -> list[str]:
    texts = [template.name, template.safety, template.defects]
    texts += [text for step in template.steps for text in (step.text, step.tolerance)]
    texts += [str(getattr(tool, key, "") or "") for tool in template.tooling for key in _TOOL_TEXTS]
    return texts


def _paired(edited: Sequence[tuple[str, str, tuple[str, ...]]], shown: Sequence[tuple[str, str, tuple[str, ...]]]) -> dict[int, int]:
    """{edited line: the line the card showed}, one to one, inside one section — each line as (section, text, all of it):
    the untouched lines first, then an equal text, then the most alike one, then, in a section with as many lines as it
    had, the line at the same place (a text rewritten whole). A line without one is new."""
    pairs: dict[int, int] = {}
    free = dict(enumerate(shown))
    for part in (slice(0, 3), slice(0, 2)):
        for index, line in enumerate(edited):
            same = next((number for number, other in free.items() if other[part] == line[part]), None) if index not in pairs else None
            if same is not None:
                pairs[index] = same
                del free[same]
    ratios = sorted((-SequenceMatcher(None, other[1], line[1], autojunk=False).ratio(), index, number)
                    for index, line in enumerate(edited) if index not in pairs
                    for number, other in free.items() if other[0] == line[0])
    for ratio, index, number in ratios:
        if -ratio >= _EDITED_LIKE and index not in pairs and number in free:
            pairs[index] = number
            del free[number]
    places = [[[index for index, line in enumerate(lines) if line[0] == section] for lines in (edited, shown)]
              for section in dict.fromkeys(line[0] for line in edited)]
    for ours, theirs in places:
        for index, number in zip(ours, theirs) if len(ours) == len(theirs) else ():
            if index not in pairs and number in free:
                pairs[index] = number
                del free[number]
    return pairs


def template_record(
    template: OperationCardTemplate, filled: Mapping[str, Any] | None, edited: Mapping[str, Any], *, letters: str = "",
) -> dict[str, Any]:
    """The template record to save from the card edited in an ETK. What the technologist left as it was shown goes
    back as the template has it (with its placeholders «{{…}}», no crimp height or applicator of this product);
    what he changed is written as he typed it. The template's name stays. Every field is compared on its own: a step, its
    tolerance, the safety text, the defects, each column of a tooling line.

    `filled` — the card as the builder fills it now (`fresh_card`): its lines name the template's lines they came from.
    What the builder put there for this product (the applicator, the HEX, a line of its own, the chosen machine) is never
    written into the template, and a line of the template the builder left out of the card stays in it. An edit of the
    machine picked for this card is refused (ValueError): the template holds another machine at that place, and the card,
    following its template again, would lose the edit.

    `letters` — the card's `endLetters`. A card with the letters А/Б shows the second end «Б»; a text it changed is stored
    by `etk_wording.stored_end_phrases`: each end phrase takes the letter the template's own text had there (a template
    naming the end «В» keeps «В», one naming it «Б» — CTRL_VSWR_coax, the coax strip «для сторон А и Б» — keeps «Б»), so
    the cards without the key on this template read what they read before. This is the only path from a built card into a
    template; the template screen, the sheets and «Новая операция» write the template's own texts."""
    keyed = letters == END_LETTERS_AB
    native_b = keyed and any(NATIVE_B.search(text) for text in _template_texts(template))

    def typed(text: object, original: object) -> object:
        return stored_end_phrases(text, original, native_b=native_b) if keyed else text

    filled = filled if isinstance(filled, Mapping) else {}
    if filled and TEMPLATE_LINE not in filled:
        raise TypeError("template_record: the filled card must come from fresh_card — its lines name the template's")
    safety = template.safety if _same(edited.get("safety"), filled.get("safety")) else typed(edited.get("safety"), template.safety)
    defects = str(edited.get("defects") or "")
    filled_defects = str(filled.get("defects") or "")
    own = template.defects.rstrip()
    if _same(defects, filled_defects):
        defects = template.defects
    else:
        if filled_defects.startswith(own) and len(filled_defects) > len(own):
            # The defects other cards add to a combined one are added again on every build — not stored in the template.
            added = filled_defects[len(own):]
            if defects.endswith(added):
                defects = defects[: len(defects) - len(added)]
        defects = typed(defects, template.defects)
    def words(value: object) -> str:
        return str(value or "").strip()

    def as_shown(text: object) -> str:
        with end_letters(letters):
            return words(end_phrases(words(text)))

    filled_steps = [step for step in filled.get("steps") or [] if isinstance(step, Mapping)]
    edited_steps = [step for step in edited.get("steps") or [] if isinstance(step, Mapping)]
    as_steps = lambda items: [("", words(step.get("text")), (words(step.get("kind")), words(step.get("tolerance")))) for step in items]
    shown_steps = _paired(as_steps(edited_steps), as_steps(filled_steps))
    mapped = len(filled_steps) == len(template.steps)
    steps = []
    for index, step in enumerate(edited_steps):
        shown = filled_steps[shown_steps[index]] if index in shown_steps else {}
        # A step the builder rewrote whole has no line of its own in the template: the one at its place, as many as there are.
        place = shown.get(TEMPLATE_LINE, shown_steps.get(index) if mapped else None)
        source = template.steps[place] if place is not None else None
        steps.append({"kind": step.get("kind"), **{
            key: getattr(source, key) if source is not None and _same(step.get(key), shown.get(key))
            else typed(step.get(key), getattr(source, key) if source is not None else None) for key in ("text", "tolerance")}})
    filled_tooling = [tool for tool in filled.get("tooling") or [] if isinstance(tool, Mapping)]
    edited_tooling = [tool for tool in edited.get("tooling") or [] if isinstance(tool, Mapping)]
    if [_tool_key(tool) for tool in edited_tooling] == [_tool_key(tool) for tool in filled_tooling]:
        tooling = [tool.__dict__ for tool in template.tooling]
    else:
        as_lines = lambda items: [(words(tool.get("section")), words(tool.get("name")), _tool_key(tool)) for tool in items]
        shown_lines = _paired(as_lines(edited_tooling), as_lines(filled_tooling))
        lines: list[tuple[int | None, dict[str, Any]]] = []  # (its place in the template, the line)
        for index, tool in enumerate(edited_tooling):
            shown = filled_tooling[shown_lines[index]] if index in shown_lines else None
            place = shown.get(TEMPLATE_LINE) if shown is not None else None
            unchanged = shown is not None and _tool_key(tool) == _tool_key(shown)
            if place is None or place == PICKED_LINE:
                if unchanged:
                    continue  # the builder's own line: every card gets it anew
                if shown is not None and words(shown.get("section")) == "Оборудование":
                    raise ValueError(
                        f"Станок «{words(shown.get('name'))}» подставлен этой карте по её данным, в шаблоне операции его строки "
                        "нет — правку этой строки в шаблон записать нельзя. Сохраните её только в карту, без «Сохранить также "
                        "в шаблон», или верните строку как была.")
                lines.append((None, {**tool, **{key: typed(tool.get(key), None) for key in _TOOL_TEXTS}}))
                continue
            source = template.tooling[place]
            line = {"section": tool.get("section"), "number": source.number}
            for key in _TOOL_COLUMNS:
                own_text, text = getattr(source, key), tool.get(key)
                if _same(text, shown.get(key)):
                    line[key] = own_text
                    continue
                # What the builder appended to the template's text («Шестигранные матрицы — HEX 5,41 мм») is this product's.
                added = words(shown.get(key))[len(as_shown(own_text)):] if words(own_text) and words(
                    shown.get(key)).startswith(as_shown(own_text)) else ""
                text = words(text)[: -len(added)].rstrip() if added and words(text).endswith(added) else text
                line[key] = typed(text, own_text) if key in _TOOL_TEXTS else text
            lines.append((place, line))
        if filled:
            # The template's lines this card never showed (the machine not chosen) are not the technologist's to remove.
            shown_places = {tool.get(TEMPLATE_LINE) for tool in filled_tooling}
            for place in (place for place in range(len(template.tooling)) if place not in shown_places):
                at = next((index for index, (own_place, _) in enumerate(lines) if own_place is not None and own_place > place),
                          len(lines))
                lines.insert(at, (place, dict(template.tooling[place].__dict__)))
        tooling = [line for _, line in lines]
    return {
        "name": template.name, "safety": safety, "defects": defects, "revision": template.revision,
        "steps": steps, "tooling": tooling,
    }
