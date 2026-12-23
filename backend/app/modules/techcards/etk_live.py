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

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import json
from typing import Any

from app.shared.clock import shop_moment

from .etk_builder import (
    COMBINED_DEFECTS, PICKED_LINE, TEMPLATE_LINE, build_etk, traced_lines, with_coax_connectors,
)
from .etk_fills import builder_fills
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
    """ISO момента правки. Новый штамп — момент с поясом (как записан); прежний — текст «дд.мм.гггг чч:мм» по часам
    стены без пояса (так и отдаётся, без пояса)."""
    edited = op.get("edited")
    raw = str(edited.get("at") or "").strip() if isinstance(edited, Mapping) else ""
    for read in (lambda text: datetime.strptime(text, "%d.%m.%Y %H:%M"), datetime.fromisoformat):
        try:
            return read(raw).isoformat()
        except ValueError:
            continue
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
                        card_changed_at=shop_moment(template.changed_at).isoformat() if template.changed_at else "")
            if refill_all or seen.get(template_id) != template_version(template):
                refill[index] = template
        result.append(view)
    if refill:
        rebuilt = _rebuilt(document, templates, refill, result)
        for index in refill:
            if index not in rebuilt:
                result[index].update(card_source=SNAPSHOT, card_changed_at="")
            else:
                result[index]["card"] = rebuilt[index]["card"]
    if isinstance(config, Mapping):
        result = [with_coax_connectors(op, config) if isinstance(op, Mapping) else op for op in result]
    return {**document, "operations": result}


def _rebuilt(
    document: Mapping[str, Any], templates: Sequence[OperationCardTemplate],
    refill: Mapping[int, OperationCardTemplate], operations: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    """The `refill` operations built anew from the document's build config and the current templates; an operation the
    build no longer gives the same way (key, template) or gives without a card — none."""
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
            found[index] = deepcopy(dict(twin))
    return found


def fresh_operation(
    document: Mapping[str, Any] | None, key: str, templates: Sequence[OperationCardTemplate], *, traced: bool = True,
) -> dict[str, Any] | None:
    """One operation as the builder gives it now, its card filled from the current template — a hand edit of it set aside.
    None when the builder cannot fill it (no template, no build config). The card's steps and tooling lines name the
    template's they were filled from (`etk_builder.TEMPLATE_LINE`) — what `template_record` writes back by; `traced=False` — without the marks, as a document
    keeps it."""
    operations = _operations(document)
    index = next((index for index, op in enumerate(operations) if isinstance(op, Mapping) and _key(op) == key), None)
    if index is None or not isinstance(document.get("build_config"), Mapping):
        return None
    template = template_for(operations[index], {card.source_id: card for card in templates}, templates)
    if template is None:
        return None
    if not traced:
        return _rebuilt(document, templates, {index: template}, operations).get(index)
    with traced_lines():
        operation = _rebuilt(document, templates, {index: template}, operations).get(index)
    if operation is None:
        return None
    return {**operation, "card": {**operation["card"], TEMPLATE_LINE: True}}


def fresh_card(
    document: Mapping[str, Any] | None, key: str, templates: Sequence[OperationCardTemplate],
) -> Mapping[str, Any] | None:
    """The card of `fresh_operation`."""
    operation = fresh_operation(document, key, templates)
    return operation["card"] if operation is not None else None


# ── «Сохранить также в шаблон»: the edited ETK card back into its template ──

def _same(left: object, right: object) -> bool:
    return str(left or "").strip() == str(right or "").strip()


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
    the untouched lines first, then an equal text, then an untouched line moved from another section, then the most alike
    one, then, in a section with as many lines as it had, the line at the same place (a text rewritten whole). A line
    without one is new."""
    pairs: dict[int, int] = {}
    free = dict(enumerate(shown))
    for part in (slice(0, 3), slice(0, 2), slice(1, 3)):
        for index, line in enumerate(edited):
            same = next((number for number, other in free.items() if other[part] == line[part] and (part.start == 0 or line[1])),
                        None) if index not in pairs else None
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


def _plain(value: object) -> str:
    """A field as it is compared: trimmed, one line end, «-» of an empty tolerance or program is empty."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return "" if text in ("-", "—") else text


_STEP_FIELDS = ("text", "tolerance")
_COLUMN_WORDS = {"name": "название", "inventory_number": "инвентарный номер", "program": "программа", "parameters": "параметры",
                 "norm": "норма", "unit": "единица", "section": "раздел"}


# The screen a template is edited on, and what is left of an edit the template cannot take — in every refusal.
OPERATIONS_SCREEN = "«База данных → Операции»"
WITHOUT_TICK = "в карте изменение сохранится без галочки «Сохранить также в шаблон»"
NOT_FILLED = ("Сборщик не заполняет карту этой операции по шаблону (нет данных сборки или операция в них другая) — в шаблоне её можно "
              f"править только в разделе {OPERATIONS_SCREEN}; {WITHOUT_TICK}")


def _refusal(element: str, feminine: bool) -> ValueError:
    """The one answer to an edit of what the builder writes for this product."""
    return ValueError(f"{element} заполняется значениями этого изделия — в шаблоне {'её' if feminine else 'его'} можно править только "
                      f"в разделе {OPERATIONS_SCREEN}; {WITHOUT_TICK}")


def _gone(line: Mapping[str, Any]) -> ValueError:
    """The answer to an edit of a line the card of today no longer has."""
    return ValueError(f"Строки «{_short(line.get('text') or line.get('name'))}» в карте, заполненной по нынешним данным, уже нет — её правка в "
                      f"шаблон не пойдёт. Откройте операцию заново после обновления карты; {WITHOUT_TICK}")


def _as_steps(steps: Iterable[Mapping[str, Any]]) -> list[tuple[str, str, tuple[str, ...]]]:
    return [("", _plain(step.get("text")), (_plain(step.get("kind")), _plain(step.get("tolerance")))) for step in steps]


def _as_tools(tools: Iterable[Mapping[str, Any]]) -> list[tuple[str, str, tuple[str, ...]]]:
    return [(_plain(tool.get("section")), _plain(tool.get("name")), tuple(_plain(tool.get(key)) for key in _TOOL_COLUMNS))
            for tool in tools]


def _rebased(edited: list[Mapping[str, Any]], seen: list[Mapping[str, Any]], filled: list[Mapping[str, Any]],
             fields: Sequence[str], as_lines: Callable[[Iterable[Mapping[str, Any]]], Any]) -> list[Mapping[str, Any]]:
    """The edit of the card the technologist saw (`seen`), laid on the card as it is filled now: what he left alone reads as
    now, a line that came since is there, a line gone since and left alone is not. A line gone since and edited has nowhere
    to go — ValueError: as a new line of the template it would carry this product's values to every other card."""
    to_seen, to_filled = _paired(as_lines(edited), as_lines(seen)), _paired(as_lines(seen), as_lines(filled))
    result: list[tuple[int | None, Mapping[str, Any]]] = []
    for index, line in enumerate(edited):
        before = seen[to_seen[index]] if index in to_seen else None
        place = to_filled.get(to_seen[index]) if before is not None else None
        if place is not None:
            line = {**line, **{key: filled[place].get(key) for key in fields if _plain(line.get(key)) == _plain(before.get(key))}}
        elif before is not None:
            if any(_plain(line.get(key)) != _plain(before.get(key)) for key in fields):
                raise _gone(before)
            continue
        result.append((place, line))
    if len(to_seen) < len(edited):  # a new line beside a line that is gone both ways may be that line rewritten whole
        for number, before in enumerate(seen):
            if number not in to_filled and number not in to_seen.values() and any(_plain(before.get(key)) for key in fields):
                raise _gone(before)
    return _with_left_out(result, [place for place in range(len(filled)) if place not in to_filled.values()], lambda place: filled[place])


def _with_left_out(lines: list[tuple[int | None, Any]], places: Iterable[int], line_at: Callable[[int], Any]) -> list[Any]:
    """`lines` — (place, line) — with the lines of the missing `places` put back in front of the first later one."""
    lines = list(lines)
    for place in places:
        at = next((index for index, (own, _) in enumerate(lines) if own is not None and own > place), len(lines))
        lines.insert(at, (place, line_at(place)))
    return [line for _, line in lines]


def _as_texts(lines: Iterable[Mapping[str, Any]]) -> list[tuple[str, str, tuple[str, ...]]]:
    return [("", _plain(line.get("text")), ()) for line in lines]


def _text_lines(value: object) -> list[dict[str, Any]]:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return [{"text": line} for line in text.split("\n")] if text else []


def _lines_of(card: Mapping[str, Any] | None, key: str) -> list[Mapping[str, Any]]:
    value = (card or {}).get(key)
    return _text_lines(value) if key in ("safety", "defects") else [line for line in value or [] if isinstance(line, Mapping)]


# What a card is made of and what of it is compared: {part: (its fields, how its lines are told apart)}.
_PARTS: dict[str, tuple[tuple[str, ...], Callable[[Iterable[Mapping[str, Any]]], list[tuple[str, str, tuple[str, ...]]]]]] = {
    "safety": (("text",), _as_texts), "defects": (("text",), _as_texts),
    "steps": (("kind", *_STEP_FIELDS), _as_steps), "tooling": (("section", *_TOOL_COLUMNS), _as_tools),
}


def edited_now(edited: Mapping[str, Any], seen: Mapping[str, Any] | None, filled: Mapping[str, Any]) -> dict[str, Any]:
    """The technologist's edit as an edit of the card as it is filled NOW. `seen` — the stored card he opened, when it is
    filled otherwise than now (a rule or a reference changed since): what he left alone in it is not an edit. None — a
    card of today, or a hand-edited one: whatever differs from what the builder shows now is his. ValueError — he edited
    a line the card of today no longer has."""
    result = dict(edited)
    for part, (fields, as_lines) in _PARTS.items() if seen is not None else ():
        lines = _rebased(_lines_of(edited, part), _lines_of(seen, part), _lines_of(filled, part), fields, as_lines)
        result[part] = "\n".join(str(line.get("text") or "") for line in lines) if part in ("safety", "defects") else [
            {key: value for key, value in line.items() if key != TEMPLATE_LINE} for line in lines]
    return result


def template_record(
    template: OperationCardTemplate, filled: Mapping[str, Any] | None, edited: Mapping[str, Any], *, letters: str = "", kind: str = "",
) -> dict[str, Any]:
    """The template record to save from the card edited in an ETK — «identical or refuse» (coordinator, 22.12.2026). For every
    element — a line of the safety text and of the defects, a step, its tolerance, each column of a tooling line — what the
    builder SHOWS for this card is compared with the template's OWN text:
    - shown word for word — an edit of it goes into the template, and so does the removal of a line all of which is;
    - filled or reworded by the builder, a place it fills on other cards even where this one had no value for it
      (`etk_fills.builder_fills`), or a line of its own — left alone, the template keeps its text (and what this card
      never showed stays in it); edited, removed or moved — ValueError, nothing is saved. A line with such an element that
      no line of the edit is recognised as is refused too: a rewritten line and a removed one look the same.
    So no value of one product reaches the cards of the others. The template's name stays.

    `filled` — the card as the builder fills it now (`fresh_card`): its lines name the template's they came from. `edited` — the
    edit of that card (`edited_now`). `letters` — the card's `endLetters`: word for word but for «Б» of an end phrase; an
    edited text keeps the template's letters (`etk_wording.stored_end_phrases`). `kind` — the type of the card's operation. This is the only path from a built card
    into a template; the template screen, the sheets and «Новая операция» write the template's own texts."""
    if not filled:
        raise ValueError(NOT_FILLED)
    if TEMPLATE_LINE not in filled:
        raise TypeError("template_record: the filled card must come from fresh_card — its lines name the template's")
    texts = _template_texts(template) if letters == END_LETTERS_AB else []
    fills = {(part, place, key) for part, place, key, _ in builder_fills(template, kind)}
    native_b = any(NATIVE_B.search(text) for text in texts)

    def stored(text: object, original: object) -> object:
        return stored_end_phrases(text, original, native_b=native_b, elsewhere=texts) if texts else text

    def verbatim(own: object, shown: object) -> bool:
        return _shown_as(own, letters) == _plain(shown)

    def merged(part: str, own: list[dict[str, Any]], element: Callable[[int, Mapping[str, Any], str], tuple[str, bool]],
               texts_of: Sequence[str]) -> list[dict[str, Any]]:
        """The lines of one part of the template after the edit. `element` — how a field of a shown line is called to the
        technologist; `texts_of` — the fields that are texts (they carry end letters)."""
        fields, as_lines = _PARTS[part]
        shown, sent = _lines_of(filled, part), _lines_of(edited, part)
        if part in ("safety", "defects"):
            blocks = SequenceMatcher(None, [_shown_as(line["text"], letters) for line in own], [_plain(line["text"]) for line in shown],
                                     autojunk=False).get_matching_blocks()
            shown = [{**line, **next(({TEMPLATE_LINE: block.a + number - block.b} for block in blocks
                                      if block.b <= number < block.b + block.size), {})} for number, line in enumerate(shown)]
        pairs = _paired(as_lines(sent), as_lines(shown))

        def filled_of(line: Mapping[str, Any]) -> list[str]:
            """The fields of a shown line that are not the template's own word for word, or that the template leaves to the builder
            whatever this card shows there; of the builder's own line — all it says."""
            place = line.get(TEMPLATE_LINE)
            if place in (None, PICKED_LINE):
                return [key for key in fields if key not in ("kind", "section") and _plain(line.get(key))]
            return [key for key in fields if not verbatim(own[place][key], line.get(key)) or (part, place, key) in fills]

        lines: list[tuple[int | None, dict[str, Any]]] = []
        for index, line in enumerate(sent):
            number = pairs.get(index)
            before = shown[number] if number is not None else None
            place = before.get(TEMPLATE_LINE) if before is not None else None
            changed = [key for key in fields if before is not None and _plain(line.get(key)) != _plain(before.get(key))]
            if before is not None and place in (None, PICKED_LINE):
                if changed:
                    raise _refusal(*element(number, before, changed[0]))
                continue  # the builder's own line: every card gets it anew
            if before is None:
                lines.append((None, {**line, **{key: stored(line.get(key), None) for key in texts_of}}))
                continue
            source = own[place]
            filled_here = filled_of(before)
            for key in changed:
                if key in filled_here or (key == "section" and filled_here):
                    raise _refusal(*element(number, before, key))
            lines.append((place, {**source, **{key: stored(line.get(key), source[key]) if key in texts_of else line.get(key) for key in changed}}))
        for number, before in enumerate(shown):
            if number not in pairs.values() and (of_product := filled_of(before)):
                raise _refusal(*element(number, before, of_product[0]))
        places = {line.get(TEMPLATE_LINE) for line in shown}
        return _with_left_out(lines, [place for place in range(len(own)) if place not in places], lambda place: dict(own[place]))

    def text_of(part: str, word: str) -> str:
        own = str(getattr(template, part) or "")
        if _same(edited.get(part), filled.get(part)):
            return own
        return "\n".join(str(line["text"]) for line in merged(part, _text_lines(own), lambda number, line, key: (
            f"Строка «{_short(line['text'])}» ({word})", True), ("text",)))

    return {
        "name": template.name, "revision": template.revision,
        "safety": text_of("safety", "требование безопасности"), "defects": text_of("defects", "дефекты"),
        "steps": merged("steps", [{"kind": step.kind, "text": step.text, "tolerance": step.tolerance} for step in template.steps],
                        lambda number, step, key: (f"Допуск шага {number + 1}" if key == "tolerance" else f"Шаг {number + 1}", False), _STEP_FIELDS),
        "tooling": merged("tooling", [dict(tool.__dict__) for tool in template.tooling], lambda number, tool, key: (
            f"Строка оснастки «{_short(tool.get('name'))}» ({_COLUMN_WORDS[key]})", True), _TOOL_TEXTS),
    }


def _shown_as(text: object, letters: str) -> str:
    with end_letters(letters):
        return _plain(end_phrases(str(text or "")))


def first_difference(edited: Mapping[str, Any], filled: Mapping[str, Any] | None) -> str:
    """Where the card filled from the saved template would not read as the technologist left it, "" — nowhere."""
    words = {"safety": "Строка {} требования безопасности", "defects": "Строка {} дефектов", "steps": "Шаг {}", "tooling": "Строка {} оснастки"}
    for part, (_, as_lines) in _PARTS.items():
        left, right = as_lines(_lines_of(edited, part)), as_lines(_lines_of(filled, part))
        if left != right:
            place = next((index for index, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
            return words[part].format(place + 1)
    return ""


def _short(value: object, limit: int = 80) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def filled_alike(stored: Mapping[str, Any] | None, filled: Mapping[str, Any] | None) -> bool:
    """The stored card reads as the builder fills it now — the technologist has seen what the template says today."""
    return isinstance(stored, Mapping) and isinstance(filled, Mapping) and not first_difference(stored, filled)
