"""Build a project ETK from a generator config and operation cards."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import re
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from dataclasses import replace as _replace

from app.shared.crimp_norm import CALCULATED_MARK, SUMMED_MARK, height_sentence, heights_text, notes_text

from .domain.pf_split import generator_split, same_split, validate_coax_finishing
from .domain.route import (
    Block, Route, RouteError, RouteOp, chain_route, derive_route, parse_route, route_json, route_levels, route_totals,
)
from .etk_marking import apply_marking, mark_length, mark_kind, TUBE_KINDS
from .etk_heat_shrink import PLACEHOLDER as SHRINK_PLACEHOLDER, apply_requirements, material_association
from .etk_wording import (
    END_KEY, END_LETTERS_KEY, TUBES_ON, apply_card as apply_wording, card_texts, end_b as _end_b, end_letters, end_letters_of,
    end_name, end_phrases, end_title, left_end_letter, put_on_context,
)
from .operation_cards import FORMER_PAIR_CODES, OperationCardTemplate, resolve_template_id
from .project_cards import CUSTOM_OP, KD_PRINT_CONNECTOR


# 2: result/semi-finished rows with quantities (SUPPLYMAP etkResult_/etkSemis_), combined cards carry the defects of
#    every transition they perform.
# 3: `route` — the block scheme of semi-finished products (domain/route.py); nothing else changed. An older document
#    gets its route derived on read (`document_route`), so a version-2 ETK is not stale: `refresh` rebuilds only
#    documents below ETK_REBUILD_VERSION and the route alone makes no new revision.
# 4: time norms without the card's setup (tPrep): the operator starts a task only once everything is ready, so planning
#    counts no preparation (owner 18.10). tPrep stays on the operation as information. Older documents keep their
#    norms; production takes the setup out of them (`norms_include_setup`).
ETK_VERSION = 4
ETK_REBUILD_VERSION = 2
# Оборудование по ID (migration 0171): строка «Оборудование» и станок `machine` несут id модели БД.ОБ. Это ключ
# идентичности, не содержания: ревизию ЭТК он сам по себе не выпускает (workflows/etk_refresh.IDENTITY_KEYS).
EQUIPMENT_ID = "equipment_model_id"
EQUIPMENT_TOOLS = "equipmentTools"
NO_COMPONENTS = {
    "SDR_tin", "INS_TUT", "INS_TUT_long", "PRS_SLEEVE_coax", "TWIST", "HEAT_TYT_short",
    "HEAT_TYT_long", "HEAT_TTK_short", "HEAT_TTK_long", "PRS_MHF",
    "PRS_MHF_LK", "PRS_IDC", "PRS_CAP", "PRS_COPPER", "INS_NEYLON",
    "INS_ПМЛ", "INS_MARK", "INS_CAP", "INS_lock", "INS_гофра_разрез",
    "INS_гофра_неразрез", "INS_стяжки", "INS_tape", "MOLD_hand", "MOLD_auto",
    "PLASM", "PRS_CAP_COAX", "INS_END_CAP", "PREP_FOLD",
}
PLACEHOLDERS = {
    "index": "{{INDEX}}", "name": "{{NAME}}", "wire_name": "{{WIRE_NAME}}",
    "wire_art": "{{WIRE_ART}}", "wire_qty": "{{WIRE_QTY}}", "length": "{{LENGTH}}",
    "semifinished": "{{SEMIFINISHED}}", "result": "{{RESULT}}",
    "term_name_a": "{{TERM_A_NAME}}", "term_art_a": "{{TERM_A_ART}}",
    "term_qty_a": "{{TERM_A_QTY}}", "conn_name_a": "{{CONN_A_NAME}}",
    "conn_art_a": "{{CONN_A_ART}}", "conn_qty_a": "{{CONN_A_QTY}}",
    "term_name_b": "{{TERM_B_NAME}}", "term_art_b": "{{TERM_B_ART}}",
    "term_qty_b": "{{TERM_B_QTY}}", "conn_name_b": "{{CONN_B_NAME}}",
    "conn_art_b": "{{CONN_B_ART}}", "conn_qty_b": "{{CONN_B_QTY}}",
    "op_num": "{{OP_NUM}}", "t_prep": "{{T_PREP}}", "t_op": "{{T_OP}}",
    "t_machine": "{{T_MACHINE}}", "tolerance": "{{ДОПУСК}}", "length_kd": "[L КД]",
}
TWIST_PITCH, TWIST_PAIRS = "‹шаг›", "‹провода›"
# Every mark in a template's text the builder puts a value of the product in place of (all it writes — `etk_fills`).
BUILDER_MARKS = (*PLACEHOLDERS.values(), TWIST_PITCH, TWIST_PAIRS, SHRINK_PLACEHOLDER, TUBES_ON)


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value or "0").strip().replace(",", "."))
    except InvalidOperation:
        return Decimal(0)


def _number(value: object, default: Decimal = Decimal(0)) -> Decimal:
    number = _decimal(value)
    return number if number else default


def _format(value: object, places: int = 4) -> str:
    number = _decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    text = format(number, "f").rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


def _part_quantity(config: Mapping[str, Any]) -> Decimal:
    quantity = _decimal(config.get("partQty"))
    return quantity if quantity > 0 else Decimal(1)


def _wires(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, Any]]:
    routed = op.get("wires")
    source = routed if isinstance(routed, list) else config.get("wires")
    return [dict(item) for item in source or [] if isinstance(item, Mapping)]


def _kind(op: Mapping[str, Any]) -> str:
    return {"prsTerm": "prs", "insTerm": "ins", "solderConn": "sdr"}.get(str(op.get("type")), "")


def _endpoint(op: Mapping[str, Any]) -> dict[str, Any]:
    value = op.get("ep")
    return dict(value) if isinstance(value, Mapping) else {}


def _endpoint_b(op: Mapping[str, Any]) -> dict[str, Any]:
    """Side В of a cut that crimps both ends on the machine (`epB`, generator «Обе стороны»); {} for any other op."""
    value = op.get("epB") if op.get("type") == "cutWireCrimp" else None
    return dict(value) if isinstance(value, Mapping) else {}


def _side_b_op(op: Mapping[str, Any]) -> dict[str, Any]:
    """The side-В view of a both-sides cut: the same operation with `ep` = `epB`, for location and placeholders."""
    return {**op, "side": "B", "ep": _endpoint_b(op)}


def _side_label(op: Mapping[str, Any]) -> str:
    """The end letter of an operation's side as people read it: «А», and «В» or «Б» by the card's `endLetters`."""
    return _end_b() if op.get("side") == "B" else "А"


def _two_sided(config: Mapping[str, Any]) -> bool:
    """The card has two ends worked on by separate operations (at least one operation of side A and one of side B): then
    the result of such an operation says which end it worked on (29.12.2026). A big assembly has many ends, each named by
    its own label (`_location`), not by a letter."""
    if config.get("bigAssembly"):
        return False
    return {"A", "B"} <= {op.get("side") for op in _list(config.get("ops")) if isinstance(op, Mapping)}


def _with_side(op: Mapping[str, Any], config: Mapping[str, Any], name: str) -> str:
    """`name` with the end the operation worked on, «Терминалы обжаты (сторона А)», when the card has two such ends and
    the name does not tell the end already; a card with one processed end keeps its names."""
    if not name or op.get("side") not in ("A", "B") or not _two_sided(config):
        return name
    letter = _side_label(op)
    told = re.search(rf"[Сс]торон[а-я]* (?:А и )?{letter}(?!\w)|\((?:А и )?{letter}\)|с двух сторон"
                     rf"|[Кк]он(?:ец|цы) (?:А и )?{letter}(?!\w)|(?<!\w){letter} — под ", name)
    return name if told else f"{name} (сторона {letter})"


def _wires_text(count: int) -> str:
    """«1 провод», «2 провода», «5 проводов»: the full word, Russian plural."""
    tail = count % 100
    if 10 < tail < 20 or count % 10 >= 5 or count % 10 == 0:
        word = "проводов"
    elif count % 10 == 1:
        word = "провод"
    else:
        word = "провода"
    return f"{count} {word}"


def _location(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    endpoint = _endpoint(op)
    label = str(endpoint.get("label") or endpoint.get("connName") or "")
    return label if config.get("bigAssembly") and label else f"сторона {_side_label(op)}"


def _term_count(op: Mapping[str, Any], config: Mapping[str, Any]) -> int:
    count = sum(
        int(_number(wire.get("qty"), Decimal(1)) * _number(wire.get("cores"), Decimal(1)))
        for wire in _wires(op, config)
    )
    if config.get("topologyVersion") == 1 and isinstance(op.get("physicalEnds"), list):
        count = len({(end["idx"], end["unit"], end["side"]) for end in op["physicalEnds"]})
    endpoint = _endpoint(op)
    if (ends := _group_end_counts(op, count)) is not None:
        # «× N» (389К.3): the double-crimp correction belongs to each end — counted per end and summed.
        return sum(_end_terminals(endpoint, wires, pins) for wires, pins in ends)
    return _end_terminals(endpoint, count, None)


def _doubled_pins(endpoint: Mapping[str, Any]) -> set[int]:
    return {pin for pin in endpoint.get("doublePins") or [] if isinstance(pin, int) and not isinstance(pin, bool) and pin > 0}


def _end_terminals(endpoint: Mapping[str, Any], count: int, pins: set[int] | None) -> int:
    """Terminals of one end with `count` wires: `double` — `perTerm` wires per terminal; `doublePins` — two wires in one
    cavity share a terminal (when the end's rows are known — only its cavities that really hold two wires)."""
    if endpoint.get("double"):
        per_terminal = max(2, int(_number(endpoint.get("perTerm"), Decimal(2))))
        return (count + per_terminal - 1) // per_terminal
    # Двойной обжим в отдельных контактах (генератор, `doublePins`): два провода в контакте — один терминал на двоих.
    doubled = _doubled_pins(endpoint)
    return max(0, count - len(doubled if pins is None else doubled & pins))


def _wire_name(wire: Mapping[str, Any]) -> str:
    label = str(wire.get("art") or wire.get("name") or "").strip()
    length = _decimal(wire.get("length"))
    return " ".join(part for part in (label, f"{_format(length)}мм" if length else "") if part)


def _combined_wire_data(wires: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not wires:
        return {}
    if len(wires) == 1:
        return dict(wires[0])
    return {
        "name": "\n".join(str(item.get("name") or "") for item in wires),
        "art": "\n".join(str(item.get("art") or "") for item in wires),
        "qty": sum(_number(item.get("qty"), Decimal(1)) for item in wires),
        "length": "\n".join(str(item.get("length") or "") for item in wires),
    }


# Tubes put on before the crimp (generator 15.10): the sleeve over a connector (cutShr<n> / heatShr<side><ord>) and
# the tube on the jacket cut (cutJs<n> / heatJs<side>[n]). Their own words in the ETK title instead of «на пайке», and
# the shrinks of two sides or two connectors no longer share one ETK key (it refused the build: «уникальные код и
# сторону»).
_SLEEVE_KEY = re.compile(r"^(cutShr|cutJs|heatShr|heatJs)([AB]?)(\d*)$")


def _sleeve_suffix(op: Mapping[str, Any]) -> str:
    match = _SLEEVE_KEY.match(str(op.get("opKey") or ""))
    if not match:
        return ""
    kind, side, number = match.groups()
    tube = str(op.get("tutArt") or "ТУТ")
    letter = {"A": "А", "B": "В"}.get(side, "")
    if kind == "cutShr":
        return f"{tube} поверх разъёма"
    if kind == "cutJs":
        return f"{tube} на место разделки"
    if kind == "heatShr":
        return f"поверх разъёма {letter}{number}".rstrip()
    return f"на месте разделки {letter}{f' ({number})' if number else ''}".rstrip()


# Free tails of a complex harness (generator «Сложная сборка», 16.10): their own stripping and tinning, next to the
# stripping under the splices and the tinning of the main ends — the ETK title says whose ends they are.
TAIL_KEYS = frozenset({"stripTail", "tinTail"})
TAIL_SUFFIX = "свободные концы"
# Lugs on the free tails (generator «Свободные концы» → «Наконечник», owner 29.10): a strip of their own per lug kind
# (`stripLugF/L/T` — ferrules, cable lugs, tube lugs) and a crimp per lug article (`prsLug…`, the lug as `ep.termArt`).
# The stripper has one length setting, so lugs of several lengths are a strip per length — `stripLugF`, `stripLugF2`, … — and
# each names its lugs (`lugArts`, generator 23.12.2026): two sheets that differ by a number alone do not say whose ends they are.
TAIL_LUG_STRIPS = {"stripLugF": "под втулочные наконечники", "stripLugL": "под кабельные наконечники",
                   "stripLugT": "под трубчатые наконечники"}
_TAIL_LUG_STRIP = re.compile(r"(stripLug[FLT])\d*")
TAIL_LUG_CRIMP = "prsLug"


def _tail_lug_strip(op: Mapping[str, Any]) -> str:
    """«под втулочные наконечники» of a strip under the lugs of free tails, with the lugs where a kind has several; "" — another
    operation."""
    key = _TAIL_LUG_STRIP.fullmatch(str(op.get("opKey") or ""))
    lugs = ", ".join(str(art) for art in _list(op.get("lugArts")))
    return f"{TAIL_LUG_STRIPS[key.group(1)]} {lugs}".strip() if key else ""


def _tail_lug_crimp(op: Mapping[str, Any]) -> bool:
    return op.get("type") == "prsTerm" and str(op.get("opKey") or "").startswith(TAIL_LUG_CRIMP)

# How the splices are joined (generator «Сложная сборка», owner 16.10: «основа это обжим»): crimp with a sleeve, solder
# or band crimp. A config without `method` (before 16.10) builds as it did — no words added, no parts.
SPLICE_DONE = {
    "solder": "провода спаяны",
    "sleeve": "провода опрессованы гильзой",
    "band": "провода соединены ленточным обжимом",
    "ultrasonic": "провода сварены ультразвуком",
}

# Marking tubes of a complex harness (generator, owner 16.10, 713К.4 КБ1 «Маркировка "5" 4/2мм»): cut with the other
# tubes (`tutParts` — pieces per kit article), put on before the connectors are mounted, shrunk with the other shrinks.
MARK_TUBE_SUFFIX = "маркировка"
WIRE_MARK_SUFFIX = "маркировка проводов"


def _mark_tube(op: Mapping[str, Any]) -> bool:
    return bool(op.get("markTube")) and op.get("type") in {"cutTut", "insTut", "heatTut"}


def _wire_marks(op: Mapping[str, Any]) -> bool:
    """Маркировка проводов «откуда → куда» (generator, owner 26.10): its own cut/put-on/shrink, texts in `markTexts`."""
    return bool(op.get("wireMarks")) and _mark_tube(op)


# Метки по КД на нашей маркировочной трубке (generator, owner 07.12): printed on the Supvan TP80E ОБ.057 (card PRINT_MARK)
# by the cut `cutKdMark` (flag `kdPrint`); `marks` — the КД marks (text, target, place, `lengthMm`, the tube
# «Термотрубка маркировочная Ø …» — the printer's consumable sized by what lies under the mark, never a kit row); they are
# put on and shrunk by the marking operations (onMark…/heatMark…) like the kit marking tubes.
KD_PRINT_KEY = "cutKdMark"
KD_PRINT_SUFFIX = KD_PRINT_CONNECTOR  # key spelling stays «по КД»: project_cards.operation_key


def _kd_print(op: Mapping[str, Any]) -> bool:
    return bool(op.get("kdPrint")) and op.get("type") == "cutTut" and _mark_tube(op)


def _kit_mark_print(op: Mapping[str, Any]) -> bool:
    """Печать меток состава на портативном TP80E (generator 10.12, «Чем печатаем», cutMark → PRINT_MARK): the cut carries the
    marks, so the ETK gives the print operation its `fields.marks` (the label window, numbers and the ОТК list read them);
    the fitting operation shows the same marks as `markPlaces` only. The ZCUT-RT660 variant carries `markTexts` without
    `marks` — its queue line prints them, no labels in the label window."""
    return (op.get("type") == "cutTut" and _mark_tube(op) and not op.get("kdPrint") and not op.get("wireMarks")
            and str(op.get("opKey") or "").startswith("cutMark") and _kd_marks(_mark_items(op)))


def _mark_fit(op: Mapping[str, Any]) -> bool:
    """Надеть метки-трубки (generator 10.12, G09: onMark… — INS_TUT with `markTube` and the marks it puts on): the ETK gets the
    table «метка → куда, расстояние, трубка, длина» (`fields.markPlaces`) and one step that points to it."""
    return op.get("type") == "insTut" and _mark_tube(op) and _kd_marks(_mark_items(op))


MARK_FIT_STEP = ("Надеть метки по таблице «Места установки меток»: каждую надпись — на ветвь (разъём, провод) своей строки, "
                 "на расстоянии из графы «Где»; надписи всех меток читаются в одну сторону.")
# Review 10.12 (#1370): the INS_TUT template's own steps («надеть трубки из входа „Полуфабрикат 2“ … согласно КД», «сдвинуть
# трубки от зоны пайки») contradict the «Где» column — a mark moved away is shrunk in the wrong place. The fitting operation
# gets its own set of «Операция» steps; the template's checks stay, with the marks added to them.
MARK_FIT_STEPS = (
    "Взять напечатанные метки из входа операции; надписи сверить с таблицей «Места установки меток».",
    MARK_FIT_STEP,
    "Метки не сдвигать до усадки: каждая усаживается на месте из графы «Где».",
)
MARK_FIT_CHECK = "Надписи и места меток — по таблице «Места установки меток»."


def _mark_fit_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """«Надеть метки»: the marks set replaces the template's «Операция» steps; its «Контроль» steps stay and name the table."""
    work = [{"number": "", "kind": "Операция", "text": text, "tolerance": ""} for text in MARK_FIT_STEPS]
    checks = [{**step, "text": f"{str(step.get('text') or '').rstrip()} {MARK_FIT_CHECK}".strip()}
              for step in steps if step.get("kind") == "Контроль"]
    if not checks:
        checks = [{"number": "", "kind": "Контроль", "text": f"ВИЗУАЛЬНЫЙ КОНТРОЛЬ: {MARK_FIT_CHECK}", "tolerance": "Согласно КД"}]
    return [{**step, "number": str(index)} for index, step in enumerate([*work, *checks], start=1)]


def _kd_print_text(item: Mapping[str, Any]) -> str:
    """«SA2.OUT» — Термотрубка маркировочная Ø 3,2 мм, 15 мм."""
    text = str(item.get("text") or item.get("target") or "").strip()
    material = str(item.get("name") or item.get("art") or "").strip()
    length = mark_length(item)
    return f"«{text}»" + (f" — {material}" if material else "") + (f", {_format(length)} мм" if length else "")


LASER_CUT_TYPES = {"cutWire", "cutWireStrip"}


def _laser_mark(op: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Лазерная маркировка провода на ОБ.019 (generator, owner 20.11): only a cut without crimping carries it."""
    mark = op.get("laserMark")
    return mark if op.get("type") in LASER_CUT_TYPES and isinstance(mark, Mapping) else None


def _mark_media(op: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Чем печатать маркировку проводов (generator, owner 20.11): `{kind: tube|tape, sizeMm}`; None — as before 20.11."""
    media = op.get("markMedia")
    return media if _wire_marks(op) and isinstance(media, Mapping) and media.get("kind") in {"tube", "tape"} else None


def _is_tape_mark(op: Mapping[str, Any]) -> bool:
    return (_mark_media(op) or {}).get("kind") == "tape"


# «Покрыть прозрачной трубкой» (generator, owner 20.11): a clear heat-shrink piece over the printed mark (tape or tube),
# length = mark length + 10 мм, cut on ОБ.018 (CUT_TUT_short), put on (INS_TUT), shrunk (HEAT_TYT_short). Its ops carry
# the generator opKeys below (no `markTube` / `wireMarks`: the clear tube is not a mark); the material is in
# `tutArt` / `tutName` / `tutParts` (`len` — the piece) / `shrinkMaterials`, optional `coverMm` — its Ø.
MARK_COVER_KEYS = frozenset({"cutWireMarkCover", "onWireMarkCover", "heatWireMarkCover"})
MARK_COVER_CUT = "cutWireMarkCover"
MARK_COVER_SUFFIX = "прозрачная трубка поверх маркировки"
MARK_COVER_EXTRA_MM = Decimal(10)


def _mark_cover(op: Mapping[str, Any]) -> bool:
    return op.get("opKey") in MARK_COVER_KEYS and op.get("type") in {"cutTut", "insTut", "heatTut"}


def _cover_cut(config: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((item for item in _list(config.get("ops")) if isinstance(item, Mapping)
                 and item.get("opKey") == MARK_COVER_CUT and item.get("type") == "cutTut"), None)


def _cover_name(cover: Mapping[str, Any]) -> str:
    """The clear tube by its name («ТУТ(HF) 4/2 прозрачная»), the article («83266») only when no name is given."""
    parts = _tut_parts(cover)
    return str(cover.get("tutName") or (parts[0]["name"] if parts else "") or cover.get("tutArt")
               or (parts[0]["art"] if parts else "")).strip()


def _cover_step_text(cover: Mapping[str, Any], mark: Mapping[str, Any]) -> str:
    """«Поверх метки — прозрачная термоусадочная трубка ТУТ 6/3 прозрачная Ø 6, L 25 мм»: the cover's piece, else the
    mark's length + 10 мм."""
    parts = _tut_parts(cover)
    tube = _cover_name(cover)
    length = _decimal(parts[0]["len"]) if parts else Decimal(0)
    mark_parts = _tut_parts(mark)
    if length <= 0 and mark_parts and _decimal(mark_parts[0]["len"]) > 0:
        length = _decimal(mark_parts[0]["len"]) + MARK_COVER_EXTRA_MM
    size = _decimal(cover.get("coverMm"))
    return ("Поверх метки — прозрачная термоусадочная трубка" + (f" {tube}" if tube else "")
            + (f" Ø {_format(size)}" if size > 0 else "") + (f", L {_format(length)} мм" if length > 0 else ""))


def _laser_step_text(mark: Mapping[str, Any]) -> str:
    text = lambda key: str(mark.get(key) or "").strip()  # noqa: E731
    if mark.get("mode") == "full":
        return f"Маркировка лазером: по всей длине «{text('middle') or text('front')}» шаг {_format(mark.get('stepMm'))} мм"
    front, back = _format(mark.get("frontMm")), _format(mark.get("backMm"))
    offsets = front if front == back else f"{front} / {back}"
    return f"Маркировка лазером: по краям «{text('front')}» / «{text('back')}», {offsets} мм от торца"


def _media_step_text(media: Mapping[str, Any], op: Mapping[str, Any]) -> str:
    size = _format(media.get("sizeMm"))
    head = f"Маркировка: трубка Ø {size}" if media.get("kind") == "tube" else f"Маркировка: лента {size} мм"
    texts = [str(text).strip() for text in _list(op.get("markTexts")) if str(text).strip()]
    return f"{head} " + "; ".join(f"«{text}»" for text in texts) if texts else head


def _with_mark_step(steps: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The marking line goes before the first check (the checks see the marks too); the steps are renumbered."""
    at = next((index for index, step in enumerate(steps) if step.get("kind") == "Контроль"), len(steps))
    line = {"number": "", "kind": "Операция", "text": text, "tolerance": ""}
    return [{**step, "number": str(index)} for index, step in enumerate([*steps[:at], line, *steps[at:]], start=1)]


def _tut_parts(op: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Pieces of a cut of several kit tubes (`tutParts`: art, name, count per item, length); [] — one tube (`tutArt`)."""
    parts = []
    for item in _list(op.get("tutParts")) if op.get("type") == "cutTut" else []:
        if not isinstance(item, Mapping):
            continue
        art = str(item.get("art") or item.get("name") or "").strip()
        count = _decimal(item.get("count"))
        if art and count > 0:
            parts.append({"art": art, "name": str(item.get("name") or art).strip(), "count": count, "len": str(item.get("len") or "").strip()})
    return parts


# «Сложная сборка» (generator, owner 16.10): one cut for every braid piece of the branches (CUT_NEYLON) — the braid is
# issued there, in metres; the branch «Монтаж оплётки» (`wrapCut`) only puts the cut piece on. One cut for every tube
# piece (`tutParts` without `markTube`) names the tubes it cut.
BRAID_CUT_SUFFIX = "оплётка"
TUBES_CUT_SUFFIX = "трубки"
# Sleeves put on before the second end is terminated (generator `wrapKind`, owner 11.12 — shop protocol 663К.2 of 09.12):
# a braid is cut with a hot knife and its ends melted; a PVC tube (кембрик, ТВ-50, ГОСТ 19034-82) and a corrugated
# tube are cut to length, put on and positioned by the drawing — nothing is melted or shrunk.
# kind → (noun, genitive, cut suffix, «надета» fact).
SLEEVE_WORDS = {
    "braid": ("Оплётка", "оплётки", BRAID_CUT_SUFFIX, "надета оплётка"),
    "tube": ("Трубка ПВХ", "трубки ПВХ", "трубка ПВХ", "надета трубка ПВХ"),
    "corrugated": ("Гофра", "гофры", "гофра", "надета гофра"),
}


def _sleeve_kind(op: Mapping[str, Any]) -> str:
    """The sleeve kind of a cut / put-on op ("braid", "tube", "corrugated"); "" — tape or not a sleeve."""
    kind = str(op.get("wrapKind") or "")
    return kind if kind in SLEEVE_WORDS and op.get("type") in {"cutTut", "insWrap"} else ""


def _braid_cut(op: Mapping[str, Any]) -> bool:
    """A cut of sleeve pieces of the branches (braid, PVC tube or corrugated tube), the material issued here in metres."""
    return op.get("type") == "cutTut" and bool(_sleeve_kind(op))


_PVC = re.compile(r"пвх", re.IGNORECASE)
_PVC_TWICE = re.compile(r"\b(трубк[аиу]) ПВХ (?=\S.*ПВХ)", re.IGNORECASE)
_CORRUGATED_TWICE = re.compile(r"\b(гофр[аыу])\s+гофр[аы]?\s+(?=\S)", re.IGNORECASE)


def _once(text: str) -> str:
    """«трубки ПВХ ТВ-50 ПВХ 8мм…» → «трубки ТВ-50 ПВХ 8мм…», «гофры Гофра ПП 16» → «гофры ПП 16»: the kind noun carries «ПВХ»
    only when the material name does not say it itself (owner 11.12, the cards of 663К.2)."""
    return _CORRUGATED_TWICE.sub(r"\1 ", _PVC_TWICE.sub(r"\1 ", text))


def _tube_genitive(material: str) -> str:
    """«трубки ПВХ» before a material, «трубки» when the material already says «ПВХ»."""
    return "трубки" if _PVC.search(material) else "трубки ПВХ"


def _sleeve_head(kind: str, material: str) -> str:
    """«Оплётка XP-3», «Трубка ПВХ ТВ-50 8,0 черная»; a tube / corrugated material already named by its noun («Трубка ТВ-50
    ПВХ 8мм…», «Гофра ПП 16») is not prefixed twice, nor is «ПВХ» said twice. The braid wording is as before."""
    noun = SLEEVE_WORDS[kind][0]
    first = noun.split()[0].lower()[:5]
    if kind != "braid" and material.strip().lower().startswith(first):
        return material.strip()
    if kind == "tube" and _PVC.search(material):
        noun = "Трубка"
    return f"{noun} {material}".strip()


def _sleeve_wording(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """The config with «ПВХ» / «гофра» said once in the labels of the tube and corrugated ops and in the pieces the ПФ
    scheme lists (cards issued before the generator said it once); a braid and a config without such ops — as they are."""
    ops = config.get("ops")
    if not isinstance(ops, list) or not any(isinstance(op, Mapping) and op.get("wrapKind") in {"tube", "corrugated"} for op in ops):
        return config
    fixed = [{**op, "label": _once(op["label"])} if isinstance(op, Mapping) and op.get("wrapKind") in {"tube", "corrugated"}
             and isinstance(op.get("label"), str) else op for op in ops]
    result = {**config, "ops": fixed}
    route = config.get("route")
    if isinstance(route, Mapping) and isinstance(route.get("edges"), list) and isinstance(route.get("blocks"), list):
        sleeve = {str(block.get("key")) for block in route["blocks"] if isinstance(block, Mapping) and block.get("kit")
                  and any(0 < position <= len(ops) and isinstance(ops[position - 1], Mapping)
                          and ops[position - 1].get("wrapKind") in {"tube", "corrugated"}
                          and ops[position - 1].get("type") == "cutTut"
                          for position in block.get("ops") or [] if isinstance(position, int))}
        edges = [{**edge, "item": _once(edge["item"])} if isinstance(edge, Mapping) and str(edge.get("from")) in sleeve
                 and isinstance(edge.get("item"), str) else edge for edge in route["edges"]]
        result["route"] = {**route, "edges": edges}
    return result


PVC_TUBE_NO_HEAT ="Трубку не нагревать: трубка ПВХ не термоусаживаемая, торцы не обрабатываются."


def _sleeve_lengths(op: Mapping[str, Any]) -> list[Decimal]:
    """The lengths (mm) of the pieces a sleeve op cuts or puts on, ascending; [] — the config gives none."""
    found = {_decimal(part["len"]) for part in _tut_parts(op)}
    found |= {_decimal(item.get("len")) for item in _list(op.get("tutSegs")) if isinstance(item, Mapping)}
    found.add(_decimal(op.get("wrapLen")))
    return sorted(length for length in found if length > 0)


def _sleeve_length_text(lengths: Sequence[Decimal]) -> str:
    """«L 300 мм» / «L 110 мм, 120 мм» — the numbers the card says instead of «по КД»."""
    return f"L {', '.join(f'{_format(length)} мм' for length in lengths)}"


def _trunk_gap(op: Mapping[str, Any]) -> dict[str, str]:
    """The trunk tube's end offsets from the connectors of sides А and В, mm, as the generator sends them (`trunkGap`, G5): the
    numbers greater than zero, and an offset typed as zero («0» — the tube starts flush with the connectors, L07 21.12.2026) as
    "0". An empty side is not set."""
    gap = op.get("trunkGap")
    if not isinstance(gap, Mapping):
        return {}
    found = {side: _format(_decimal(gap.get(side))) for side in ("A", "B") if _decimal(gap.get(side)) > 0}
    if not found or _EDITION.get() < 1:
        return found  # nothing above zero — nothing to name; a card built before L07 — a zero stays «нет в карте»
    return {**found, **{side: "0" for side in ("A", "B") if side not in found and _typed_zero(gap.get(side))}}


def _typed_zero(value: object) -> bool:
    """«0», «0,0», 0 — a zero someone typed; empty / missing — not set."""
    text = str(value if value is not None else "").strip().replace(",", ".")
    try:
        return bool(text) and Decimal(text) == 0
    except InvalidOperation:
        return False


def _trunk_gap_text(op: Mapping[str, Any]) -> str:
    """«торец со стороны А — на 400 мм от разъёмов стороны А, со стороны В — на 200 мм» (one side given — the other «нет в карте»; a
    zero — «вплотную к разъёмам стороны В»); nothing sent — "": the steps keep «по чертежу», as before rules 5."""
    gap = _trunk_gap(op)
    if not gap:
        return ""

    def where(key: str, name: str) -> str:
        if key not in gap:
            return "расстояние нет в карте"
        return f"вплотную к разъёмам стороны {name}" if gap[key] == "0" else f"на {gap[key]} мм от разъёмов стороны {name}"
    return "; ".join(f"торец со стороны {name} — {where(key, name)}" for key, name in (("A", "А"), ("B", _end_b())))


_LONG_LENGTH_KD = "длина — по КД"
_LONG_PLACE = re.compile(r"^Установить трубку на расстоянии от разъёма или от метки по чертежу, измерить рулеткой\.?$")
_LONG_CHECK = "положение и длина трубки — по КД"


def _long_tube_card_steps(op: Mapping[str, Any], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rules 5: a trunk or branch tube of the card INS_TUT_long keeps the card's own steps (its time is per metre, its text is about a
    long tube) and says what the config knows: the length in the first check, the end offsets from the connectors of sides А and В in
    the placing step and in the control (`trunkGap`). Nothing sent — the card's wording («по чертежу», «по КД») stays, so one sheet
    never gives a number and «по чертежу» for the same thing."""
    length = _decimal(op.get("wrapLen"))
    gap = _trunk_gap_text(op)
    out = []
    for step in steps:
        text = str(step.get("text") or "")
        if length > 0:
            text = text.replace(_LONG_LENGTH_KD, f"длина {_format(length)} мм", 1)
        if gap and _LONG_PLACE.match(text):
            text = f"Установить трубку: {gap}, измерить рулеткой."
        if gap and step.get("kind") == "Контроль":
            text = text.replace(_LONG_CHECK, (f"длина трубки {_format(length)} мм" if length > 0 else "длина трубки") + f", положение: {gap}", 1)
        out.append({**step, "text": text})
    return out


def _sleeve_steps(op: Mapping[str, Any], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """«Ход операции» of a PVC tube (its own set: the INS_TUT / CUT_TUT_long cards speak of heat-shrink tubes) and of a
    corrugated tube put on without its own cut (the INS_гофра card does not cut). A braid keeps its card. The length the
    config knows is said in the step with its tolerance (as the wire cuts do); without a number the step says «нет в
    карте» (the tolerance column keeps «по КД»)."""
    kind = _sleeve_kind(op)
    if kind == "corrugated" and op.get("type") == "insWrap" and not op.get("wrapCut"):
        length = _decimal(op.get("wrapLen"))
        piece = f"длиной {_format(length)} мм" if length > 0 else "по длине участка (нет в карте)"
        cut = {"kind": "Операция", "text": f"Отрезать гофру {piece}, рез — по впадине гофры, без острых кромок.",
               "tolerance": _cut_tolerance(op, [length]) if length > 0 else "по КД"}
        return [{**step, "number": str(index)} for index, step in enumerate([cut, *steps], start=1)]
    if kind != "tube":
        return steps
    lengths = _sleeve_lengths(op)
    length = _sleeve_length_text(lengths) if lengths else ""
    tolerance = _cut_tolerance(op, lengths) if lengths else ""
    if op.get("type") == "cutTut":
        work = [
            ("Операция", "Включить станок. Заправить трубку ПВХ с бобины без натяжения и перекручивания.", ""),
            ("Операция", f"Задать длину отрезка {length}." if lengths else "Задать длину отрезка L — нет в карте.", tolerance or "по КД"),
            ("Операция", "Отрегулировать зазор подающих роликов так, чтобы стенки трубки не сплющивались.", ""),
            ("Операция", "Отрезать 2–3 пробных образца (тестовый рез).", ""),
            ("Контроль", "Проверить пробные образцы: рез ровный, перпендикулярный оси трубки; надрывы, продольные надрезы и "
                         "сплющивание просвета не допускаются.", "по КД"),
            ("Контроль", (f"Проверить длину {length} пробных образцов линейкой, свыше 1000 мм — рулеткой." if lengths
                          else "Проверить длину L пробных образцов линейкой, свыше 1000 мм — рулеткой."), tolerance or "по КД"),
            ("Операция", "Запустить автоматический цикл резки партии.", ""),
            ("Контроль", "Контролировать исполнителем длину и качество реза через каждые 100 отрезков и после регулировки станка.",
             tolerance or "по КД"),
            ("Операция", "Уложить отрезки в чистую тару без перегибов.", ""),
        ]
    else:
        # «Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная» → «ТВ-50 ПВХ 8мм (кембрик) чёрная»: the step says «трубки» itself.
        gap_text = _trunk_gap_text(op)
        material = re.sub(r"^\s*трубк[аи]\s+", "", str(op.get("wrapName") or op.get("wrapArt") or ""), flags=re.IGNORECASE).strip()
        noun = _tube_genitive(material)
        piece = (f" {material}" if material else "") + (f", {length}" if lengths else "")
        work = [] if op.get("wrapCut") else [
            ("Операция", f"Отрезать трубку ПВХ{piece}{'' if lengths else ' (длина — нет в карте)'} ножницами, рез перпендикулярно оси трубки.",
             tolerance or "по КД")]
        work += [
            ("Операция", f"Надеть {'отрезок ' if op.get('wrapCut') else ''}{noun}{piece} на жгут со свободного конца, до "
                         "монтажа второго конца, без перекрута и натяжения проводов.", "" if lengths else "по КД"),
            ("Операция", (f"Расположить трубку на жгуте: {gap_text}: положение и длину участка — рулеткой." if gap_text
                          else "Расположить трубку на жгуте по чертежу: положение и длину участка — рулеткой."), tolerance or "по КД"),
            ("Операция", PVC_TUBE_NO_HEAT, ""),
            ("Контроль", (f"Контролировать: длина трубки {length} — рулеткой; положение на жгуте — {gap_text or 'по чертежу'}; " if lengths
                          else f"Контролировать: длина трубки — нет в карте, положение — {gap_text or 'по чертежу'}; ")
             + "трубка без надрывов, проколов и заломов; изоляция проводов не повреждена.", tolerance or "по КД"),
        ]
    return [{"number": str(index), "kind": kind_, "text": text, "tolerance": tolerance_}
            for index, (kind_, text, tolerance_) in enumerate(work, start=1)]


# What can happen to a PVC / corrugated tube put on a harness (the INS_TUT card's list is heat-shrink's: melted jacket,
# shrink temperature — none of it is done to these tubes).
SLEEVE_DEFECTS = {
    "tube": "Типовые дефекты (NG): пропуск операции (после монтажа разъёма трубку уже не надеть — переделка узла); не тот "
            "типоразмер, цвет или длина трубки; трубка сдвинута от положения по чертежу; надрывы, проколы и заломы трубки; "
            "повреждение изоляции проводов.",
    "corrugated": "Типовые дефекты (NG): пропуск операции (после монтажа разъёма гофру уже не надеть — переделка узла); не тот "
                  "типоразмер или длина гофры; гофра сдвинута от положения по чертежу; трещины, надломы и заломы гофры; "
                  "острые кромки реза; повреждение изоляции проводов.",
}
# A hot-air station / heat gun does not belong to a tube that is not shrunk.
_HEAT_TOOL = re.compile(r"термофен|тепловой пистолет|горяч\w* воздух|паяльная станция", re.IGNORECASE)


# XT90 family (XT90, XT90S, XT90E, XT90E1, XT90H… — the generator's `detectSolderConn_` sends them all to SDR_XT90; XT60 /
# XT30 have cards of their own): the nylon body is deformed by a vice — hold it in the fixture (shop protocol 663К.2 of
# 09.12, owner 11.12). Worded as the step applied by hand to 663К.2 КБ3, without its protocol mark (a shop protocol date
# means nothing on other projects' cards); said once — a card that already says it (КБ3 with the mark) is left as is.
XT90_SOLDER_CODE = "SDR_XT90"
XT90_HOLD_RE = re.compile(r"корпус не зажимать", re.IGNORECASE)
XT90_VICE_RE = re.compile(r"(?<![а-яё])тиск", re.IGNORECASE)  # any wording about a vice, not «оттиск»
XT90_NO_VICE = "тиски не применять — следы сжатия на корпусе мешают установке заглушки"


def _xt90_no_vice(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """«…корпус не зажимать, тиски не применять — …» in the fixing step of the card; a card without that wording gets
    its own step after the fixing step (before the first one when none says «Закрепить»). Already said — unchanged."""
    if any(XT90_VICE_RE.search(str(step.get("text") or "")) for step in steps):  # «без тисков», «тиски не использовать»…
        return steps
    for index, step in enumerate(steps):
        text = str(step.get("text") or "")
        if XT90_HOLD_RE.search(text):
            said = XT90_HOLD_RE.sub(lambda found: f"{found.group(0)}, {XT90_NO_VICE}", text, count=1)
            return [*steps[:index], {**step, "text": said}, *steps[index + 1:]]
    at = next((index + 1 for index, step in enumerate(steps) if "закрепить" in str(step.get("text") or "").lower()), 0)
    line = {"kind": "Операция", "text": f"Корпус разъёма XT90 держать в приспособлении, {XT90_NO_VICE}.", "tolerance": ""}
    return [{**step, "number": str(index)} for index, step in enumerate([*steps[:at], line, *steps[at:]], start=1)]


SLEEVE_TOOLS = (
    (re.compile(r"рулетк", re.IGNORECASE), "Рулетка измерительная металлическая ГОСТ 7502-98"),
    (re.compile(r"ножниц", re.IGNORECASE), "Ножницы монтажные"),
)


def _sleeve_tools(tooling: list[dict[str, Any]], op: Mapping[str, Any]) -> None:
    """The put-on of a PVC / corrugated tube measures with a tape (and cuts with scissors when it has no cut of its own);
    the INS_TUT card lists no tools."""
    if any(_HEAT_TOOL.search(str(tool.get("name") or "")) for tool in tooling):
        tooling[:] = [tool for tool in tooling if not _HEAT_TOOL.search(str(tool.get("name") or ""))]
        counts: Counter[str] = Counter()
        for tool in tooling:
            counts[str(tool.get("section"))] += 1
            tool["number"] = str(counts[str(tool.get("section"))])
    if op.get("type") != "insWrap":
        return
    needed = [SLEEVE_TOOLS[0]] + ([SLEEVE_TOOLS[1]] if _sleeve_kind(op) == "tube" and not op.get("wrapCut") else [])
    for pattern, name in needed:
        if not any(pattern.search(str(tool.get("name") or "")) for tool in tooling):
            number = sum(1 for tool in tooling if tool.get("section") == "Инструмент") + 1
            tooling.append({"section": "Инструмент", "number": str(number), "name": name, "inventory_number": "",
                            "program": "", "parameters": "", "norm": "", "unit": ""})


# Butt sleeves of a splice (КВТ «ГС 2,5» — «Гильза соединительная неизолированная», «ГМЛ», «ГМ») and the insulated ones
# («ГСИ», anything called «изолированная» or with a cuff). The reference tab has no insulation column — the maker's
# series in the article says it («ГС» bare brass, «ГСИ» with a cuff) — so the article and the name decide.
_BUTT_SLEEVE = re.compile(r"(?<![а-яёa-z])(?:гс|гм|гмл)(?![а-яёa-z])|соединительн\w*\s+гильз|гильз\w*\s+соединительн", re.IGNORECASE)
_INSULATED_SLEEVE = re.compile(r"(?<![а-яёa-z])гси(?![а-яёa-z])|(?<!не)изолирован|манжет", re.IGNORECASE)


def _bare_butt_sleeve(part: Mapping[str, Any]) -> bool:
    text = f"{part.get('art') or ''} {part.get('name') or ''}"
    return bool(_BUTT_SLEEVE.search(text)) and not _INSULATED_SLEEVE.search(text)


def _bare_sleeve_splice(op: Mapping[str, Any]) -> bool:
    """A splice crimped with sleeves that are all bare butt sleeves: the card of pre-insulated lugs (cuff colour, cuff cut
    check) does not fit it. Insulated, mixed or unknown sleeves keep the card as it is."""
    if _splice_method(op) != "sleeve":
        return False
    parts = _splice_parts(op)
    return bool(parts) and all(_bare_butt_sleeve(part) for part in parts)


def _bare_sleeve_steps(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    """«Ход операции» of a splice crimped with bare butt sleeves: only what the sleeve and the shop's СТО ФРАК-001-2026
    (4.3.54–4.3.57 — the sleeve-splice rows) and ГОСТ Р 72182.2-2025 already say for sleeves and lugs; every number the
    card lacks is the maker's instruction's (ДИ)."""
    parts = _splice_parts(op)
    arts = ", ".join(str(part["art"]) for part in parts)
    tube_after = any(isinstance(item, Mapping) and item.get("type") == "insTut" and str(item.get("opKey") or "").startswith("insSpl")
                     for item in _list(config.get("ops")))
    strip = config.get("strip") if isinstance(config.get("strip"), Mapping) else {}
    # The same source as the splice figure: the generator's common strip (`build_config.strip`), its length is the card's own.
    strip_mm = str(strip.get("lenA") or strip.get("lenB") or "").strip().replace(".", ",") if strip.get("a") or strip.get("b") else ""
    strip_text = (f"Зачистить провода каждой стороны сростка на {strip_mm} мм, " if strip_mm else
                  "Зачистить провода каждой стороны сростка на половину длины гильзы (длина гильзы — по ДИ, нет в карте), ")
    work = [
        ("Операция", f"Подобрать пресс и матрицы под размер гильзы {arts} и сечения жил: профиль и число обжатий — по ДИ гильзы и "
                     "таблице матриц пресса. Гильза неизолированная.", ""),
        ("Операция", strip_text + "не повреждая проволоки сверх ГОСТ Р 72182.2-2025, п. 5.4.6, табл. 1; повив восстановить лёгким "
                     "подкручиванием, жилы не лудить.", ""),
        ("Операция", "Опрессовать 3–5 пробных образцов: жилы проводов каждой стороны ввести в гильзу навстречу друг другу до "
                     "упора в середине, жилы уложить параллельно, без скрутки (состав и укладка жил — по ГОСТ Р 72182.2-2025, "
                     "п. 5.6.1, 5.6.2); обжать по схеме изготовителя гильзы за полный цикл.", ""),
        ("Контроль", "Осмотреть пробные образцы под лупой, увеличение — по ГОСТ Р 72182.2-2025, п. 7.1, табл. 4: жилы обеих сторон "
                     "перекрывают друг друга на длину гильзы, параллельны, не скручены; вылет жил и зазор до изоляции — по ДИ, при "
                     "отсутствии в ДИ — по ГОСТ Р 72182.2-2025, п. 7.2.3, табл. 6; изоляция проводов в гильзу не заходит (п. 7.2.4); "
                     "гильза без трещин и заусенцев (ГОСТ 23592-96, п. 4.6.8); обжатие по центру гильзы.", ""),
        ("Контроль", "Проверить геометрию обжима: размер или высоту обжима измерить микрометром или штангенциркулем — по ДИ гильзы и "
                     "таблице матриц пресса; число и расположение обжатий — по схеме изготовителя гильзы.", "по ДИ"),
        ("Контроль", "Испытать пробный образец на отрыв на разрывной машине: усилие отрыва — не ниже значения по ДИ гильзы, при "
                     "отсутствии в ДИ — по ГОСТ Р 72182.2-2025, прил. А, табл. А.11. Испытанный образец в изделие не допускать.", "по ДИ"),
        ("Операция", "Опрессовать партию по переходу 3 — только при положительных результатах переходов 4–6.", ""),
        ("Контроль", "Контролировать каждое опрессованное соединение внешним осмотром по переходу 4 (контроль исполнителем — 100 %). "
                     "Дефектное соединение отрезать; повторный обжим и переделку не допускать (ГОСТ Р 72182.2-2025, прил. А, А.2 г)).", ""),
        ("Контроль", "Контролировать геометрию обжима партии по переходу 5: в начале смены, после замены матриц и через каждые "
                     "50–100 шт.", ""),
    ]
    if tube_after:
        work.append(("Операция", "Сросток остаётся неизолированным: трубку надеть и усадить в следующих операциях.", ""))
    return [{"number": str(index), "kind": kind_, "text": text, "tolerance": tolerance_}
            for index, (kind_, text, tolerance_) in enumerate(work, start=1)]


BARE_SLEEVE_DEFECTS = (
    "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.3 «Опрессовка (обжим) контактов и наконечников»:\n"
    "1. Критические — не допускаются:\n"
    "4.3.1 Инструмент, матрица, контакт и жила не согласованы; 4.3.14 Высота обжима вне допуска; 4.3.15 Обжимное соединение: "
    "усилие отрыва ниже нормы; 4.3.16 Сопротивление обжимного соединения выше нормы; 4.3.18 Жила в зоне обжима облужена или "
    "спаяна; 4.3.54 Гильза-сросток: усилие отрыва ниже нормы; 4.3.55 Повторный обжим соединения; 4.3.56 Гильза-сросток: состав "
    "и укладка жил не по норме; 4.3.57 Гильза-сросток: вылет жил или зазор до изоляции сверх нормы.\n"
    "Критерии, метод контроля и действие — по СТО ФРАК-001-2026; при расхождении приоритет у чертежа и ДИ изготовителя."
)


def _parts_text(parts: Sequence[Mapping[str, Any]]) -> str:
    return "; ".join(f"{part['art']} — {_format(part['count'])} шт" + (f" по {part['len']} мм" if part["len"] else "") for part in parts)


def _splice_method(op: Mapping[str, Any]) -> str:
    """The splice op's joining method, "" — not given or unknown (an old config: soldered, built as before)."""
    method = str(op.get("method") or "").strip() if op.get("type") == "splice" else ""
    return method if method in SPLICE_DONE else ""


def _splice_parts(op: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Sleeves (or the band material) the splices use, folded by article: `count` — splices per item. Solder takes
    none: a sleeve left over from another method is not issued."""
    if _splice_method(op) not in {"sleeve", "band"}:
        return []
    grouped: dict[str, dict[str, Any]] = {}
    for item in op.get("sleeves") or []:
        if not isinstance(item, Mapping):
            continue
        art = str(item.get("art") or item.get("name") or "").strip()
        count = _decimal(item.get("count"))
        if not art or count <= 0:
            continue
        row = grouped.setdefault(art, {"art": art, "name": str(item.get("name") or art).strip(), "count": Decimal(0)})
        row["count"] += count
    return list(grouped.values())


def _suffix(op: Mapping[str, Any]) -> str:
    operation_type = op.get("type")
    if op.get("opKey") in TAIL_KEYS:
        return TAIL_SUFFIX
    if lugs := _tail_lug_strip(op):
        return f"{TAIL_SUFFIX} {lugs}"
    if _tail_lug_crimp(op):
        return f"{TAIL_SUFFIX} {_terminal(op)}".strip()
    if operation_type == "cutWireStrip":
        return "разделка"
    if operation_type == "cutWireCrimp":
        crimp = "обжим + лужение" if op.get("tin") else "обжим А и В" if _endpoint_b(op) else "обжим"
        # Партии обжима при резке (генератор, 16.10): у каждой свой терминал — иначе ключи ЭТК совпали бы.
        return f"{crimp} {_cut_terminal(op)}".strip() if op.get("crimpBatch") else crimp
    if _mark_cover(op):
        return MARK_COVER_SUFFIX
    if _kd_print(op):
        return KD_PRINT_SUFFIX
    if _wire_marks(op):
        return WIRE_MARK_SUFFIX
    if _mark_tube(op):
        return MARK_TUBE_SUFFIX
    if _braid_cut(op):
        return SLEEVE_WORDS[_sleeve_kind(op)][2]
    if operation_type == "cutTut" and _tut_parts(op) and not op.get("tutArt"):
        return TUBES_CUT_SUFFIX
    if operation_type in ("cutTut", "heatTut") and _sleeve_suffix(op):
        return _sleeve_suffix(op)
    if operation_type == "cutTut":
        return str(op.get("tutArt") or "ТУТ")
    if operation_type == "insTut":
        return "на жгут" if op.get("harness") else "на сростки" if op.get("spliceWeld") else "под пайку"
    if operation_type == "heatTut":
        return "на жгуте" if op.get("harness") else "на сростках" if op.get("spliceWeld") else "на пайке"
    if _kind(op):
        endpoint = _endpoint(op)
        return str(endpoint.get("connName") or endpoint.get("connArt") or "")
    return ""


def _count_text(count: int, one: str, few: str, many: str) -> str:
    """«1 отрезок», «2 отрезка», «5 отрезков»: a number and the right Russian plural form."""
    tail = count % 100
    if 10 < tail < 20 or count % 10 >= 5 or count % 10 == 0:
        return f"{count} {many}"
    return f"{count} {one if count % 10 == 1 else few}"


def _cut_groups(wires: Sequence[Mapping[str, Any]]) -> str:
    """«НВ4 0,2 — 4 шт по 211 мм; НВ4 0,5 — 2 шт по 300 мм»: the cut wires folded by grade and length."""
    grouped: dict[tuple[str, str], Decimal] = {}
    for wire in wires:
        label = str(wire.get("art") or wire.get("name") or "").strip()
        length = _decimal(wire.get("length"))
        key = (label, _format(length) if length else "")
        grouped[key] = grouped.get(key, Decimal(0)) + _number(wire.get("qty"), Decimal(1))
    return "; ".join(
        (f"{label} — " if label else "") + f"{_format(count)} шт" + (f" по {length} мм" if length else "")
        for (label, length), count in grouped.items()
    )


def _side_word(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    """«Сторона А» for the start of a sentence; a big assembly names the end by its label."""
    location = _location(op, config)
    return location[:1].upper() + location[1:]


def _result_name(
    op: Mapping[str, Any], config: Mapping[str, Any], previous: str,
    done: Sequence[Mapping[str, Any]] | None = None, seed: str = "",
) -> str:
    """The semi-finished product an operation hands on, as one short Russian sentence (owner 19.10, «результат
    по-человечески»): the part's name and its state now — never a log of the steps behind it. `done` — the operations
    of the chain up to and including `op` (state is folded from them); `seed` — a product name the chain starts from
    (a hand-written one). Without `done` the chain is `previous` plus this operation."""
    operation_type = str(op.get("type") or "")
    if operation_type.startswith("coax"):
        return _with_side(op, config, _coax_result_name(op, config, done or [op]))
    if _mark_print(op):
        return _printed_marks_noun(op)
    base: str | None = (previous if done is None else seed) or None
    facts: list[tuple[str, Any]] = []
    for step in done if done is not None else [op]:
        base, facts = _harness_step(step, config, base, facts)
    return _with_side(op, config, _compose_result(base, facts))


def _with_fact(facts: list[tuple[str, Any]], key: str, payload: Any) -> list[tuple[str, Any]]:
    """The facts with `key` said anew: a crimped side is one more fact, any other kind replaces its earlier word
    («термоусадка надета» → «термоусадка усажена»)."""
    if key == "crimp":
        return [*facts, (key, payload)]
    if any(item[0] == key for item in facts):
        return [(key, payload) if item[0] == key else item for item in facts]
    return [*facts, (key, payload)]


def _fact_texts(facts: Sequence[tuple[str, Any]]) -> list[str]:
    """What is still to see on the part: stripped ends are not told once they are crimped, tinned or spliced; the
    same terminal crimped on both sides is one phrase."""
    keys = {key for key, _ in facts}
    crimps = [payload for key, payload in facts if key == "crimp"]
    texts: list[str] = []
    for key, payload in facts:
        if key == "strip" and keys & {"crimp", "splice", "tin"}:
            continue
        if key == "strip_tail" and keys & {"tail_tin", "tail_lug"}:
            continue
        if key == "tail_lug":
            texts.append(f"на {TAIL_SUFFIX} обжаты наконечники {', '.join(payload)}")
            continue
        if key == "crimp":
            if payload is not crimps[0]:
                continue
            if len(crimps) == 2 and crimps[0][1] == crimps[1][1] and crimps[0][0] != crimps[1][0]:
                texts.append(f"терминалы {payload[1]} обжаты с двух сторон")
            else:
                listed = [f"{terminal} ({place})" for place, terminal in crimps]
                texts.append("обжаты терминалы " + (" и ".join(listed) if len(listed) == 2 else ", ".join(listed)))
            continue
        texts.append(str(payload))
    return texts


def _compose_result(base: str | None, facts: Sequence[tuple[str, Any]]) -> str:
    texts = _fact_texts(facts)
    if not texts:
        return base or ""
    joined = ", ".join(texts)
    return f"{base}; {joined}" if base else joined[:1].upper() + joined[1:]


def _harness_step(
    op: Mapping[str, Any], config: Mapping[str, Any], base: str | None, facts: list[tuple[str, Any]],
) -> tuple[str | None, list[tuple[str, Any]]]:
    """One operation of a wire chain applied to the part's state: `base` (what the part is — the cut wires, a side
    put together) and the `facts` that hold of it now. An operation that makes a new part starts the state anew."""
    operation_type = str(op.get("type") or "")
    kind = _kind(op)
    wires = _wires(op, config)
    endpoint = _endpoint(op)
    has_previous = bool(base) or bool(facts)
    if _tail_lug_crimp(op):
        # Наконечники на хвостах не делают новой детали: к жгуту добавляется «на свободные концы обжаты наконечники …».
        done = next((payload for key, payload in facts if key == "tail_lug"), ())
        return base, _with_fact(facts, "tail_lug", (*done, _terminal(op)))
    if kind == "prs":
        terminal = str(endpoint.get("termArt") or endpoint.get("termName") or "")
        sources = list(dict.fromkeys(str(item) for item in op.get("wireSources") or [] if item))
        if op.get("side") == "B" and has_previous and len(sources) <= 1:
            return base, _with_fact(facts, "crimp", (_location(op, config), terminal))
        count = f"на {_wires_text(len(wires))} " if wires else ""  # нет проводов — не «на 0 проводов» (аудит 23.11, C4)
        return f"{_side_word(op, config)}: {count}обжаты терминалы {terminal}", []
    if kind == "ins":
        connector = str(endpoint.get("connArt") or endpoint.get("connName") or "")
        return f"{_side_word(op, config)} собрана: провода вставлены в разъём {connector}", []
    if kind == "sdr":
        connector = str(endpoint.get("connArt") or endpoint.get("connName") or "")
        return f"{_side_word(op, config)} собрана: провода припаяны к разъёму {connector}", []
    if operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"}:
        cut = f"Провода нарезаны: {_cut_groups(wires)}" if wires else ""
        terminal = str(endpoint.get("termArt") or endpoint.get("termName") or "")
        new: list[tuple[str, Any]] = []
        if terminal:
            new.append(("crimp", (_location(op, config), terminal)))
            side_b = _side_b_op(op)
            if _terminal(side_b):
                new.append(("crimp", (_location(side_b, config), _terminal(side_b))))
            if op.get("tin"):
                new.append(("tin_end", TINNED_END))
        elif operation_type == "cutWireStrip" and op.get("tin") and cut:
            # Хвосты «сросток → облуженный конец» (CUT_WIRE+2strip+tin): оба конца зачищены, хвост облужен тем же станком.
            new += [("strip", "концы зачищены"), ("tail_tin", f"{TAIL_SUFFIX} облужены")]
        return cut or None, new
    if _mark_tube(op):
        if _kd_print(op):
            listed = "; ".join(_kd_print_text(item) for item in _mark_items(op))
            return (f"Маркировка напечатана: {listed}" if listed else "Маркировка напечатана"), []
        if operation_type == "cutTut":
            parts = _tut_parts(op)
            listed = "; ".join(
                f"{part['art']} — {_format(part['count'])} шт" + (f" по {part['len']} мм" if part["len"] else "") for part in parts)
            texts = [str(text).strip() for text in _list(op.get("markTexts")) if str(text).strip()] if _wire_marks(op) else []
            head = f"Маркировка нарезана: {listed}" if listed else "Маркировка нарезана"
            if _is_tape_mark(op):
                # Лента маркиратора печатается и клеится, не нарезается (владелец 20.11).
                head = f"Маркировка напечатана: Лента {_format((_mark_media(op) or {}).get('sizeMm'))} мм"
            return (f"{head}. Надписи: {'; '.join(texts)}" if texts else head), []
        if operation_type == "insTut" and _is_tape_mark(op):
            return base, _with_fact(facts, "mark", "маркировка наклеена")
        return base, _with_fact(facts, "mark", "маркировка надета" if operation_type == "insTut" else "маркировка усажена")
    if _mark_cover(op):
        if operation_type == "cutTut":
            parts = _tut_parts(op)
            material = _cover_name(op)
            listed = "; ".join(f"{_format(part['count'])} шт" + (f" по {part['len']} мм" if part["len"] else "") for part in parts)
            head = f"Прозрачная трубка {material}".strip() + " нарезана"
            return (f"{head}: {listed}" if listed else head), []
        return base, _with_fact(facts, "mark_cover", "прозрачная трубка надета поверх маркировки" if operation_type == "insTut"
                                else "прозрачная трубка поверх маркировки усажена")
    if _braid_cut(op):
        material = str(op.get("tutArt") or "")
        head = _sleeve_head(_sleeve_kind(op), str(material or op.get("tutName") or ""))
        parts = _tut_parts(op)
        # Одна оплётка — отрезки без артикула: «Оплётка XP-3 нарезана: 2 шт по 120 мм; 2 шт по 110 мм».
        listed = ("; ".join(f"{_format(part['count'])} шт" + (f" по {part['len']} мм" if part["len"] else "") for part in parts)
                  if material else _parts_text(parts))
        return (f"{head} нарезана: {listed}" if listed else f"{head} нарезана"), []
    if operation_type == "cutTut" and _tut_parts(op) and not op.get("tutArt"):
        return f"Трубки нарезаны: {_parts_text(_tut_parts(op))}", []
    if operation_type == "cutTut":
        material = str(op.get("tutArt") or op.get("tutName") or "ТУТ")
        segments = op.get("tutSegs") if isinstance(op.get("tutSegs"), list) else []
        if any(item.get("len") for item in segments if isinstance(item, Mapping)):
            parts = [f"{item.get('count', 0)} шт по {item.get('len')} мм" for item in segments if item.get("len")]
            return f"Трубка {material} нарезана: {'; '.join(parts)}", []
        count = int(_decimal(op.get("tutCount")))
        return f"Трубка {material} нарезана" + (f": {_count_text(count, 'отрезок', 'отрезка', 'отрезков')}" if count else ""), []
    if operation_type == "insTut":
        return base, _with_fact(facts, "tube", "термоусадка надета" if op.get("harness") else "трубка надета на провода")
    if operation_type == "heatTut":
        return base, _with_fact(facts, "tube", "термоусадка усажена" if op.get("harness") else "трубка усажена")
    if operation_type == "stripCable":
        count = int(_decimal(op.get("tutCount")))
        tail = op.get("opKey") == "stripTail" or bool(_tail_lug_strip(op))
        if has_previous:
            return base, _with_fact(facts, "strip_tail" if tail else "strip", f"{TAIL_SUFFIX} разделаны" if tail else "концы разделаны")
        ends = f"{TAIL_SUFFIX} разделаны" if tail else "концы разделаны"
        return f"{ends[:1].upper()}{ends[1:]}: {count}", []
    if operation_type == "tin" and op.get("opKey") == "tinTail":
        return (base, _with_fact(facts, "tail_tin", f"{TAIL_SUFFIX} облужены")) if has_previous else (base, facts)
    method = _splice_method(op)
    if method:
        arts = [row["art"] for row in _splice_parts(op)]
        parts = (", ".join(arts[:-1]) + " и " if len(arts) > 1 else "") + arts[-1] if arts else ""  # no comma: the facts are joined by commas
        return base, _with_fact(facts, "splice", SPLICE_DONE[method] + (f" {parts}" if parts and method == "sleeve" else ""))
    labels = {
        "twist": ("twist", "провода скручены"), "tin": ("tin", "концы облужены"), "insMark": ("mark_print", "маркировка нанесена"),
        "seal": ("seal", "место загерметизировано"), "lace": ("lace", "наложен нитяной бандаж"),
        "pot": ("pot", "место залито компаундом"),
        "insWrap": ("wrap", SLEEVE_WORDS[_sleeve_kind(op)][3] if _sleeve_kind(op) else "намотана защитная лента"),
    }
    if has_previous and operation_type in labels:
        key, text = labels[operation_type]
        return base, _with_fact(facts, key, text)
    return base, facts


def _coax(config: Mapping[str, Any]) -> Mapping[str, Any]:
    value = config.get("coax")
    return value if isinstance(value, Mapping) else {}


def _coax_end(op: Mapping[str, Any], config: Mapping[str, Any]) -> Mapping[str, Any]:
    """The connector end of a coax operation (`config.coax.sideA` / `sideB` by the operation's side)."""
    side = _coax(config).get("sideB" if op.get("side") == "B" else "sideA")
    return side if isinstance(side, Mapping) else {}


def _coax_units(op: Mapping[str, Any]) -> Decimal:
    """Pieces per item a coax operation handles (`units`: two TUT pieces, two shield sleeves…); at least one."""
    return max(Decimal(1), _number(op.get("units"), Decimal(1)))


def _coax_cables(config: Mapping[str, Any]) -> Decimal:
    """Physical cables per assembly; saved recipes and connector reference data are both sources."""
    coax = _coax(config)
    counts = [_decimal(coax.get("cables"))]
    counts.extend(_decimal(end.get("channels")) for key in ("sideA", "sideB")
                  if isinstance(end := coax.get(key), Mapping))
    return max([Decimal(1), *(value for value in counts if value.is_finite() and value > 0 and value == value.to_integral_value())])


COAX_PROTECTIVE_TUT_LENGTHS = {"A": 35, "B": 35, "middle": 55}
# Clear cover over a printed label or tube = printed length + 10 мм (owner 20.11); the constants above stay for cards
# built before the label profile (no `coverPrintedMm`).
COAX_COVER_EXTRA_MM = 10
PRINTED_MARK_MATERIAL = {"tape": "Лента Vell VL-S641, 18 мм",
                         "tube": "Маркировочная трубка, принтер Supvan TP80E (ОБ.057)"}


def _printer_mark(op: Mapping[str, Any]) -> bool:
    """A printed coax mark (label tape or, with the factory number, a marking tube printed on the Supvan — `printedTube`):
    the stock is the printer's consumable — no BOM consumption, no tube cut length, its own result and steps. FAKRA
    marking tubes (`markMaterial` «tube» without the flag) are cut from the BOM TUT, as before."""
    return op.get("markMaterial") == "tape" or (op.get("markMaterial") == "tube" and op.get("printedTube") is True)


def _coax_cover_lengths(coax: Mapping[str, Any]) -> dict[str, Any]:
    printed = _decimal(coax.get("coverPrintedMm"))
    if printed.is_finite() and printed > 0:
        return {place: printed + COAX_COVER_EXTRA_MM for place in COAX_PROTECTIVE_TUT_LENGTHS}
    return dict(COAX_PROTECTIVE_TUT_LENGTHS)


def _coax_serial_tube(coax: Mapping[str, Any]) -> bool:
    serial = coax.get("serial")
    return isinstance(serial, Mapping) and serial.get("carrier") == "tube"


def _coax_tut(op: Mapping[str, Any], coax: Mapping[str, Any]) -> str:
    """The TUT of a coax op: end TUT beside printed marks carries its own article (`endTut`), else the config's."""
    return str(op.get("tutArt") or op.get("tutName") or coax.get("tutArt") or coax.get("tutName") or "").strip()


def _coax_protective_tubes(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Cut groups per assembly, shared by cutting, consumption, sketches and timing."""
    coax = _coax(config)
    lengths = coax.get("tutLengths")
    if not op.get("protective") or op.get("side") or not isinstance(lengths, Mapping):
        return []
    marks = _list(op.get("marks")) or _list(coax.get("marks"))
    if not marks:
        marks = next((_list(raw.get("marks")) for raw in _list(config.get("ops"))
                      if isinstance(raw, Mapping) and raw.get("markMaterial") == "tape" and raw.get("marks")), [])
    # The generator's default is one label at each end and one in the centre, per cable.
    marks = marks or [{"place": place} for place in ("A", "B", "middle")]
    groups: dict[tuple[str, Decimal], Decimal] = {}
    for mark in marks:
        place = mark.get("place") if isinstance(mark, Mapping) else None
        length = _decimal(lengths.get(place))
        if place not in COAX_PROTECTIVE_TUT_LENGTHS or length <= 0:
            raise ValueError("Не заданы место метки или длина защитной ТУТ")
        key = ("middle" if place == "middle" else "ends", length)
        groups[key] = groups.get(key, Decimal(0)) + (1 if mark.get("scope") == "assembly" else _coax_cables(config))
    return [{"place": place, "length": length, "units": units}
            for (place, length), units in sorted(groups.items())]


def _coax_tube_text(group: Mapping[str, Any], quantity: Decimal = Decimal(1)) -> str:
    place = "центральные" if group["place"] == "middle" else "концевые"
    return (f"{_format(group['units'] * quantity)} отрезков по {_format(group['length'])} мм ({place})")


def _coax_quantity_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """Recount cable work when replaying a saved multi-channel recipe, without multiplying connector kits."""
    cables = _coax_cables(config)
    if config.get("mode") != "coax" or not isinstance(config.get("ops"), list):
        return config
    coax = _coax(config)
    protection = (coax.get("markMaterial") == "tape" or _coax_serial_tube(coax)) and coax.get("markProtect")
    end_tut = any(isinstance(raw, Mapping) and raw.get("endTut") for raw in _list(config.get("ops")))
    if protection:
        # Replay old saved 30/60 mm values with the owner's per-place rule (label + 10 мм once the label length is
        # known). Manual assemblies keep their settings. End TUT beside the labels keeps its own length.
        coax = {**coax, "tutLengths": _coax_cover_lengths(coax)}
        if not end_tut:
            coax.pop("tutLength", None)
        config = {**config, "coax": coax}
    if cables <= 1 and not protection:
        return config
    sides = [side for key in ("sideA", "sideB") if isinstance(side := coax.get(key), Mapping) and side]
    operations = []
    for raw in _list(config.get("ops")):
        if not isinstance(raw, Mapping):
            operations.append(raw)
            continue
        op = dict(raw)
        kind = str(op.get("type") or "")
        end = _coax_end(op, config)
        if cables > 1 and (kind == "coaxCut" or (not end.get("kind") and kind in {
            "coaxStrip", "coaxPin", "coaxPinCrimp", "coaxSolderShield"
        }) or (end.get("kind") == "hfm" and (
            kind in {"coaxStrip", "coaxSupportCrimp", "coaxPin", "coaxPinCrimp", "coaxShield", "coaxInsSleeve"}
            or str(op.get("opKey") or "").startswith("coaxInsert")
        ))):
            op["units"] = int(cables)
        if cables > 1 and not end.get("kind") and kind in {"coaxInsSleeve", "coaxShield"}:
            # Generic recipes combine both ends in one sleeve operation; soldered shields have no sleeve.
            count = sum(coax_end_shield(side) not in {"пайка", "прижим"} for side in sides)
            if kind == "coaxInsSleeve":
                count += len(_list(op.get("clampSides")))
            op["units"] = int(cables) * count
        marks = _list(op.get("marks")) or _list(coax.get("marks"))
        if kind in {"coaxCutTut", "coaxInsTut", "coaxHeat"} and not op.get("side") and op.get("endTut"):
            op["units"] = len(sides) * int(cables)  # end TUT beside printed marks: one piece per connected end
        elif kind in {"coaxCutTut", "coaxInsTut", "coaxHeat"} and not op.get("side"):
            if protection and not op.get("markMaterial"):
                op["protective"] = True
            if (not any(side.get("kind") for side in sides) and coax.get("markMaterial") != "tape"
                    and not _coax_serial_tube(coax)):
                # Ordinary tubes go on connected ends, even if old label settings remain in the form.
                op["units"] = len(sides) * int(cables)
            elif marks:
                op["units"] = sum(1 if mark.get("scope") == "assembly" else int(cables)
                                  for mark in marks if isinstance(mark, Mapping))
            elif _coax_units(op) == 3:
                # Legacy default: three marking positions per cable. Other saved totals may come from the BOM.
                # Recount only the old default so replay preserves corrected and custom quantities.
                op["units"] = 3 * int(cables)
            if groups := _coax_protective_tubes(op, config):
                op["units"] = int(sum(group["units"] for group in groups))
        if _coax_units(op) != _coax_units(raw) and isinstance(op.get("label"), str):
            # Only the generated trailing multiplier, before an optional side suffix, is recounted («(Б)» — generator
            # rules 7, `endLetters`).
            op["label"] = re.sub(r"×\d+(?=\s*(?:\([АБВAB]\))?$)", f"×{_format(_coax_units(op))}", op["label"])
        operations.append(op)
    return {**config, "coax": {**coax, **({"cables": int(cables)} if cables > 1 else {})}, "ops": operations}


VSWR_SAMPLE_EVERY = 50


def vswr_control(raw: object) -> dict[str, Any] | None:
    """«Контроль КСВН» of the coax generator (owner 22.10: «1 из 50, всю партию или вообще не проверять»), from
    `build_config.coax.vswrControl`: {mode: "all" | "sample" | "none", every: N ≥ 2 for "sample", else None}. Not set
    or not readable — None: the assembly was built before the setting, its ETK reads as it did."""
    if not isinstance(raw, Mapping) or raw.get("mode") not in {"all", "sample", "none"}:
        return None
    if raw.get("passport") is True and raw["mode"] == "all":
        # «Паспорт по ВАЦ на каждое изделие» (владелец 27.11): сплошной контроль, паспорт по замеру каждого номера.
        return {"mode": "all", "every": None, "passport": True}
    if raw["mode"] != "sample":
        return {"mode": raw["mode"], "every": None}
    try:
        every = int(raw.get("every"))
    except (TypeError, ValueError):
        every = VSWR_SAMPLE_EVERY
    return {"mode": "sample", "every": every if every >= 2 else VSWR_SAMPLE_EVERY}


def vswr_in_sample(control: Mapping[str, Any] | None, position: int) -> bool:
    """Must unit `position` (1-based in the batch) be measured: sample 1 of N — the first and then every N-th
    ((position − 1) % N == 0); all or no setting — every unit; «none» — none."""
    mode = control.get("mode") if isinstance(control, Mapping) else None
    if mode == "none":
        return False
    if mode == "sample":
        return (position - 1) % int(control.get("every") or VSWR_SAMPLE_EVERY) == 0
    return True


# «Контроль ОТК» генератора (владелец 03.12.2026: «заказ на 500 шт. ... опционально делать проверку выборочно одной шт
# из всех или из 50, как я решу в генераторе, или вообще проверки не будет; и на основе этого выдавать паспорт на
# партию»). Партия — одно производственное задание (ПЗ): позиция изделия = его порядковый номер в задании (заводской k).
OTK_SAMPLE_EVERY = 50
OTK_MODES = frozenset({"all", "batch", "sample", "none"})


def otk_control_value(raw: object) -> dict[str, Any]:
    """`build_config.otkControl` → {mode: "all" | "batch" | "sample" | "none", every: N ≥ 2 for "sample", else None}.
    Not set or not readable — «каждое изделие» (`all`): the ETK reads as before the setting; a bad N — 50."""
    if not isinstance(raw, Mapping) or raw.get("mode") not in OTK_MODES:
        return {"mode": "all", "every": None}
    if raw["mode"] != "sample":
        return {"mode": raw["mode"], "every": None}
    try:
        every = int(raw.get("every"))
    except (TypeError, ValueError):
        every = OTK_SAMPLE_EVERY
    return {"mode": "sample", "every": every if every >= 2 else OTK_SAMPLE_EVERY}


def otk_control(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """«Контроль ОТК» of an ETK document (any generator mode): its `build_config.otkControl`, see `otk_control_value`."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    return otk_control_value(config.get("otkControl") if isinstance(config, Mapping) else None)


def otk_in_sample(control: Mapping[str, Any] | None, position: int) -> bool:
    """Is item `position` (1-based in the task = its factory k order) inspected by ОТК itself: all — every item; batch —
    the first only; sample 1 of N — the first of each N ((position − 1) % N == 0); none — no item."""
    mode = control.get("mode") if isinstance(control, Mapping) else "all"
    if mode == "none":
        return False
    if mode == "batch":
        return position == 1
    if mode == "sample":
        return (position - 1) % int(control.get("every") or OTK_SAMPLE_EVERY) == 0
    return True


def otk_control_text(control: Mapping[str, Any] | None) -> str:
    """«выборочно 1 из 50» / «1 шт. на партию» / «без проверки»; каждое изделие — пусто (ETK says nothing)."""
    mode = control.get("mode") if isinstance(control, Mapping) else "all"
    if mode == "sample":
        return f"выборочно 1 из {int(control.get('every') or OTK_SAMPLE_EVERY)}"
    return {"batch": "1 шт. на партию", "none": "без проверки"}.get(str(mode), "")


def measure_in_sample(vswr: Mapping[str, Any] | None, otk: Mapping[str, Any] | None, position: int,
                      escalated: bool = False) -> bool:
    """Is unit `position` measured on the VNA: «Контроль КСВН» says so (`vswr_in_sample`) and ОТК inspects it itself
    (`otk_in_sample`), the ETK says «без проверки» (that skips the ОТК checklist, never the VSWR the ETK requires —
    owner via the coordinator 03.12.2026) or the task is escalated to 100 % inspection."""
    mode = otk.get("mode") if isinstance(otk, Mapping) else "all"
    return vswr_in_sample(vswr, position) and (escalated or mode == "none" or otk_in_sample(otk, position))


def vswr_required(vswr: Mapping[str, Any] | None, otk: Mapping[str, Any] | None, position: int) -> bool:
    """Must unit `position` have its own passing VSWR measurement (or a «использовать как есть» decision) before any
    passport — of the item or of the batch (owner via the coordinator 03.12.2026): a coax assembly (`vswr` — its
    «Контроль КСВН», None for anything else) whose ETK measures this unit (`measure_in_sample` without escalation:
    units outside an ОТК sample follow the sample's result)."""
    return vswr is not None and measure_in_sample(vswr, otk, position)


def vswr_sample_count(control: Mapping[str, Any] | None, quantity: Decimal) -> Decimal:
    """Units of a batch of `quantity` the VSWR check measures: ceil(quantity / N) in sample mode, else the batch."""
    if isinstance(control, Mapping) and control.get("mode") == "sample":
        return (quantity / int(control.get("every") or VSWR_SAMPLE_EVERY)).to_integral_value(rounding="ROUND_CEILING")
    return quantity


def _coax_connector(config: Mapping[str, Any], side: str) -> str:
    end = _coax(config).get("sideB" if side == "B" else "sideA")
    end = end if isinstance(end, Mapping) else {}
    return str(end.get("article") or end.get("connName") or "").strip()


def _coax_end_name(config: Mapping[str, Any], side: str) -> str:
    """The connector of an end as the fitter reads it: «SMA-Male» by its type, else the article."""
    end = _coax(config).get("sideB" if side == "B" else "sideA")
    kind = coax_connector_kind(end)[0] if isinstance(end, Mapping) else ""
    return kind or _coax_connector(config, side)


def _coax_contact(config: Mapping[str, Any], side: str) -> str:
    end = _coax(config).get("sideB" if side == "B" else "sideA")
    pin_type = str(end.get("pinType") or "").lower() if isinstance(end, Mapping) else ""
    return "обжат" if "обжим" in pin_type else "припаян"


@dataclass
class _CoaxState:
    """The achieved state of a coax cable folded from the operations done: per side what is on it, side-free flags."""

    sides: dict[str, set[str]]
    flags: set[str]
    many: bool
    clamp_put_on: int
    named: dict[str, str]
    quad: set[str]   # HFM ends in the common plastic QUAD housing (opKey coaxBody…)
    metal: set[str]  # HFM ends with only the contacts in their metal bodies (opKey coaxInsert…), no QUAD yet
    stage: dict[str, str]  # per side, the last housing step: "insert" (contact in its body), "body" (outer housing)
    # A card with two ends worked on separately (`_two_sided`) only; empty otherwise — its names stay as they were:
    two: bool
    sided: dict[str, dict[str, bool]]  # sleeve / tube operation of one end → {side: several pieces}
    unsided: set[str]                  # `sides` keys done by an operation without a side (both caps at once)
    late: dict[str, str]               # a side stripped («strip») or pinned («pin») after the other one went further
    pending: set[str]                  # contact in its metal body, the plastic housing is a later operation


def _hfm(config: Mapping[str, Any], side: str) -> bool:
    return _coax_end({"side": side}, config).get("kind") == "hfm"


def _quad_noun(config: Mapping[str, Any]) -> str:
    channels = int(_coax_cables(config))
    return "Четырёхканальная кабельная сборка HFM" if channels == 4 else f"{channels}-канальная кабельная сборка HFM"


def _coax_state(config: Mapping[str, Any], done: Sequence[Mapping[str, Any]]) -> _CoaxState:
    sides: dict[str, set[str]] = {key: set() for key in ("strip", "support", "pin", "housing", "shield_solder", "cap_crimp", "cap_screw")}
    clamp_put_on = 0
    flags: set[str] = set()
    many = True
    quad: set[str] = set()
    metal: set[str] = set()
    stage: dict[str, str] = {}
    grouped = _coax_cables(config) > 1
    two = _two_sided(config)
    sided: dict[str, dict[str, bool]] = {}
    unsided: set[str] = set()
    late: dict[str, str] = {}
    for step in done:
        kind = str(step.get("type") or "")
        end = "B" if step.get("side") == "B" else "A"
        if two:
            level = {"coaxStrip": 1, "coaxPin": 2, "coaxPinCrimp": 2, "coaxHousing": 3}.get(kind, 0)
            other = "A" if end == "B" else "B"
            reached = 3 if other in sides["housing"] else 2 if other in sides["pin"] else 0
            if level:
                late.pop(end, None)
                if level < reached:
                    late[end] = "strip" if level == 1 else "pin"
            if not step.get("side"):
                unsided |= {"coaxCapCrimp": {"cap_crimp"}, "coaxCapScrew": {"cap_screw"}, "coaxSolderShield": {"shield_solder"}}.get(kind, set())
            elif (kind in {"coaxInsTut", "coaxInsSleeve", "coaxShield", "coaxHeat"} and not _printer_mark(step)
                  and not _list(step.get("clampSides"))):
                sided.setdefault(kind, {})[end] = _coax_units(step) > 1
                continue
        if kind == "coaxCut":
            sides["strip"] |= {side for side in ("A", "B") if side in _list(step.get("stripSides"))}
        elif kind == "coaxStrip":
            sides["strip"].add(end)
        elif kind == "coaxSupportCrimp":
            sides["support"].add(end)
        elif kind in ("coaxPin", "coaxPinCrimp"):
            sides["pin"].add(end)
        elif kind == "coaxHousing":
            sides["housing"].add(end)
            key = str(step.get("opKey") or "")
            stage[end] = "insert" if key.startswith("coaxInsert") else "body"
            if grouped and _hfm(config, end) and key.startswith("coaxBody"):
                quad.add(end)
                metal.discard(end)
            elif grouped and _hfm(config, end) and key.startswith("coaxInsert") and end not in quad:
                metal.add(end)
        elif kind == "coaxSolderShield":
            sides["shield_solder"].add(end)
        elif kind == "coaxCapCrimp":
            sides["cap_crimp"].add(end)
        elif kind == "coaxCapScrew":
            sides["cap_screw"].add(end)
        elif kind in {"coaxVswr", "coaxConnColor"}:
            flags.add(kind)
        elif kind == "coaxInsTut" and _printer_mark(step):
            flags.add("coaxLabel")
        elif kind in {"coaxInsTut", "coaxInsSleeve", "coaxShield", "coaxHeat"}:
            clamp = len(_list(step.get("clampSides"))) if kind == "coaxInsSleeve" else 0
            clamp_put_on += clamp
            if kind != "coaxInsSleeve" or _coax_units(step) > clamp:  # на прижимной стороне втулки нет — гайка, шайба, уплотнитель
                flags.add(kind)
            many = _coax_units(step) > 1
    named = {side: _coax_end_name(config, side) for side in ("A", "B")}
    for side in sides["housing"]:
        if named[side] and coax_end_shield(_coax_end({"side": side}, config)) == SHIELD_CLAMP:
            named[side] += " (прижим)"  # «с корпусом N-Male (прижим) на стороне А»
    due = {side for side in ("A", "B") if two and any(
        str(raw.get("opKey") or "").startswith("coaxBody") and raw.get("side") == side
        for raw in _list(config.get("ops")) if isinstance(raw, Mapping))}
    pending = {side for side in due & sides["housing"] if stage.get(side) == "insert"}
    return _CoaxState(sides, flags, many, clamp_put_on, named, quad, metal, stage, two, sided, unsided, late, pending)


def _coax_side_facts(state: _CoaxState, config: Mapping[str, Any]) -> list[str]:
    """What each end of a two-sided coax card carries beyond the head of its name, always with the end it is on
    («втулка экрана обжата (А)»): the ends that lag behind, the sleeves and the tubes put on one end at a time."""
    facts: list[str] = []
    housed = state.sides["housing"]
    for side in ("A", "B"):
        name, letter = state.named[side], _side_label({"side": side})
        if state.quad and side in housed - state.quad - state.metal - state.pending:
            facts.append("корпус разъёма" + (f" {name}" if name else "") + f" установлен ({letter})")
        elif side in state.pending and housed - state.pending and not (state.quad and side in state.metal):
            facts.append(("контакты в металлических корпусах" if side in state.metal else "контакт в металлическом корпусе")
                         + (f" {name}" if name else "") + f" ({letter})")
        elif state.late.get(side) == "pin":
            facts.append(f"центральный контакт {_coax_contact(config, side)} ({letter})")
        elif state.late.get(side) == "strip":
            facts.append(f"конец разделан ({letter})")
    return facts


def _coax_put_on_facts(state: _CoaxState) -> list[tuple[str, str, set[str]]]:
    """(what, its state, the ends) of the sleeves and tubes put on one end at a time: («втулка экрана», «обжата», {A})."""
    found = []
    for put, fixed, one, several, words in (
            ("coaxInsSleeve", "coaxShield", "втулка экрана", "втулки экрана", ("обжат", "не обжат")),
            ("coaxInsTut", "coaxHeat", "термоусадка", "термоусадка", ("усажен", "не усажен"))):
        done = state.sided.get(fixed, {})
        waiting = {side: many for side, many in state.sided.get(put, {}).items() if side not in done}
        for ends, form in ((done, words[0] + "{0}"), (waiting, "надет{0}, " + words[1] + "{0}")):
            if ends:
                plural = one != several and (len(ends) > 1 or any(ends.values()))
                found.append((several if plural else one, form.format("ы" if plural else "а"), set(ends)))
    return found


def _coax_result_name(op: Mapping[str, Any], config: Mapping[str, Any], done: Sequence[Mapping[str, Any]]) -> str:
    """What the fitter holds after a coax operation (generator tab «Коакс»; owner 19.10: «результат по-человечески»):
    the cable with its length and how its ends look now, then — after «;» — what is still to finish on it («ТУТ и
    втулки экрана надеты, не обжаты»). The state is folded from the operations done (`done`, `op` last), never a log
    of steps: stripped ends are not told once the contacts are on, the contacts once the housings are on.
    TUT pieces are a side product of their own."""
    operation_type = str(op.get("type") or "")
    coax = _coax(config)
    cable = str(coax.get("cableArt") or coax.get("cableName") or "").strip()
    tut = _coax_tut(op, coax)
    if operation_type == "coaxCutTut" and _printer_mark(op):
        what = "трубки" if op.get("markMaterial") == "tube" else "этикетки"
        return f"Напечатанные {what}: {int(_coax_units(op))} шт."
    if operation_type == "coaxCutTut":
        if groups := _coax_protective_tubes(op, config):
            return f"Трубка {tut or 'ТУТ'} нарезана: " + " + ".join(_coax_tube_text(group) for group in groups)
        count = int(_coax_units(op))
        length = _format(coax.get("tutLength"))
        return (f"Трубка {tut or 'ТУТ'} нарезана: {_count_text(count, 'отрезок', 'отрезка', 'отрезков')}"
                + (f" по {length} мм" if length != "0" else ""))
    state = _coax_state(config, done)
    sides, flags, many, clamp_put_on = state.sides, state.flags, state.many, state.clamp_put_on
    length = _format(coax.get("cableLength"))
    head = f"Кабель {cable or 'коаксиальный'}" + (f" {length} мм" if length != "0" else "")
    both = {"A", "B"}
    named = state.named
    if state.quad:
        # Четырёхканальная сборка HFM (аудит 23.11, C3): отдельные кабели с контактами в металлических корпусах
        # → одна сборка в корпусе QUAD. Своё имя, а не «Кабель … с корпусом» отдельного кабеля.
        quad = sorted(state.quad)
        where = (f"корпуса {named['A']} (А) и {named['B']} ({_end_b()})" if state.quad == both and all(named.values())
                 else "корпус" + (f" {named[quad[0]]}" if named[quad[0]] else "") + f" на стороне {_side_label({'side': quad[0]})}")
        head = f"{_quad_noun(config)}: {where}, кабели {cable or 'коаксиальные'}" + (f" {length} мм" if length != "0" else "")
        for side in sorted(state.metal):
            head += f", на стороне {_side_label({'side': side})} контакты в металлических корпусах"
    elif state.pending and sides["housing"] == state.pending:
        first = sorted(state.pending)[0]
        if state.pending == both:
            head += " с контактами в металлических корпусах" + (
                f" {named['A']} (А) и {named['B']} ({_end_b()})" if all(named.values()) else f" ({_letters(both)})")
        else:
            many_contacts = first in state.metal
            head += (" с контактами в металлических корпусах" if many_contacts else " с контактом в металлическом корпусе") + (
                f" {named[first]}" if named[first] else "") + f" на стороне {_letters({first})}"
    elif state.metal and sides["housing"] == state.metal:
        first = sorted(state.metal)[0]
        head += ((" с контактами в металлических корпусах" if state.metal == both else " с контактом в металлическом корпусе" + (f" {named[first]}" if named[first] else ""))
                 + (" на обоих концах" if state.metal == both else f" на стороне {_side_label({'side': first})}"))
    elif housed := sides["housing"] - state.pending:
        if housed == both and all(named.values()):
            head += f" с корпусами {named['A']} (А) и {named['B']} ({_end_b()})"
        elif housed == both:
            head += " с корпусами разъёмов " + (f"({_letters(both)})" if state.two else "на обоих концах")
        else:
            side = next(iter(housed))
            head += " с корпусом" + (f" {named[side]}" if named[side] else "") + f" на стороне {_side_label({'side': side})}"
    elif sides["pin"]:
        contacts = {_coax_contact(config, side) for side in sides["pin"]}
        many_pins, one_pin = {"припаян": ("припаянными", "припаянным"), "обжат": ("обжатыми", "обжатым")}.get(
            next(iter(contacts)) if len(contacts) == 1 else "", ("", ""))
        if sides["pin"] == both:
            head += " с " + (f"{many_pins} " if many_pins else "") + "центральными контактами" + (
                f" ({_letters(both)})" if state.two else "")
        else:
            head += " с " + (f"{one_pin} " if one_pin else "") + (
                f"центральным контактом на стороне {_side_label({'side': next(iter(sides['pin']))})}")
    elif sides["strip"]:
        if sides["strip"] == both:
            if all(named.values()):
                head += f", концы разделаны: А — под {named['A']}, {_end_b()} — под {named['B']}"
            else:
                head += f", концы А и {_end_b()} разделаны"
        else:
            side = next(iter(sides["strip"]))
            head += f", конец {_side_label({'side': side})} разделан" + (f" под {named[side]}" if named[side] else "")
    facts: list[str] = _coax_side_facts(state, config)
    if sides["support"]:
        ends = " и ".join(_side_label({"side": side}) for side in ("A", "B") if side in sides["support"])
        facts.append(f"опорные гильзы HFM обжаты ({ends})")

    def ends_of(key: str) -> str:
        return f" ({_letters(sides[key])})" if state.two and key not in state.unsided else ""

    if sides["shield_solder"]:
        facts.append(("экран припаян к корпусам" if sides["shield_solder"] == both else "экран припаян к корпусу") + ends_of("shield_solder"))
    if clamp_put_on and not sides["housing"]:
        facts.append("гайки, шайбы, уплотнители и зажимные кольца надеты" if clamp_put_on > 1 else "гайка, шайба, уплотнитель и зажимное кольцо надеты")
    for key, word in (("cap_crimp", "обжаты"), ("cap_screw", "завёрнуты")):
        if sides[key]:
            facts.append((f"крышки разъёмов {word}" if sides[key] == both else f"крышка разъёма {word[:-1]}а") + ends_of(key))
    facts.extend(f"{what} {how} ({_letters(ends)})" for what, how, ends in _coax_put_on_facts(state))
    tube_on, sleeve_on = "coaxInsTut" in flags, "coaxInsSleeve" in flags
    shrunk, crimped = "coaxHeat" in flags, "coaxShield" in flags
    if tube_on and sleeve_on and not shrunk and not crimped:
        facts.append("ТУТ и втулки экрана надеты, не обжаты" if many else "ТУТ и втулка экрана надеты, не обжата")
    else:
        if sleeve_on or crimped:
            facts.append(("втулки экрана обжаты" if many else "втулка экрана обжата") if crimped else
                         ("втулки экрана надеты, не обжаты" if many else "втулка экрана надета, не обжата"))
        if tube_on or shrunk:
            facts.append(("ТУТ усажены" if many else "ТУТ усажена") if shrunk else
                         ("ТУТ надеты, не усажены" if many else "ТУТ надета, не усажена"))
    if "coaxLabel" in flags:
        facts.append("этикетки наклеены на заданные места")
    if "coaxConnColor" in flags:
        color = coax.get("connColor") or {}
        facts.append(f"цветовая маркировка разъёмов: {color.get('color', '')} ({color.get('code', '')})")
    if "coaxVswr" in flags:
        control = vswr_control(coax.get("vswrControl"))
        facts.append(f"КСВН проверен выборочно (1 из {control['every']})" if control and control["mode"] == "sample"
                     else "КСВН проверен")
        if otk := otk_control_text(otk_control({"build_config": config})):
            facts.append(f"контроль ОТК: {otk}")
    return f"{head}; {', '.join(facts)}" if facts else head


# Structured output (ETK audit 23.11, A1/A2/C2/C3): the operation's product keeps its legacy row `name` for the readers
# that show it and gains `operation["output"]` = {title — a short noun of what is handed over, attrs — one fact per row,
# side-specific («Сторона А: разъём» → «FAKRA-Female (тип Z)»)}. A result split into rows of its own physical outputs
# (cut tubes, printed marks) carries `title` / `attrs` on each row instead. Additive keys only: stable keys, the route
# and the chain names are untouched; a reader without them shows `name` as before (ETK_OUTPUT_VERSION).
OUTPUT_TITLE = "title"
OUTPUT_ATTRS = "attrs"
OUTPUT_KEY = "output"
ETK_OUTPUT_VERSION = 1  # version of the `output` / row title-attrs contract above


def _attr(label: str, value: object) -> dict[str, str]:
    return {"label": label, "value": str(value or "").strip()}


def _output(title: str, attrs: Iterable[Mapping[str, str]] = ()) -> dict[str, Any]:
    return {OUTPUT_TITLE: title, OUTPUT_ATTRS: [dict(item) for item in attrs if item.get("value")]}


def _letters(sides: Iterable[str]) -> str:
    return " и ".join(_side_label({"side": side}) for side in ("A", "B") if side in set(sides))


def _coax_output(op: Mapping[str, Any], config: Mapping[str, Any], done: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """`_coax_result_name` as a short noun and one fact per row: the cable, its cut length (not the finished one),
    each side's state, the side-free states (sleeves, tubes, labels, colour, VSWR)."""
    operation_type = str(op.get("type") or "")
    coax = _coax(config)
    cable = str(coax.get("cableArt") or coax.get("cableName") or "").strip()
    tut = _coax_tut(op, coax)
    if operation_type == "coaxCutTut" and _printer_mark(op):
        tube = op.get("markMaterial") == "tube"
        return _output("Напечатанные трубки" if tube else "Напечатанные этикетки", [
            _attr("Материал", PRINTED_MARK_MATERIAL[op["markMaterial"]]),
            _attr("Трубок на изделие, шт." if tube else "Этикеток на изделие, шт.", _format(_coax_units(op)))])
    if operation_type == "coaxCutTut":
        groups = _coax_protective_tubes(op, config)
        length = _format(coax.get("tutLength"))
        return _output("Отрезки защитной трубки" if groups else "Отрезки трубки", [
            _attr("Материал", tut or "ТУТ"),
            *([] if groups else [_attr("Длина отрезка, мм", "" if length == "0" else length),
                                 _attr("Отрезков на изделие, шт.", _format(_coax_units(op)))]),
        ])
    state = _coax_state(config, done)
    sides, flags, many = state.sides, state.flags, state.many
    length = _format(coax.get("cableLength"))
    attrs = [_attr("Кабель", cable), _attr("Длина заготовки, мм", "" if length == "0" else length)]
    if state.quad:
        attrs.append(_attr("Каналов в сборке", _format(_coax_cables(config))))
    for side in ("A", "B"):
        prefix = f"Сторона {_side_label({'side': side})}"
        name = state.named[side]
        if side in sides["housing"]:
            attrs.append(_attr(f"{prefix}: разъём", name or "установлен"))
            attrs.append(_attr(f"{prefix}: корпус", "контакты в корпусе QUAD" if side in state.quad
                               else "контакт в металлическом корпусе" if state.stage.get(side) == "insert" else "установлен"))
        elif side in sides["pin"]:
            attrs.append(_attr(f"{prefix}: центральный контакт", _coax_contact(config, side)))
        elif side in sides["strip"]:
            attrs.append(_attr(f"{prefix}: конец", "разделан" + (f" под {name}" if name else "")))
        if side in sides["support"]:
            attrs.append(_attr(f"{prefix}: опорная гильза HFM", "обжата"))
        if side in sides["shield_solder"]:
            attrs.append(_attr(f"{prefix}: экран", "припаян к корпусу"))
        if side in sides["cap_crimp"]:
            attrs.append(_attr(f"{prefix}: крышка", "обжата"))
        if side in sides["cap_screw"]:
            attrs.append(_attr(f"{prefix}: крышка", "завёрнута"))
    if state.clamp_put_on and not sides["housing"]:
        attrs.append(_attr("Детали прижима", "надеты"))
    for what, how, ends in _coax_put_on_facts(state):
        attrs.extend(_attr(f"Сторона {_letters({side})}: {what}", how) for side in sorted(ends))
    if "coaxInsSleeve" in flags or "coaxShield" in flags:
        attrs.append(_attr("Втулки экрана" if many else "Втулка экрана",
                           ("обжаты" if many else "обжата") if "coaxShield" in flags else
                           ("надеты, не обжаты" if many else "надета, не обжата")))
    if "coaxInsTut" in flags or "coaxHeat" in flags:
        attrs.append(_attr("ТУТ", ("усажены" if many else "усажена") if "coaxHeat" in flags else
                           ("надеты, не усажены" if many else "надета, не усажена")))
    if "coaxLabel" in flags:
        attrs.append(_attr("Этикетки", "наклеены на заданные места"))
    if "coaxConnColor" in flags:
        color = coax.get("connColor") or {}
        attrs.append(_attr("Цветовая маркировка разъёмов", f"{color.get('color', '')} ({color.get('code', '')})"))
    if "coaxVswr" in flags:
        control = vswr_control(coax.get("vswrControl"))
        attrs.append(_attr("КСВН", f"проверен выборочно (1 из {control['every']})" if control and control["mode"] == "sample"
                           else "проверен"))
        if otk := otk_control_text(otk_control({"build_config": config})):
            attrs.append(_attr("Контроль ОТК", otk))
    assembled = {side for side in sides["housing"] if side in state.quad or state.stage.get(side) != "insert"}
    if state.quad:
        title = _quad_noun(config)
    elif assembled:
        title = f"Кабельная сборка с разъём{'ами' if len(assembled) == 2 else 'ом'} {_letters(assembled)}"
    elif sides["housing"]:
        title = f"Коаксиальная заготовка с контакт{'ами' if len(sides['housing']) == 2 else 'ом'} в корпусе, сторона {_letters(sides['housing'])}"
    elif sides["pin"]:
        title = f"Коаксиальная заготовка с контакт{'ами' if len(sides['pin']) == 2 else 'ом'} {_letters(sides['pin'])}"
    else:
        title = "Заготовка коаксиального кабеля"
    return _output(title, attrs)


_MARK_NOUNS = {"flag": "флажковые метки", "tag": "бирки", "ring": "маркировочные кольца", "heat": "маркировочные трубки",
               "pvc": "маркировочные трубки"}


def _mark_print(op: Mapping[str, Any]) -> bool:
    """Печать меток отдельно от монтажа («Сложная сборка», insMark с markPhase print): её выход — напечатанные метки,
    россыпью, а не провода или жгут с нанесённой маркировкой (аудит 23.11, C2)."""
    return op.get("type") == "insMark" and op.get("markPhase") == "print"


def _printed_marks_noun(op: Mapping[str, Any]) -> str:
    kinds = {mark_kind(str(item.get("name") or item.get("art") or "")) for item in _mark_items(op)}
    nouns = {_MARK_NOUNS.get(kind, "метки") for kind in kinds} or {"метки"}
    return "Напечатанные " + (next(iter(nouns)) if len(nouns) == 1 else "метки")


def _printed_mark_rows(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Выход печати меток: строка на надпись, на партию; надпись, материал и назначение — отдельными значениями."""
    quantity = _part_quantity(config)
    rows = []
    for item in _mark_items(op):
        text = str(item.get("text") or "").strip()
        target = str(item.get("target") or "").strip()
        per_item = _number(item.get("qty"), Decimal(1))
        rows.append({**_row(f"«{text}»" if text else target or "Метка", _format(per_item * quantity)), **_output(
            "Напечатанная метка", [_attr("Надпись", text), _attr("Материал", item.get("name") or item.get("art")),
                                   _attr("Назначение", target), _attr("На изделие, шт.", _format(per_item))])})
    return rows


def _tube_rows(material: str, pieces: Sequence[tuple[Decimal, Decimal, str]], quantity: Decimal, title: str) -> list[dict[str, Any]]:
    """Нарезанные трубки строкой на длину (аудит 23.11, A2): «ТУТ 4/2мм, прозрачная — 35 мм», на партию; материал,
    длина, назначение и число на изделие — отдельными значениями. `pieces` — (длина мм, штук на изделие, назначение)."""
    return [{**_row(f"{material} — {_format(length)} мм" + (f" ({place})" if place else ""), _format(count * quantity)),
             **_output(title, [_attr("Материал", material), _attr("Длина отрезка, мм", _format(length)),
                               _attr("Назначение", place), _attr("На изделие, шт.", _format(count))])}
            for length, count, place in pieces]


def _harness_title(op: Mapping[str, Any], config: Mapping[str, Any], has_previous: bool) -> tuple[str, list[dict[str, str]]] | None:
    """The short noun (and its own facts) of the part an operation of a wire chain starts anew — the same cases in
    which `_harness_step` starts a new `base`; None — the operation changes the state of the part it was given."""
    operation_type = str(op.get("type") or "")
    kind = _kind(op)
    endpoint = _endpoint(op)
    if _tail_lug_crimp(op):
        return None
    if kind == "prs":
        sources = list(dict.fromkeys(str(item) for item in op.get("wireSources") or [] if item))
        if op.get("side") == "B" and has_previous and len(sources) <= 1:
            return None
        return "Провода с терминалами", [_attr("Терминал", _terminal(op)), _attr("Место", _location(op, config))]
    if kind in {"ins", "sdr"}:
        label = str(endpoint.get("label") or endpoint.get("connName") or "")
        title = f"Ветвь {label}" if config.get("bigAssembly") and label else f"Кабельная сборка с разъёмом {_side_label(op)}"
        return title, [_attr("Разъём", endpoint.get("connArt") or endpoint.get("connName")),
                       _attr("Контакты", "установлены в разъём" if kind == "ins" else "провода припаяны к разъёму")]
    if operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"}:
        return "Отрезки проводов", []
    if _mark_tube(op) and operation_type == "cutTut":
        if _kd_print(op):
            return "Напечатанные маркировочные трубки", []
        if _is_tape_mark(op):
            return "Напечатанная маркировка", [_attr("Материал", f"Лента {_format((_mark_media(op) or {}).get('sizeMm'))} мм")]
        return ("Напечатанные маркировочные трубки" if _wire_marks(op) else "Отрезки маркировочной трубки"), []
    if _mark_cover(op) and operation_type == "cutTut":
        return "Отрезки прозрачной трубки", [_attr("Материал", _cover_name(op))]
    if _braid_cut(op):
        return f"Отрезки {SLEEVE_WORDS[_sleeve_kind(op)][1]}", [_attr("Материал", op.get("tutArt") or op.get("tutName"))]
    if operation_type == "cutTut":
        return "Отрезки трубки", [_attr("Материал", op.get("tutArt") or op.get("tutName"))]
    if operation_type == "stripCable" and not has_previous:
        return "Заготовки с разделанными концами", []
    return None


def _harness_output(config: Mapping[str, Any], done: Sequence[Mapping[str, Any]], seed: str = "") -> dict[str, Any] | None:
    """`_result_name` of a wire chain as a short noun plus its facts, one «Состояние» row each; None — no operation of
    the chain names the part (a hand-made seed): the legacy name stays the only one."""
    base: str | None = seed or None
    facts: list[tuple[str, Any]] = []
    title, attrs = seed, []
    for step in done:
        started = _harness_title(step, config, bool(base) or bool(facts))
        base, facts = _harness_step(step, config, base, facts)
        if started is not None:
            title, attrs = started
    if done and _mark_print(done[-1]):
        return _output(_printed_marks_noun(done[-1]))
    if not title:
        return None
    return _output(title, [*attrs, *(_attr("Состояние", text) for text in _fact_texts(facts))])


def _chain_output(op: Mapping[str, Any], config: Mapping[str, Any], done: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if config.get("mode") == "rework":
        return None
    if str(op.get("type") or "").startswith("coax"):
        return _coax_output(op, config, done)
    return _harness_output(config, done)


def _with_output(operation: dict[str, Any], name: str, output: Mapping[str, Any] | None, title: str = "") -> None:
    """The structured output of the operation's product — only when its result is that one product row `name`."""
    rows = [row for row in operation["result"] if isinstance(row, Mapping)]
    if output and rows and all(row.get("name") == name and OUTPUT_TITLE not in row for row in rows):
        operation[OUTPUT_KEY] = {**deepcopy(dict(output)), **({OUTPUT_TITLE: title} if title else {})}


def _group_cut_components(wires: Sequence[Mapping[str, Any]], quantity: Decimal) -> list[dict[str, str]]:
    grouped: dict[str, dict[str, Any]] = {}
    for wire in wires:
        key = str(wire.get("art") or wire.get("name") or "").strip()
        row = grouped.setdefault(key, {"art": key, "name": str(wire.get("name") or ""), "meters": Decimal(0)})
        row["meters"] += _number(wire.get("qty"), Decimal(1)) * _decimal(wire.get("length")) * quantity / 1000
    return [{"art": row["art"], "name": row["name"], "norm": _format(row["meters"]), "unit": "М."} for row in grouped.values()]


def _mark_items(op: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [item for item in op.get("marks") or [] if isinstance(item, Mapping)]


def _kd_marks(marks: Sequence[Mapping[str, Any]]) -> bool:
    """Метки по КД (генератор, «Маркировка по КД»): у строки есть надпись или что маркируем. Старая конфигурация —
    бирки из состава (art/name/qty) — собирается как раньше."""
    return any(str(item.get("text") or "").strip() or str(item.get("target") or "").strip() for item in marks)


def _mark_materials(marks: Sequence[Mapping[str, Any]], quantity: Decimal) -> list[dict[str, str]]:
    """Комплектующие маркировки: материал меток, сложенный по артикулу, на партию; метка без материала — без строки."""
    grouped: dict[str, dict[str, Any]] = {}
    for item in marks:
        art = str(item.get("art") or item.get("name") or "").strip()
        if not art:
            continue
        row = grouped.setdefault(art, {"art": art, "name": str(item.get("name") or ""), "count": Decimal(0)})
        row["count"] += _number(item.get("qty"), Decimal(1))
    return [{"art": row["art"], "name": row["name"], "norm": _format(row["count"] * quantity), "unit": "Шт."} for row in grouped.values()]


_PLACE_KD = re.compile(r"по КД", re.IGNORECASE)


def _mark_place(item: Mapping[str, Any]) -> str:
    """Where the mark goes, as the generator wrote it («по КД», «от конца, мм по КД» in cards built before 12.12): the sheet
    says «по чертежу»."""
    return _PLACE_KD.sub("по чертежу", str(item.get("place") or "").strip())


def _mark_rows(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Метки по КД для ЭТК: что маркируем, надпись, материал, где, сколько на изделие и на партию."""
    quantity = _part_quantity(config)
    return [{
        "target": str(item.get("target") or "").strip(), "text": str(item.get("text") or "").strip(),
        # A mark bound to a kit row (generator 10.12) names the reference tube in `material`; the kit row stays in name/art.
        "material": str(item.get("material") or item.get("name") or item.get("art") or "").strip(), "place": _mark_place(item),
        "qty": _format(_number(item.get("qty"), Decimal(1))), "batch": _format(_number(item.get("qty"), Decimal(1)) * quantity),
        **({"length": _format(length)} if (length := mark_length(item)) else {}),
    } for item in _mark_items(op) if str(item.get("text") or "").strip() or str(item.get("target") or "").strip()]


_MARK_SERIAL_TOKEN = re.compile(r"\{№(?::[1-6])?\}")


def _coax_mark_rows(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Expose the complete label output once, at printing; installation reuses the same physical labels."""
    material = PRINTED_MARK_MATERIAL[op["markMaterial"]] if _printer_mark(op) else "Термотрубка"
    return [{
        "target": "Кабель", "text": str(mark.get("text") or ""), "material": material,
        "place": "середина кабеля" if mark.get("place") == "middle" else "у разъёма " + (
            "А" if mark.get("place") == "A" else _end_b()),
        "qty": _format(1 if mark.get("scope") == "assembly" else _coax_cables(config)),
        "batch": _format(_part_quantity(config) * (1 if mark.get("scope") == "assembly" else _coax_cables(config))),
    } for mark in _mark_items(op)]


# ── 389К.3 (T2, 17.12.2026): new operation shapes of the generator. Each one is gated on its own new field, so an operation
# without it builds exactly as before (contract and consumers: docs/architecture/techcards.md). ──
GROUP_TYPES = frozenset({"solderConn", "insTerm", "prsTerm", "insHousing"})
MATERIAL_TYPES = {"lace": "нить", "pot": "компаунд"}
_UNITS = {"м": "М.", "м.": "М.", "m": "М.", "шт": "Шт.", "шт.": "Шт.", "pcs": "Шт."}


SHEET_RULES = 5  # genRules, с которых листы G5: фаза меток, другой конец «× N», бандаж с концом трубки


def _sheet_rules(config: Mapping[str, Any]) -> bool:
    """The card was built by generator rules 5 or later (`build_config.genRules`); older cards keep their sheets."""
    try:
        return int(config.get("genRules") or 0) >= SHEET_RULES
    except (TypeError, ValueError):
        return False


def _group_ids(op: Mapping[str, Any]) -> list[str]:
    """The ends of an operation «× N» (`epIds`, ≥ 2 distinct ids); [] — an ordinary operation on one end."""
    if op.get("type") not in GROUP_TYPES:
        return []
    ids = list(dict.fromkeys(text for item in _list(op.get("epIds")) if (text := str(item or "").strip())))
    return ids if len(ids) >= 2 else []


def _group_rows(op: Mapping[str, Any]) -> list[dict[str, str]]:
    """`groupEnds` as sent: one row per wire end — end id, designation, wire, contact."""
    return [{key: str(item.get(key) or "").strip() for key in ("epId", "label", "wire", "pin", "other")}
            for item in _list(op.get("groupEnds")) if isinstance(item, Mapping)]


POT_NO_GRADE = "марка — по чертежу, не задана"


def _pot_grade(name: str) -> str:
    """The compound's grade as the sheet names it: a kit row that only says «Компаунд» names no grade — ""."""
    return "" if re.fullmatch(r"\s*компаунд\s*", name or "", flags=re.IGNORECASE) else name


def _pot_rows(op: Mapping[str, Any]) -> list[dict[str, str]]:
    """The potted ends of a `pot` (`groupEnds`, G3): end id, designation, wire, contact; none — []."""
    return _group_rows(op) if op.get("type") == "pot" else []


def _group_ends(op: Mapping[str, Any]) -> list[dict[str, str]]:
    """The table of a grouped operation on the sheet: designation, wire, contact and, when the generator names it (rules 5),
    the other end of the wire («X7:3»)."""
    rows = _group_rows(op)
    keys = ("label", "wire", "pin", "other") if any(row["other"] for row in rows) else ("label", "wire", "pin")
    return [{key: row[key] for key in keys} for row in rows]


def _group_problems(op: Mapping[str, Any]) -> list[str]:
    """What makes the ends table of a group unusable: other end ids than `epIds`, rows without designation, wire or
    contact."""
    ids, rows = _group_ids(op), _group_rows(op)
    if not ids or not rows:
        return []
    problems = []
    listed = set(dict.fromkeys(row["epId"] for row in rows))
    if listed != set(ids):
        extra = sorted(listed - set(ids))
        missing = [item for item in ids if item not in listed]
        problems.append("концы таблицы не совпадают с концами операции"
                        + (f": нет строк у {', '.join(missing)}" if missing else "")
                        + (f"; лишние {', '.join(extra or ['без id'])}" if extra else ""))
    empty = sum(1 for row in rows if not (row["label"] and row["wire"] and row["pin"]))
    if empty:
        problems.append(f"строк без обозначения, провода или контакта — {empty}")
    problems.extend(_other_unclear(op))
    return problems


def _other_unclear(op: Mapping[str, Any]) -> list[str]:
    """The generator could not tell the other end of some wires (one cup for several wires that do not match the links, a
    contact that is not a number): the cell is empty and this says why — the sheet never guesses."""
    try:
        count = int(op.get("otherUnclear") or 0)
    except (TypeError, ValueError):
        return []
    return [f"у {count} проводов другой конец не определён (общая чашка или связь неоднозначна) — проверьте соединения в генераторе"] if count > 0 else []


def _pin_numbers(text: str) -> set[int]:
    return {int(item) for item in re.findall(r"\d+", text)}


def _group_end_counts(op: Mapping[str, Any], wires: int) -> list[tuple[int, set[int] | None]] | None:
    """(wires, cavities holding two or more of them) of every end of a group, for counting terminals per end: from its own
    rows of `groupEnds`;
    without a usable table — the wires split evenly when they split; else None (the operation as one end, with a
    warning). Never an average."""
    ids = _group_ids(op)
    if not ids:
        return None
    rows = _group_rows(op)
    if rows and not _group_problems(op):
        own = {end: [row for row in rows if row["epId"] == end] for end in ids}
        shared = {end: Counter(pin for row in own[end] for pin in _pin_numbers(row["pin"])) for end in ids}
        return [(len(own[end]), {pin for pin, wires in shared[end].items() if wires >= 2}) for end in ids]
    if wires % len(ids) == 0:
        return [(wires // len(ids), None)] * len(ids)
    return None


def _unit(value: object) -> str:
    """The kit row's unit as the ETK writes it: «м» → «М.», «шт» → «Шт.», another — as given, none — empty."""
    text = str(value or "").strip()
    return _UNITS.get(text.casefold(), text)


def _housing_count(op: Mapping[str, Any]) -> Decimal:
    """How many housings an `insHousing` puts together: the grouped ends, else `units`, else one."""
    ids = _group_ids(op)
    return Decimal(len(ids)) if ids else _number(op.get("units"), Decimal(1))


def _housing_parts(op: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(parts with article and quantity per housing, names of the parts that lack either)."""
    good, bad = [], []
    for item in _list(op.get("housingParts")) if op.get("type") == "insHousing" else []:
        if not isinstance(item, Mapping):
            continue
        art = str(item.get("art") or "").strip()
        quantity = _decimal(item.get("qty"))
        if art and quantity > 0:
            good.append({"art": art, "name": str(item.get("name") or "").strip(), "qty": quantity, "unit": _unit(item.get("unit"))})
        else:
            bad.append(art or str(item.get("name") or "").strip() or "—")
    return good, bad


def _op_material(op: Mapping[str, Any]) -> dict[str, Any] | None:
    """The kit row a `lace` / `pot` consumes (`material`: art, name, qty for this operation per product, unit)."""
    material = op.get("material") if op.get("type") in MATERIAL_TYPES else None
    if not isinstance(material, Mapping):
        return None
    art = str(material.get("art") or "").strip()
    quantity = _decimal(material.get("qty"))
    if not art or quantity <= 0:
        return None
    return {"art": art, "name": str(material.get("name") or "").strip(), "qty": quantity, "unit": _unit(material.get("unit"))}


def _places(op: Mapping[str, Any]) -> Decimal:
    return _decimal(op.get("places"))


def _lace_cover(op: Mapping[str, Any]) -> dict[str, str] | None:
    """The shrink tube the drawing lays over each bandage (`cover` of a `lace`: art / name, `lengthMm` per place, G1 17.12);
    None — no tube: the sheet says nothing about one."""
    cover = op.get("cover") if op.get("type") == "lace" else None
    if not isinstance(cover, Mapping):
        return None
    name = str(cover.get("name") or cover.get("art") or "").strip()
    if not name:
        return None
    length = _decimal(cover.get("lengthMm"))
    return {"name": name, "lengthMm": _format(length) if length > 0 else ""}


# A document warning no acceptance covers (coordinator, 17.12, G4): the ETK is not issued until it is fixed.
NOT_ACCEPTABLE = "принятием не снимается"


def _shield_bundle(op: Mapping[str, Any]) -> dict[str, str] | None:
    """Screen braids gathered to solder cups (`shieldBundle` of a `solderConn`): contacts as text, the drawing's method
    ("" — not chosen)."""
    value = op.get("shieldBundle") if op.get("type") == "solderConn" else None
    if not isinstance(value, Mapping):
        return None
    contacts = value.get("contacts")
    listed = ", ".join(str(item).strip() for item in contacts if str(item).strip()) if isinstance(contacts, list) \
        else str(contacts or "").strip()
    method = " ".join(str(value.get("method") or "").split())
    return {"contacts": listed, "method": "" if method.casefold() == NOT_SET else method}


def _shape_fields(op: Mapping[str, Any]) -> dict[str, Any]:
    """The sheet data of the new shapes (`fields`): the ends table, the bandage, the potting, the braids."""
    fields: dict[str, Any] = {}
    if _group_ids(op):
        fields["groupEnds"] = _group_ends(op)
    material = _op_material(op)
    name = (material["name"] or material["art"]) if material else ""
    if op.get("type") == "lace":
        fields["lace"] = {"places": int(_places(op)), "end": str(op.get("end") or "").strip(),
                          "distanceMm": _format(op.get("distanceMm")) if _decimal(op.get("distanceMm")) > 0 else "",
                          "material": name}
        if op.get("laceNoDistance") is True and not fields["lace"]["distanceMm"]:
            fields["lace"]["distanceText"] = "нет в карте"  # правила 5: расстояния нет в карте — лист не ссылается на чертёж
        if (cover := _lace_cover(op)) is not None:
            fields["lace"]["cover"] = cover
    if op.get("type") == "pot":
        fields["pot"] = {"places": int(_places(op)), "material": _pot_grade(name)}
        # Залитые концы (G3, 17.12): та же таблица концов, что у «× N» — обозначение, провод, контакт.
        if _pot_rows(op):
            fields["groupEnds"] = _group_ends(op)
    if (bundle := _shield_bundle(op)) is not None:
        fields["shieldBundle"] = bundle
    if gap := _trunk_gap(op):
        fields["trunkGap"] = gap  # правила 5: отступы торцов трубки на ствол от разъёмов сторон А и В — лист и рисунок называют их
    return fields


# «в одной чашке — не более трёх проводов» of a solder-cup card: the exact wording (with its reference) gets the braids'
# exception; any other wording of the same limit — a warning, the line is added before the checks.
_THREE_WIRES = re.compile(r"в одной чашке\s*[—–-]\s*не более трёх проводов")
_THREE_WIRES_ANY = re.compile(r"не\s+более\s+(?:тр[её]х|3)(?:-х)?\s+провод", re.IGNORECASE)
_THREE_WIRES_DEFECT = re.compile(r"более\s+(?:тр[её]х|3)(?:-х)?\s+провод", re.IGNORECASE)


def _shield_reworded(card: Mapping[str, Any] | None) -> bool:
    """The card limits the wires per cup in words the builder does not know (re-worded template)."""
    texts = [str(step.get("text") or "") for step in (card or {}).get("steps") or [] if isinstance(step, Mapping)]
    return not any(_THREE_WIRES.search(text) for text in texts) and any(_THREE_WIRES_ANY.search(text) for text in texts)


def _shape_warnings(op: Mapping[str, Any], config: Mapping[str, Any], position: int, code: str,
                    card: Mapping[str, Any] | None = None) -> list[str]:
    """What a new shape lacks. Document warnings: the ETK is not issued while they are neither fixed nor accepted."""
    shown = code.strip() or str(op.get("type") or "")
    head = f"Операция {position} ({shown})"
    warnings: list[str] = []
    if ids := _group_ids(op):
        count = len(ids)
        if not _group_rows(op):
            warnings.append(f"{head}: «× {count}» без таблицы концов (обозначение, провод, контакт) — пересохраните вход генератора")
        warnings.extend(f"{head}: «× {count}» — {problem}" for problem in _group_problems(op))
        units = op.get("units")
        if units not in (None, "") and _decimal(units) != count:
            warnings.append(f"{head}: «× {count}» — концов {count}, а указано {_format(units)}; считается {count}")
        wires = sum((_number(wire.get("qty"), Decimal(1)) for wire in _wires(op, config)), Decimal(0))
        if _kind(op) and wires < count:
            warnings.append(f"{head}: «× {count}» — проводов {_format(wires)} меньше концов {count}; проверьте провода группы")
        if _kind(op) == "prs" and _group_end_counts(op, int(wires)) is None:
            warnings.append(f"{head}: «× {count}» — провода не делятся по концам поровну, а таблицы концов нет; "
                            "терминалы посчитаны на всю группу — задайте таблицу концов")
    good, bad = _housing_parts(op)
    if bad:
        warnings.append(f"{head}: деталь корпуса без артикула или количества не выдаётся — {', '.join(bad)}")
    material = _op_material(op)
    no_unit = [part["art"] for part in good if not part["unit"]] + ([material["art"]] if material and not material["unit"] else [])
    if no_unit:
        warnings.append(f"{head}: у строки состава нет единицы — {', '.join(no_unit)}; укажите единицу в составе")
    if op.get("type") in MATERIAL_TYPES:
        if material is None:
            warnings.append(f"{head}: {MATERIAL_TYPES[str(op['type'])]} из состава не задан(а) — нет артикула или количества")
        if _places(op) < 1:
            warnings.append(f"{head}: число мест не задано")
    if op.get("type") == "pot" and material is not None and not _pot_grade(material["name"] or material["art"]):
        warnings.append(f"{head}: в составе не задана марка компаунда («{material['art']}») — укажите марку по чертежу в составе")
    if op.get("type") == "pot" and (rows := _pot_rows(op)):
        ends = len(dict.fromkeys(row["epId"] or row["label"] for row in rows))
        if _places(op) >= 1 and ends != int(_places(op)):
            warnings.append(f"{head}: мест {_format(_places(op))}, а залитых концов в таблице {ends} — проверьте места заливки")
        if any(not (row["label"] and row["wire"]) for row in rows):
            warnings.append(f"{head}: в таблице залитых концов строка без обозначения или провода")
        warnings.extend(f"{head}: {problem}" for problem in _other_unclear(op))
    if (bundle := _shield_bundle(op)) is not None:
        if not bundle["method"]:
            warnings.append(f"{head}: способ присоединения оплёток экранов к контактам {bundle['contacts'] or NOT_SET} не задан — "
                            f"выберите его по чертежу; ЭТК не выпускается, пока способ не задан ({NOT_ACCEPTABLE})")
        if _shield_reworded(card):
            warnings.append(f"{head}: карта ограничивает число проводов в чашке своими словами — у контактов "
                            f"{bundle['contacts'] or NOT_SET} (оплётки экранов) действует способ по чертежу; исправьте шаг карты")
    return warnings


def _numbered(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**step, "number": str(index)} for index, step in enumerate(steps, start=1)]


_PIECES_TAIL = re.compile(r"(\s+[—–-]\s+)\d+(?:[.,]\d+)?(\s*шт\.?)\s*$")


def _with_pieces(item: str, pieces: Decimal) -> str:
    """«ТУТ 18/6 — 3 шт» with another count of pieces («— 2 шт»); an item without a count gets one."""
    text = item.strip()
    if _PIECES_TAIL.search(text):
        return _PIECES_TAIL.sub(lambda match: f"{match.group(1)}{_format(pieces)}{match.group(2)}", text)
    return f"{text} — {_format(pieces)} шт"


def _cover_match(op: Mapping[str, Any]) -> Callable[[str], bool]:
    """Whether a scheme edge item («ТУТ 18/6 — 2 шт» → «ТУТ 18/6», the generator's short name) names the bandage's cover
    tube: the tube's article or name starts with it."""
    cover = op.get("cover") if isinstance(op.get("cover"), Mapping) else {}
    names = [str(cover.get(key) or "").strip().casefold() for key in ("art", "name")]
    names = [name for name in names if name]

    def match(text: str) -> bool:
        short = re.split(r"\s+[—–-]\s+\d", text.strip())[0].strip().casefold()
        return bool(short) and any(name.startswith(short) for name in names)
    return match


_SHRINK_NAMED = re.compile(r"\s*(?:тут|ттк|трубк)", re.IGNORECASE)


def _lace_cover_steps(steps: list[dict[str, Any]], cover: Mapping[str, str], places: int) -> list[dict[str, Any]]:
    """The cover tube of a bandage, by the operation's field (the INS_LACE card says nothing about one): put the pieces on
    before the bandage, slide one over each bandage after tying it, shrink it here and check it. The shrinking is part of
    this sheet: the shop's shrink cards (HEAT_TYT_short…) speak of a soldered joint and its overlap, not of a bandage."""
    tube = cover["name"] if _SHRINK_NAMED.match(cover["name"]) else f"ТУТ {cover['name']}"
    piece = tube + (f" L {cover['lengthMm']} мм" if cover["lengthMm"] else " (длина — по чертежу)")
    count = f"{places} шт" if places else "по числу мест"
    put_on = {"number": "", "kind": "Операция", "tolerance": "",
              "text": f"Надеть на жгут отрезки {piece} — {count}, по одному на место бандажа, и отодвинуть их от мест бандажа."}
    slide = {"number": "", "kind": "Операция", "tolerance": "",
             "text": f"Надвинуть отрезок {tube} на каждый бандаж: бандаж — посередине отрезка."}
    shrink = {"number": "", "kind": "Операция", "tolerance": "по документации изготовителя трубки",
              "text": "Усадить отрезки термовоздушной станцией (феном) через рефлектор: температура и расход воздуха — по "
                      "документации изготовителя трубки, от середины к торцам, без местного перегрева; нитки и трубку под "
                      "ТУТ не прожигать."}
    check = {"number": "", "kind": "Контроль", "tolerance": "по чертежу",
             "text": f"Проверить на каждом бандаже отрезок {piece}: бандаж под ним посередине, трубка усажена, плотно облегает "
                     "бандаж и жгут, без складок, пузырей и прожогов."}
    at = next((index for index, step in enumerate(steps) if step.get("kind") == "Контроль"), len(steps))
    return _numbered([*steps[:1], put_on, *steps[1:at], slide, shrink, *steps[at:], check])


LACE_SHRINK_TOOL = "Станция паяльная термовоздушная (фен) — для усадки ТУТ поверх бандажа"


def _lace_cover_tooling(card: dict[str, Any]) -> None:
    """A bandage with a cover tube is shrunk on this sheet: the hot-air station joins the equipment (once)."""
    tooling = list(card.get("tooling") or [])
    if any(re.search(r"термовоздушн|фен\b", str(tool.get("name") or ""), re.IGNORECASE) for tool in tooling):
        return
    number = sum(1 for tool in tooling if tool.get("section") == "Оборудование") + 1
    tooling.append({"section": "Оборудование", "number": str(number), "name": LACE_SHRINK_TOOL, "inventory_number": "",
                    "program": "", "parameters": "", "norm": "", "unit": ""})
    card["tooling"] = tooling


def _housing_on(op: Mapping[str, Any]) -> list[dict[str, str]]:
    """Housing parts put on the cable before soldering (`housingOn` of «Надеть детали корпуса», generator rules 3): the
    part's article and the end it waits on. [] — the operation names none (older cards)."""
    if op.get("type") != "insTut":
        return []
    return [{"art": str(item.get("art") or "").strip(), "end": str(item.get("end") or "").strip()}
            for item in _list(op.get("housingOn")) if isinstance(item, Mapping) and str(item.get("art") or "").strip()]


def _housing_only(op: Mapping[str, Any]) -> bool:
    """«Надеть детали корпуса» without any tube: the card's tube text and its short-sleeve norm do not apply."""
    return bool(_housing_on(op)) and not _decimal(op.get("tutCount")) and not op.get("shrinkMaterials") and not op.get("tutArt")


def _housing_steps(steps: list[dict[str, Any]], op: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Put-on of housing parts: which part, how many, on which end, which way round, moved clear of the soldering zone,
    and the check of the same. With tubes in the same operation the tube steps stay and these lines join before checks."""
    parts = _housing_on(op)
    counts: dict[tuple[str, str], int] = {}
    for part in parts:
        counts[(part["art"], part["end"])] = counts.get((part["art"], part["end"]), 0) + 1
    listed = "; ".join(f"{art} — {count} шт. на конец {end or NOT_SET}" for (art, end), count in counts.items())
    lines = [
        f"Надеть на кабель до пайки детали корпуса из комплекта операции: {listed}.",
        "Каждую деталь надеть стороной, обращённой к разъёму, к своему концу кабеля — ориентация по чертежу разъёма.",
        "Сдвинуть детали от концов за зону разделки и пайки, чтобы они не мешали пайке и не нагревались.",
    ]
    check = {"number": "", "kind": "Контроль",
             "text": f"Детали корпуса надеты все ({len(parts)} шт.), каждая на свой конец, обращена к разъёму, вне зоны пайки",
             "tolerance": "по чертежу разъёма"}
    own = [{"number": "", "kind": "Операция", "text": text, "tolerance": ""} for text in lines]
    if _housing_only(op):
        return _numbered([*own, check])
    at = next((index for index, step in enumerate(steps) if step.get("kind") == "Контроль"), len(steps))
    return _numbered([*steps[:at], *own, *steps[at:], check])


# Разъёмный кожух (две половины вокруг распаянного разъёма; генератор, правила 3 — `hoodSplit`): карта D-Sub / DH / СНП
# написана для деталей, надеваемых до пайки; её строки об этом заменяются, экран при оплётках на контакты — не на зажим.
_HOOD_ON_CHECK = re.compile(r"^Проверить, что детали кожуха[^.]*надеты на кабель до заделки контактов\.?$")
_HOOD_ASSEMBLE = re.compile(r"^Собрать кожух:\s*")
_HOOD_SCREEN = re.compile(r"^Подключить экран кабеля к зажиму кожуха[^.]*\.?$")
_HOOD_PLAIN_CLAMP = re.compile(r"установить кабельный зажим \(разгрузку натяжения\) на оболочку кабеля")
_HOOD_PLAIN_CHECK = re.compile(r"экран подключён, кожух собран")
_HOOD_PUT_ON_SOLDER = re.compile(r"\s+и детали кожуха, надеваемые на кабель")
_HOOD_ON_DEFECT = re.compile(r"4\.7\.2 Детали кожуха не надеты до заделки;\s*")


def _hood_steps(card: dict[str, Any], steps: list[dict[str, Any]], op: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Split hood and braids to contacts in the hood assembly and the soldering of its connector."""
    split = op.get("hoodSplit") is True
    contacts = str(op.get("braidContacts") or "").strip()
    plain = op.get("hoodPlain") is True  # правила 5: монтажные провода — экрана и оболочки нет
    out = []
    for step in steps:
        text = str(step.get("text") or "")
        if op.get("type") == "insHousing" and split and plain and _HOOD_SCREEN.match(text):
            continue
        if op.get("type") == "insHousing" and split and plain and "кабельный зажим" in text and step.get("kind") == "Операция":
            text = _HOOD_PLAIN_CLAMP.sub("кабельный зажим (если он есть в комплекте) — на пучок проводов, оболочки у проводов нет", text)
        if op.get("type") == "insHousing" and split and plain and step.get("kind") == "Контроль" and "экран подключён" in text:
            text = _HOOD_PLAIN_CHECK.sub("кожух собран", text).replace("кабель закреплён зажимом за оболочку", "пучок закреплён зажимом")
        if op.get("type") == "insHousing" and split and _HOOD_ON_CHECK.match(text):
            text = "Кожух разъёмный (две половины): до пайки на кабель не надевается — проверить комплект: половины кожуха, кабельный зажим, винты."
        elif op.get("type") == "insHousing" and split and _HOOD_ASSEMBLE.match(text):
            text = _HOOD_ASSEMBLE.sub("Сложить половины кожуха вокруг распаянного разъёма: ", text, count=1)
        elif op.get("type") == "insHousing" and contacts and _HOOD_SCREEN.match(text):
            text = f"Экран к зажиму кожуха не подключать: оплётки экранов — на контактах {contacts} (операция пайки)."
        elif op.get("type") == "insHousing" and contacts and step.get("kind") == "Контроль" and "экран подключён" in text:
            text = text.replace("экран подключён", f"оплётки экранов — на контактах {contacts}")
        elif op.get("type") == "solderConn" and split and _HOOD_PUT_ON_SOLDER.search(text):
            text = _HOOD_PUT_ON_SOLDER.sub("", text).rstrip(".") + "; кожух разъёмный — его половины ставят после пайки."
        out.append({**step, "text": text})
    if op.get("type") == "insHousing" and split:
        card["defects"] = _HOOD_ON_DEFECT.sub("", str(card.get("defects") or ""))
    return out


HOUSING_DEFECTS = ("Деталь корпуса не надета до пайки: разъём приходится распаивать снова.\n"
                   "Деталь надета не той стороной к разъёму: корпус не собирается.\n"
                   "Деталь осталась в зоне пайки: оплавлена или мешает пайке.")


def _shape_steps(card: dict[str, Any], op: Mapping[str, Any]) -> None:
    """The card's steps say the data of the new shapes: the bandage places, the potting places, the braids' method."""
    steps = list(card.get("steps") or [])
    material = _op_material(op)
    name = (material["name"] or material["art"]) if material else NOT_SET
    if op.get("type") == "lace":
        values = _shape_fields(op)["lace"]
        text = (f"Места бандажа — {values['places'] or NOT_SET}: {values['end'] or 'по чертежу'}"
                + (f"; от торца — {values['distanceMm']} мм" if values["distanceMm"]
                   else f"; расстояние от торца — {values['distanceText']}" if values.get("distanceText") else "") + f". Нить — {name}.")
        steps = _numbered([{"number": "", "kind": "Операция", "text": text, "tolerance": ""}, *steps])
        if (cover := _lace_cover(op)) is not None:
            steps = _lace_cover_steps(steps, cover, values["places"])
            _lace_cover_tooling(card)
    if op.get("type") == "pot":
        # Строка состава «Компаунд» без марки (КБ3 389К.3): марку не выдумываем — «по чертежу, не задана» и предупреждение.
        grade = _pot_grade(name) if material else name
        text = f"Места заливки — {int(_places(op)) or NOT_SET}. Компаунд — {grade or POT_NO_GRADE}."
        steps = _numbered([{"number": "", "kind": "Операция", "text": text, "tolerance": ""}, *steps])
    if op.get("hoodSplit") is True or op.get("braidContacts"):
        steps = _hood_steps(card, steps, op)
        if op.get("hoodPlain") is True:
            steps = _numbered(steps)
    if _housing_on(op):
        # «Надеть детали корпуса» (генератор, правила 3): текст о деталях корпуса, не о трубках карты INS_TUT.
        steps = _housing_steps(steps, op)
        if _housing_only(op):
            card["defects"] = HOUSING_DEFECTS
    if (bundle := _shield_bundle(op)) is not None:
        contacts, method = bundle["contacts"] or NOT_SET, bundle["method"] or NOT_SET
        at = next((index for index, step in enumerate(steps) if _THREE_WIRES.search(str(step.get("text") or ""))), None)
        if at is not None:
            # The limit stays for every other cup; the braids' contacts follow the drawing.
            exception = f", кроме контактов {contacts} (оплётки экранов: {method})"
            steps[at] = {**steps[at], "text": _THREE_WIRES.sub(lambda match: match.group(0) + exception,
                                                                str(steps[at]["text"]), count=1)}
        else:
            steps = _with_mark_step(steps, f"Оплётки экранов — на контакты {contacts}: {method}.")
        defects = str(card.get("defects") or "")
        if _THREE_WIRES_DEFECT.search(defects):
            # СТО 4.4.2.12 «более трёх проводов» is not a defect at the braids' contacts: they follow the drawing.
            card["defects"] = f"{defects.rstrip()}\nКонтакты {contacts} (оплётки экранов): число проводов в чашке — по чертежу, не дефект 4.4.2.12."
    card["steps"] = steps


def _components(
    op: Mapping[str, Any], config: Mapping[str, Any], code: str, *, manual: bool = False,
) -> list[dict[str, str]]:
    """`manual` — «Ручная сборка» (25.10): cut tubes go to the kit in metres, tape names its material; the generator's
    own ETKs stay as they were."""
    quantity = _part_quantity(config)
    if config.get("mode") == "rework" and op.get("type") == "cutWire":
        incoming = config["rework"]["input"]
        metres = _decimal(config["rework"]["cutLength"]) * quantity / 1000
        return [{"art": incoming["art"], "name": incoming["name"],
                 "norm": _format(metres, max(4, -metres.as_tuple().exponent)), "unit": "М."}]
    if config.get("mode") == "rework" and op.get("type") == "insMark":
        return _mark_materials(_mark_items(op), quantity)
    if _splice_method(op):
        # Sleeves of the splices — by the method, whatever the card (PRS_COPPER of the band crimp lists no parts).
        return [{"art": row["art"], "name": row["name"], "norm": _format(row["count"] * quantity), "unit": "Шт."}
                for row in _splice_parts(op)]
    operation_type = str(op.get("type") or "")
    if config.get("topologyVersion") == 1 and op.get("tubePlacement") and operation_type != "cutTut":
        # A placement moves the pieces its cut already issued, even with a custom operation card.
        return []
    # Опрессовка центрального контакта (владелец 19.10): её вход — разъём своей стороны, какой бы картой она ни шла
    # (своя PRS_PIN_coax с 19.11; сохранённые маршруты до переноса — прежняя PRS_SLEEVE_coax).
    # A PVC / corrugated tube put on without a cut of its own (simple assembly) issues its metres here in every mode: its
    # cards (INS_TUT, INS_гофра_неразрез) carry no kit rows. With a cut (complex) the cut issues them — none here.
    own_material = (manual or _sleeve_kind(op) in {"tube", "corrugated"}) and operation_type == "insWrap" \
        and not op.get("wrapCut") and bool(op.get("wrapArt") or op.get("wrapName"))
    if operation_type == "insHousing" and _list(op.get("housingParts")):
        # Детали корпуса (кожух, трубка входа кабеля) — на корпус × число корпусов × партия (389К.3, T2).
        count = _housing_count(op)
        return [{"art": part["art"], "name": part["name"], "norm": _format(part["qty"] * count * quantity), "unit": part["unit"]}
                for part in _housing_parts(op)[0]]
    if operation_type in MATERIAL_TYPES:
        # Нить бандажа и компаунд — количество строки состава на изделие × партия: нормы расхода нет (389К.3, T2).
        material = _op_material(op)
        return [{"art": material["art"], "name": material["name"], "norm": _format(material["qty"] * quantity),
                 "unit": material["unit"]}] if material else []
    if code in NO_COMPONENTS and operation_type != "coaxPinCrimp" and not own_material:
        return []
    if operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"}:
        rows = _group_cut_components(_wires(op, config), quantity)
        endpoint = _endpoint(op)
        count = sum((_number(wire.get("qty"), Decimal(1)) for wire in _wires(op, config)), Decimal(0))
        # Обжим обеих сторон: терминал каждой стороны по разу на провод; один артикул на обеих — одной строкой.
        terminals: dict[str, dict[str, Any]] = {}
        for side in (endpoint, _endpoint_b(op)):
            art = str(side.get("termArt") or side.get("termName") or "")
            if art:
                row = terminals.setdefault(art, {"name": str(side.get("termName") or ""), "count": Decimal(0)})
                row["count"] += count
        rows.extend({"art": art, "name": row["name"], "norm": _format(row["count"] * quantity), "unit": "Шт."}
                    for art, row in terminals.items())
        return rows
    if operation_type.startswith("coax"):
        return _coax_components(op, config, manual=manual)
    if _braid_cut(op):
        # Резка оплётки ветвей: оплётка в метрах — сумма отрезков (по позиции состава) на партию.
        metres: dict[str, dict[str, Any]] = {}
        for part in _tut_parts(op):
            row = metres.setdefault(part["art"], {"name": part["name"], "m": Decimal(0)})
            row["m"] += part["count"] * _decimal(part["len"]) / 1000
        return [{"art": art, "name": row["name"], "norm": _format(row["m"] * quantity), "unit": "М."} for art, row in metres.items()]
    if manual and operation_type == "cutTut":
        metres = _cut_tube_metres(op, quantity)
        if metres:
            return metres
    if operation_type == "cutTut" and (_mark_media(op) or {}).get("kind") == "tape":
        # Лента маркировки проводов (владелец 20.11) — расходник маркиратора, не позиция состава.
        return []
    if operation_type == "cutTut" and (_wire_marks(op) or _mark_cover(op) or _kd_print(op)) and (parts := _tut_parts(op)) and all(_decimal(part["len"]) > 0 for part in parts):
        # Маркировка проводов, метки по КД на трубке TP80E и прозрачная трубка поверх: трубка в комплектации в метрах — отрезков
        # × длина на партию (расходник принтера, не позиция состава).
        if _kd_print(op):
            # Метки по КД: отрезки разной длины одной трубки — одной строкой.
            metres: dict[str, dict[str, Any]] = {}
            for part in parts:
                row = metres.setdefault(part["art"], {"name": part["name"], "m": Decimal(0)})
                row["m"] += part["count"] * _decimal(part["len"]) / 1000
            return [{"art": art, "name": row["name"], "norm": _format(row["m"] * quantity), "unit": "М."} for art, row in metres.items()]
        return [{"art": part["art"], "name": part["name"], "norm": _format(part["count"] * _decimal(part["len"]) / 1000 * quantity),
                 "unit": "М."} for part in parts]
    if operation_type == "cutTut" and _tut_parts(op):
        # Резка трубок нескольких позиций состава (маркировка «5», «I3»…): каждая — своей строкой, отрезков на партию.
        return [{"art": part["art"], "name": part["name"], "norm": _format(part["count"] * quantity), "unit": "Шт."} for part in _tut_parts(op)]
    if operation_type == "cutTut":
        count = _decimal(op.get("tutCount")) * quantity
        return [{"art": str(op.get("tutArt") or ""), "name": str(op.get("tutName") or op.get("tutArt") or ""), "norm": _format(count), "unit": "Шт."}]
    if operation_type == "insWrap" and op.get("wrapCut"):
        return []
    if operation_type == "insWrap":
        meters = _decimal(op.get("wrapLen")) * quantity / 1000
        return [{"art": str(op.get("wrapArt") or ""), "name": str(op.get("wrapName") or op.get("wrapArt") or ""), "norm": _format(meters), "unit": "М."}]
    if operation_type == "insMark":
        marks = _mark_items(op)
        if _kd_marks(marks):
            # Монтаж метки «Сложной сборки» (markPhase install): материал ушёл на печать в ПФ «Маркировка».
            return [] if op.get("markPhase") == "install" else _mark_materials(marks, quantity)
        return [{"art": str(item.get("art") or item.get("name") or ""), "name": str(item.get("name") or ""), "norm": _format(_number(item.get("qty"), Decimal(1)) * quantity), "unit": "Шт."} for item in op.get("marks") or []]
    endpoint = _endpoint(op)
    kind = _kind(op)
    if kind == "prs":
        return [{"art": str(endpoint.get("termArt") or endpoint.get("termName") or ""), "name": str(endpoint.get("termName") or ""), "norm": _format(_term_count(op, config) * quantity), "unit": "Шт."}]
    if kind in {"ins", "sdr"}:
        # «× N» (`epIds`): разъём на каждый из N концов.
        ends = len(_group_ids(op))
        return [{"art": str(endpoint.get("connArt") or endpoint.get("connName") or ""), "name": str(endpoint.get("connName") or ""),
                 "norm": _format(quantity * ends if ends else quantity), "unit": "Шт."}]
    return []


def _cut_tube_metres(op: Mapping[str, Any], quantity: Decimal) -> list[dict[str, str]]:
    """A cut tube in the kit is in metres (spec and kit say so): segments × length per item × the batch. «Ручная сборка»
    only; [] — a length is missing somewhere, the cut stays in pieces as the generator counts it."""
    parts = _tut_parts(op)
    if parts:
        if not all(_decimal(part["len"]) > 0 for part in parts):
            return []
        return [{"art": part["art"], "name": part["name"], "norm": _format(part["count"] * _decimal(part["len"]) / 1000 * quantity),
                 "unit": "М."} for part in parts]
    segments = [item for item in _list(op.get("tutSegs")) if isinstance(item, Mapping)]
    if not segments or not all(_decimal(item.get("len")) > 0 and _decimal(item.get("count")) > 0 for item in segments):
        return []
    metres = sum((_decimal(item["count"]) * _decimal(item["len"]) / 1000 for item in segments), Decimal(0))
    return [{"art": str(op.get("tutArt") or ""), "name": str(op.get("tutName") or op.get("tutArt") or ""),
             "norm": _format(metres * quantity), "unit": "М."}]


def _coax_components(op: Mapping[str, Any], config: Mapping[str, Any], *, manual: bool = False) -> list[dict[str, str]]:
    """Вход коаксиальной операции (генератор, вкладка «Коакс»; владелец 15.10 «не появилось кол-во»): у вкладки нет
    `wires`, всё — в `config.coax`. Резка — кабель в метрах (длина реза уже с припуском L+ разъёмов), резка ТУТ — отрезки,
    пайка контакта — разъём своей стороны (один раз: корпус собирается из того же комплекта), втулка — по одной на
    сторону с обжимом. Нет артикула или длины (старая конфигурация) — без строки, как раньше."""
    operation_type = str(op.get("type") or "")
    coax = config.get("coax") if isinstance(config.get("coax"), Mapping) else {}
    quantity = _part_quantity(config)
    units = _number(op.get("units"), Decimal(1))

    def row(art_key: str, name_key: str, norm: Decimal, unit: str) -> list[dict[str, str]]:
        art = str(coax.get(art_key) or "").strip()
        if not art or norm <= 0:
            return []
        return [{"art": art, "name": str(coax.get(name_key) or ""), "norm": _format(norm), "unit": unit}]

    if operation_type in {"coaxCutTut", "coaxInsTut", "coaxHeat"} and _printer_mark(op):
        return []  # Label stock belongs to the printer, including old configs with explicit BOM parts.
    if operation_type == "coaxCutTut" and op.get("endTut") and (op.get("tutArt") or op.get("tutName")):
        art, name = str(op.get("tutArt") or op.get("tutName")), str(op.get("tutName") or "")
        length = _decimal(coax.get("tutLength"))
        return ([{"art": art, "name": name, "norm": _format(units * length / 1000 * quantity), "unit": "М."}] if length > 0
                else [{"art": art, "name": name, "norm": _format(units * quantity), "unit": "Шт."}])
    if operation_type == "coaxCutTut" and (groups := _coax_protective_tubes(op, config)):
        length = sum(group["units"] * group["length"] for group in groups)
        return row("tutArt", "tutName", length / 1000 * quantity, "М.")
    parts = [item for item in _list(op.get("parts")) if isinstance(item, Mapping) and str(item.get("art") or "").strip()]
    if parts:
        # FAKRA/HFM (генератор 25.10): детали комплекта конца, что берёт операция, — списком в самой операции.
        return [{"art": str(item["art"]).strip(), "name": str(item.get("name") or ""),
                 "norm": _format(_decimal(item.get("qty")) * quantity), "unit": str(item.get("unit") or "Шт.")} for item in parts]
    if operation_type == "coaxConnColor":
        return []  # The marker is tooling; no consumption norm is specified by the BOM.
    if operation_type == "coaxCut":
        cables = _coax_cables(config)
        return row("cableArt", "cableName", _decimal(coax.get("cableLength")) * quantity * cables / 1000, "М.")
    if operation_type == "coaxCutTut":
        if _printer_mark(op):
            return []  # Missing label stock must never consume protective tubing.
        if (manual or op.get("protective")) and _decimal(coax.get("tutLength")) > 0:
            return row("tutArt", "tutName", units * _decimal(coax.get("tutLength")) / 1000 * quantity, "М.")
        return row("tutArt", "tutName", units * quantity, "Шт.")
    if operation_type == "coaxInsSleeve":
        # Втулка — только на обжимных сторонах; гайка, шайба и уплотнитель прижимной стороны входят в комплект разъёма.
        crimped = units - len(op.get("clampSides") or []) * _coax_cables(config)
        return row("sleeveArt", "sleeveName", crimped * quantity, "Шт.") if crimped > 0 else []
    if operation_type in ("coaxPin", "coaxPinCrimp"):
        if op.get("parts") == []:
            return []  # an explicit empty list: the form put the connector set on an earlier operation of this end
        side = coax.get("sideB" if op.get("side") == "B" else "sideA")
        article = str(side.get("article") or "").strip() if isinstance(side, Mapping) else ""
        if not article:
            return []
        return [{"art": article, "name": str(side.get("connName") or ""), "norm": _format(quantity), "unit": "Шт."}]
    return []


CUT_TYPES = {"cutWire", "cutWireStrip", "cutWireCrimp"}
CRIMP_TYPES = frozenset({"prsTerm", "cutWireCrimp"})  # crimp a terminal: its height, pull force and applicator come with it
PIECE_TYPES = {"twist", "tin", "heatTut", "insWrap", "insMark", "seal", "lace", "pot"}
TUT_TYPES = {"cutTut", "insTut", "endCap", "foldCore", "stripCable"}


def _row(name: str, norm: object) -> dict[str, str]:
    return {"name": name, "norm": str(norm or ""), "unit": "Шт."}


def _terminal(op: Mapping[str, Any]) -> str:
    endpoint = _endpoint(op)
    return str(endpoint.get("termArt") or endpoint.get("termName") or "")


def _cut_terminal(op: Mapping[str, Any]) -> str:
    """What a cut-with-crimp leaves on the wire: the side's terminal; both sides — «X с двух сторон» / «X (А) / Y (В)»."""
    terminal, terminal_b = _terminal(op), _terminal(_side_b_op(op)) if _endpoint_b(op) else ""
    if not (terminal and terminal_b):
        return terminal
    return f"{terminal} с двух сторон" if terminal == terminal_b else f"{terminal} (А) / {terminal_b} ({_end_b()})"


# Резка с обжимом и лужением (CUT_WIRE+1crimp+tin): второй конец провода станок лудит сам.
TINNED_END = "другой конец облужен"


def _wire_result_name(wire: Mapping[str, Any], terminal: str, tinned: bool = False) -> str:
    """SUPPLYMAP buildWireResultName_ (without the connector tail, which ETK never passes)."""
    name = f"{_wire_name(wire)}, обжатый терминал {terminal}" if terminal else _wire_name(wire)
    return f"{name}, {TINNED_END}" if terminal and tinned else name


def _double_crimp_rows(op: Mapping[str, Any], config: Mapping[str, Any], wires: Sequence[Mapping[str, Any]]) -> list[str]:
    """SUPPLYMAP doubleCrimpRows_: one row per terminal, 2 (or perTerm) routed wires in it."""
    per = max(2, int(_number(_endpoint(op).get("perTerm"), Decimal(2))))
    label = f"обжим {per} проводов" if per > 2 else "двойной обжим"
    return [
        f"{' + '.join(_wire_name(wire) for wire in wires[start:start + per])}, обжаты в терминал {_terminal(op)} "
        f"({label}, {_location(op, config)})"
        for start in range(0, len(wires), per)
    ]


def _per_wire(wire: Mapping[str, Any], quantity: Decimal) -> str:
    return _format(_number(wire.get("qty"), Decimal(1)) * quantity)


def _single_name(config: Mapping[str, Any], result: str, is_last: bool) -> str:
    """The name of the one piece an operation hands on: the product itself after the last operation."""
    return str(config.get("assemblyName") or result) if is_last else result


# «Ручная сборка»: these also hand on pieces of the product, and the tube operations never multiply the product
# by the tube count (the count is their own consumption). The generator's own ETKs keep their rows.
MANUAL_PIECE_TYPES = {"splice", "insHousing"}
MANUAL_PRODUCT_TUT_TYPES = {"insTut", "endCap", "foldCore", "stripCable"}


def _plain_row(row: Mapping[str, Any]) -> dict[str, str]:
    """A result row as an input row of the next operation: name, quantity, unit."""
    return {key: str(row.get(key) or "") for key in ("name", "norm", "unit")}


def _tube_segments(op: Mapping[str, Any]) -> list[tuple[Decimal, Decimal]]:
    """(длина, штук на изделие) обычной резки трубки по `tutSegs` — те же случаи, где `_harness_step` пишет
    «Трубка X нарезана: N шт по L мм»; [] — маркировка, прозрачная трубка, оплётка, набор трубок или длины нет."""
    if op.get("type") != "cutTut" or _mark_tube(op) or _mark_cover(op) or _braid_cut(op) or (_tut_parts(op) and not op.get("tutArt")):
        return []
    segments = [(_decimal(item.get("len")), _decimal(item.get("count"))) for item in _list(op.get("tutSegs"))
                if isinstance(item, Mapping) and item.get("len")]
    return segments if segments and all(length > 0 and count > 0 for length, count in segments) else []


def _result_rows(
    op: Mapping[str, Any], config: Mapping[str, Any], result: str, is_last: bool, single: str | None = None,
    *, manual: bool = False,
) -> list[dict[str, str]]:
    """SUPPLYMAP etkResult_: what the operation hands on and how many pieces per batch. `single` — the name of the
    one-piece row (default: the result, the product after the last operation; «Ручная сборка» passes its block's)."""
    if not result:
        return []
    operation_type = str(op.get("type") or "")
    kind = _kind(op)
    wires = _wires(op, config)
    quantity = _part_quantity(config)
    single = _single_name(config, result, is_last) if single is None else single
    build_side = op.get("side") != "B"
    if kind == "prs" and _endpoint(op).get("double") and len(wires) >= 2:
        return [_row(name, _format(quantity)) for name in _double_crimp_rows(op, config, wires)]
    if (kind in {"ins", "sdr"} or (kind == "prs" and not build_side)) and wires:
        return [_row(single, _format(quantity))]
    if (operation_type in CUT_TYPES or (kind == "prs" and build_side)) and wires:
        terminal = _cut_terminal(op) if kind or operation_type == "cutWireCrimp" else ""
        return [_row(_wire_result_name(wire, _with_side(op, config, terminal), bool(op.get("tin"))), _per_wire(wire, quantity))
                for wire in wires]
    if _mark_print(op) and _mark_items(op):
        return _printed_mark_rows(op, config)
    if operation_type == "coaxCutTut" and op.get("markMaterial") != "tape" and len(groups := _coax_protective_tubes(op, config)) > 1:
        tut = str(_coax(config).get("tutArt") or _coax(config).get("tutName") or "ТУТ").strip()
        return _tube_rows(tut, [(group["length"], group["units"], "центральные" if group["place"] == "middle" else "концевые")
                                for group in groups], quantity, "Отрезок защитной трубки")
    if operation_type == "cutTut" and (segments := _tube_segments(op)):
        material = str(op.get("tutArt") or op.get("tutName") or "ТУТ")
        return _tube_rows(material, [(length, count, "") for length, count in segments], quantity, "Отрезок трубки")
    norm = ""
    if operation_type == "coaxCut":
        norm = _format(_coax_cables(config) * quantity)
    elif operation_type == "coaxCutTut":
        norm = _format(max(Decimal(1), _decimal(op.get("units"))) * quantity)
    elif operation_type in PIECE_TYPES or operation_type.startswith("coax") or (manual and operation_type in MANUAL_PIECE_TYPES):
        norm = _format(quantity)
    if operation_type in TUT_TYPES:
        whole = (operation_type == "insTut" and (op.get("harness") or _mark_tube(op))) or (
            manual and operation_type in MANUAL_PRODUCT_TUT_TYPES)
        norm = _format(quantity if whole else _decimal(op.get("tutCount")) * quantity)
    # The last operation hands over the product itself: never leave its quantity blank.
    return [_row(single, norm or (_format(quantity) if is_last else ""))]


def _semis_rows(
    op: Mapping[str, Any], config: Mapping[str, Any], previous: str, previous_norm: str,
    auxiliary: Mapping[str, Any] | None, tut_on: bool,
) -> list[dict[str, str]]:
    """SUPPLYMAP etkSemis_: the incoming semi-finished product with its quantity per batch."""
    operation_type = str(op.get("type") or "")
    kind = _kind(op)
    if (not previous and not kind) or operation_type in {"coaxCut", "coaxCutTut"}:
        return []
    wires = _wires(op, config)
    quantity = _part_quantity(config)
    build_side = op.get("side") != "B"
    branches = list(dict.fromkeys(str(item) for item in op.get("wireSources") or [] if item))
    if kind == "prs" and (len(branches) > 1 or (len(branches) == 1 and not previous)):
        return [_row(f"Заготовка ветви {branch}", _format(quantity)) for branch in branches]
    if kind == "ins" and _endpoint(op).get("double") and len(wires) >= 2:
        return [_row(name, _format(quantity)) for name in _double_crimp_rows(op, config, wires)]
    if build_side and kind == "prs" and wires:
        return [_row(_wire_name(wire), _per_wire(wire, quantity)) for wire in wires]
    if build_side and kind in {"ins", "sdr"} and wires:
        tail = "; трубка надета на провода" if tut_on else ""
        return [_row(_wire_result_name(wire, _with_side(op, config, _terminal(op))) + tail, _per_wire(wire, quantity)) for wire in wires]
    norm = previous_norm
    if not norm and operation_type in {"insTut", "endCap", "foldCore", "stripCable"}:
        norm = _format(sum((_number(wire.get("qty"), Decimal(1)) for wire in wires), Decimal(0)) * quantity)
    rows = [_row(previous, norm)]
    if auxiliary and auxiliary.get("rows"):
        rows.extend(dict(row) for row in auxiliary["rows"])  # the cut's own rows, one per length (A2)
    elif auxiliary and auxiliary.get("name"):
        rows.append(_row(str(auxiliary["name"]), auxiliary.get("norm")))
    return rows


def _output_norm(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    """SUPPLYMAP computeOutputNorm_: pieces of the semi-finished product the next operation receives."""
    operation_type = str(op.get("type") or "")
    quantity = _format(_part_quantity(config))
    if operation_type.startswith("coax"):
        return quantity
    kind = _kind(op)
    if kind in {"ins", "sdr"}:
        return quantity if _wires(op, config) else ""
    if kind == "prs":
        return "" if op.get("side") != "B" else quantity
    if operation_type in PIECE_TYPES or (operation_type == "insTut" and (op.get("harness") or _mark_tube(op))):
        return quantity
    return ""


def linear_seconds(timing: object, length_m: Decimal) -> Decimal | None:
    """Время одной штуки «Погонной» операции по циклограмме (расчётный лист цеха, владелец 15.10 и 18.10.2026): большее
    из машины — подача L / «Скорость проката» (м/с) + «Скорость работы инструмента» × «Кол-во операций инструмента» —
    и ручных работ (взять + работы + снять ПФ), как «Время операции» листа. None — узлов нет или подача не > 0: время,
    как раньше, из «Время операции»."""
    if not isinstance(timing, Mapping):
        return None
    roll = _decimal(timing.get("rollSpeed"))
    if roll <= 0:
        return None
    machine = length_m / roll + _decimal(timing.get("toolSeconds")) * _decimal(timing.get("toolOps"))
    hands = sum((_decimal(timing.get(key)) for key in ("takeSeconds", "manualSeconds", "putSeconds")), Decimal(0))
    return max(machine, hands)


def _long_tube_seconds(op: Mapping[str, Any]) -> Decimal | None:
    """Секунды на одну штуку длинной трубки (рукав трубки ПВХ или слой ТУТ на ветви / стволе — надеть и усадить) по узлам «Погонной» строки
    БД.ОП (`linearTiming`) и её длине: `wrapLen` рукава или `tubeLen` слоя, мм. None — не такая операция, узлов или длины нет."""
    operation_type = str(op.get("type") or "")
    if operation_type == "insWrap" and _sleeve_kind(op) == "tube":
        length = _decimal(op.get("wrapLen"))
    elif operation_type in {"insTut", "heatTut"} and op.get("tubeLen"):
        length = _decimal(op.get("tubeLen"))
    else:
        return None
    return linear_seconds(op.get("linearTiming"), length / 1000) if length > 0 else None


def has_time_norm(op: Mapping[str, Any]) -> bool:
    """Whether the operation's source norm (`tOp`, seconds per piece) is given; an explicit 0 is a given norm."""
    raw = op.get("tOp")
    if raw is None or isinstance(raw, bool) or not str(raw).strip():
        return False
    try:
        value = Decimal(str(raw).strip().replace(",", "."))
    except InvalidOperation:
        return False
    return value.is_finite() and value >= 0


def _norm(minutes: Decimal | None) -> str:
    """A time row's norm: minutes per batch, «» — unknown (no source norm), never an invented zero or default."""
    return "" if minutes is None else _format(minutes, 2)


def _time(op: Mapping[str, Any], config: Mapping[str, Any], result_name: str) -> list[dict[str, str]]:
    """Time rows of an operation, minutes per batch. A missing source norm (`tOp` blank, no line timing) stays unknown
    (norm «»): it is neither 0 nor one minute per piece (audit 23.11, D1). A given 0 stays a known zero."""
    operation_type = str(op.get("type") or "")
    kind = _kind(op)
    wires = _wires(op, config)
    quantity = _part_quantity(config)
    known = has_time_norm(op)
    operation_minutes = _decimal(op.get("tOp")) / 60 if known else None
    if config.get("mode") == "rework":
        linear = linear_seconds(op.get("linearTiming"), _decimal(config["rework"]["cutLength"]) / 1000) if operation_type == "cutWire" else None
        minutes = linear / 60 if linear is not None else operation_minutes
        units = sum((_decimal(mark.get("qty")) for mark in _mark_items(op)), Decimal(0)) if operation_type == "insMark" else Decimal(1)
        return [{"name": result_name, "norm": _norm(None if minutes is None else minutes * units * quantity)}]
    if (long_tube := _long_tube_seconds(op)) is not None:
        # Монтаж длинной трубки (INS_TUT_long, «Погонный»): время от длины трубки — 5 с на место и секунды на метр по узлам
        # строки БД.ОП, не фиксированная норма короткого рукава. Без узлов или длины — как раньше (`tOp`).
        return [{"name": result_name, "norm": _norm(long_tube / 60 * _number(op.get("tutCount"), Decimal(1)) * quantity)}]
    if (operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"} or kind) and wires:
        units = lambda wire: _number(wire.get("qty"), Decimal(1)) * (_number(wire.get("cores"), Decimal(1)) if kind else 1)
        if kind in {"ins", "sdr"} or (kind == "prs" and op.get("side") == "B"):
            return [{"name": result_name, "norm": _norm(
                None if operation_minutes is None else operation_minutes * sum(map(units, wires)) * quantity)}]
        terminal = _cut_terminal(op) if operation_type == "cutWireCrimp" or kind else ""

        def piece_minutes(wire: Mapping[str, Any]) -> Decimal | None:
            linear = None if kind else linear_seconds(op.get("linearTiming"), _decimal(wire.get("length")) / 1000)
            return linear / 60 if linear is not None else operation_minutes
        return [{
            "name": _wire_result_name(wire, _with_side(op, config, terminal), bool(op.get("tin"))),
            "norm": _norm(None if (piece := piece_minutes(wire)) is None else piece * units(wire) * quantity),
        } for wire in wires]
    if operation_type.startswith("coax"):
        # Коакс (владелец 15.10, «0,06 мин» на партию): время на партию, как у провода — штука × units × партия + подготовка;
        # резка кабеля и ТУТ «Погонной» карты — по узлам станка от своей длины.
        coax = _coax(config)
        if operation_type == "coaxCutTut" and (groups := _coax_protective_tubes(op, config)):
            minutes: Decimal | None = Decimal(0)
            for group in groups:
                seconds = linear_seconds(op.get("linearTiming"), group["length"] / 1000)
                piece = seconds / 60 if seconds is not None else operation_minutes
                minutes = None if piece is None or minutes is None else minutes + piece * group["units"]
            return [{"name": result_name, "norm": _norm(None if minutes is None else minutes * quantity)}]
        length = {"coaxCut": coax.get("cableLength"), "coaxCutTut": coax.get("tutLength")}.get(operation_type)
        if _printer_mark(op):
            length = None
        linear = linear_seconds(op.get("linearTiming"), _decimal(length) / 1000) if length is not None else None
        piece = linear / 60 if linear is not None else operation_minutes
        if operation_type == "coaxVswr":
            # Выборочный контроль КСВН (1 из N) меряет ceil(партия / N) изделий, не всю партию.
            quantity = vswr_sample_count(vswr_control(coax.get("vswrControl")), quantity)
        return [{"name": result_name, "norm": _norm(None if piece is None else piece * _coax_units(op) * quantity)}]
    twist =config.get("twist") if isinstance(config.get("twist"), Mapping) else {}
    config_wires = config.get("wires") if isinstance(config.get("wires"), list) else []
    twist_count = Decimal(1)
    if twist.get("mode") == "pairs" and isinstance(twist.get("pairs"), list):
        twist_count = sum((
            min(
                _number(config_wires[pair[0]].get("qty"), Decimal(1)),
                _number(config_wires[pair[1]].get("qty"), Decimal(1)),
            )
            for pair in twist["pairs"]
            if isinstance(pair, list) and len(pair) >= 2
            and 0 <= pair[0] < len(config_wires) and 0 <= pair[1] < len(config_wires)
        ), Decimal(0)) or Decimal(1)
    counters = {
        # Лужение свободных концов (tinTail): `units` — сколько концов; без него — по проводам, как раньше.
        # Свивка ветви или группы сростков (генератор, 16.10): `units` — её пары; без него — все пары формы.
        "twist": _decimal(op.get("units")) if _decimal(op.get("units")) > 0 else twist_count,
        "tin": _decimal(op.get("units")) if _decimal(op.get("units")) > 0
        else sum((_number(item.get("qty"), Decimal(1)) for item in wires), Decimal(0)) or 1,
        "cutTut": _number(op.get("tutCount"), Decimal(1)), "insTut": _number(op.get("tutCount"), Decimal(1)),
        "endCap": _number(op.get("tutCount"), Decimal(1)), "foldCore": _number(op.get("tutCount"), Decimal(1)),
        "stripCable": _number(op.get("tutCount"), Decimal(1)),
        "heatTut": _number(op.get("tutCount"), Decimal(1)), "insWrap": _number(op.get("tutCount"), Decimal(1)),
        "insMark": sum((_number(item.get("qty"), Decimal(1)) for item in op.get("marks") or []), Decimal(0)) or 1,
        "seal": _number(op.get("sealPlaces"), Decimal(1)), "splice": _number(op.get("units"), Decimal(1)),
        "insHousing": _housing_count(op), "lace": _number(op.get("places"), Decimal(1)),
        "pot": _number(op.get("places"), Decimal(1)),
    }
    count = counters.get(operation_type)
    if operation_minutes is None:
        return [{"name": result_name, "norm": ""}]
    norm = operation_minutes * count * quantity if count is not None else operation_minutes
    return [{"name": result_name, "norm": _format(norm, 2)}]


def _length_tolerance(length: Decimal) -> str:
    """0,7 % длины (SUPPLYMAP, вверх до мм), но не строже ±3 мм до 500 мм длины и ±5 мм длиннее (владелец 04.10:
    «(+/-)1мм» — перебор, «хотя бы 3–5»)."""
    by_length = max(1, int((length * Decimal(7) / 1000).to_integral_value(rounding="ROUND_CEILING")))
    return f"±{max(3 if length <= 500 else 5, by_length)} мм"


def _cut_lengths(wires: Sequence[Mapping[str, Any]]) -> list[tuple[Decimal, Decimal]]:
    """Длины реза партии по возрастанию и сколько штук каждой (qty провода): [(180, 3), (200, 1)]; без длины — не в счёт."""
    counts: dict[Decimal, Decimal] = {}
    for wire in wires:
        length = _decimal(wire.get("length"))
        if length > 0:
            counts[length] = counts.get(length, Decimal(0)) + _number(wire.get("qty"), Decimal(1))
    return sorted(counts.items())


def _cut_tolerance(op: Mapping[str, Any], lengths: Sequence[Decimal]) -> str:
    """Допуск длины реза: введённый технологом в операции — как есть; иначе по длине (_length_tolerance). Партия проводов
    разной длины (владелец 17.10, 713К.4: «тут один чёрный 200 мм»): допуски длин совпали — один, иначе длины по допускам
    «150, 300 мм ±3 мм; 600 мм ±5 мм» (эскиз ЭТК подписывает так каждую размерную линию)."""
    manual = str(op.get("cutTolerance") or "").strip()
    if manual:
        return manual
    by_tolerance: dict[str, list[Decimal]] = {}
    for length in sorted(item for item in lengths if item > 0):
        by_tolerance.setdefault(_length_tolerance(length), []).append(length)
    if len(by_tolerance) <= 1:
        return next(iter(by_tolerance), "")
    return "; ".join(
        f"{', '.join(_format(length) for length in group)} мм {tolerance}" for tolerance, group in by_tolerance.items()
    )


def _length_kd(wires: Sequence[Mapping[str, Any]]) -> str:
    """Длина по КД резки: одна длина — «180мм»; партия разной длины — каждая со своим числом штук «180 мм ×3, 200 мм ×1»."""
    lengths = _cut_lengths(wires)
    if len(lengths) > 1:
        return ", ".join(f"{_format(length)} мм ×{_format(count)}" for length, count in lengths)
    first = str(wires[0].get("length") or "") if wires else ""
    return f"{first}мм" if first else ""


def _tin_strip_length(config: Mapping[str, Any], end: str) -> str:
    """Длина зачистки под лужение свободного конца `end` из конфигурации генератора: блок «Лужение», иначе общая
    зачистка этого конца (генератор кладёт туда длину под лужение, когда стороны В нет)."""
    tin = config.get("tin") if isinstance(config.get("tin"), Mapping) else {}
    strip = config.get("strip") if isinstance(config.get("strip"), Mapping) else {}
    return str(tin.get("stripLen") or (strip.get(f"len{end.upper()}") if strip.get(end) else "") or "").strip()


def _pins(value: object) -> list[int]:
    result: list[int] = []
    for token in re.split(r"[,;\s]+", str(value or "")):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", token)
        if not match:
            continue
        start, end = int(match.group(1)), int(match.group(2) or match.group(1))
        for pin in range(min(start, end), min(max(start, end), min(start, end) + 199) + 1):
            if pin not in result:
                result.append(pin)
    return result


def _connection_end(value: object, *, physical: bool = False) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    if physical:
        end = value.get("end")
        if not isinstance(end, Mapping) or any(type(end.get(key)) is not int or end[key] < 0 for key in ("idx", "unit")) or end.get("side") not in {"A", "B"}:
            return None
        result = {"end": {key: end[key] for key in ("idx", "unit", "side")}, "kind": value.get("kind")}
        if value.get("kind") == "free":
            return result
        if value.get("kind") == "splice" and value.get("spliceId"):
            return {**result, "spliceId": str(value["spliceId"]), "label": str(value.get("label") or "")}
        if value.get("kind") == "pin" and value.get("epId") and type(value.get("pin")) is int and value["pin"] > 0:
            return {**result, "epId": str(value["epId"]), "pin": value["pin"],
                    "conn": str(value.get("conn") or ""), "label": str(value.get("label") or "")}
        material = value.get("material")
        if value.get("kind") == "lug" and isinstance(material, Mapping) and (material.get("art") or material.get("name")) and value.get("crimp") in {"ferrule", "lug", "tube"}:
            return {**result, "material": {key: str(material.get(key) or "") for key in ("art", "name")}, "crimp": value["crimp"]}
        return None
    try:
        pin = int(value.get("pin"))
    except (TypeError, ValueError):
        return None
    end = str(value.get("end") or "").strip()
    if pin <= 0 or not end:
        return None
    return {"end": end, "conn": str(value.get("conn") or ""), "label": str(value.get("label") or ""), "pin": pin}


def _connections(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Wire-by-wire links «end·pin → end·pin» the generator pairs from both ends' pin lists (list order = pairing)."""
    if config.get("topologyVersion") == 1:
        raw = config.get("physicalConnections")
        if not isinstance(raw, list):
            raise ValueError("Не заданы физические соединения сложной сборки")
        result = []
        seen: set[tuple[int, int]] = set()
        for item in raw:
            if not isinstance(item, Mapping):
                raise ValueError("Некорректный физический отрезок сложной сборки")
            start = _connection_end(item.get("from"), physical=True)
            finish = _connection_end(item.get("to"), physical=True)
            if (not start or not finish or any(type(item.get(key)) is not int or item[key] < 0 for key in ("idx", "unit"))
                    or start["end"] != {"idx": item["idx"], "unit": item["unit"], "side": "A"}
                    or finish["end"] != {"idx": item["idx"], "unit": item["unit"], "side": "B"}):
                raise ValueError("Некорректные концы физического отрезка сложной сборки")
            identity = (item["idx"], item["unit"])
            if identity in seen:
                raise ValueError("Физический отрезок сложной сборки указан повторно")
            seen.add(identity)
            result.append({"idx": item["idx"], "unit": item["unit"], "wire": str(item.get("wire") or ""),
                           "from": start, "to": finish, **({"shield": True} if item.get("shield") is True else {})})
        return result
    raw = config.get("connections")
    result: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, Mapping):
            continue
        start, finish = _connection_end(item.get("from")), _connection_end(item.get("to"))
        if start and finish:
            result.append({"wire": str(item.get("wire") or ""), "from": start, "to": finish})
    return result


def _links(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Per mounting operation: own pin → the other end of the same wire, for the sketch legend."""
    physical = config.get("topologyVersion") == 1
    key = str(op.get("epId" if physical else "epKey") or "")
    if not key or not _kind(op):
        return []
    links: list[dict[str, Any]] = []
    for item in _connections(config):
        for own, peer, direction in (("from", "to", "to"), ("to", "from", "from")):
            own_end = item[own]
            matches = own_end.get("kind") == "pin" and own_end.get("epId") == key if physical else own_end["end"] == key
            if matches:
                links.append({"pin": item[own]["pin"], "wire": item["wire"], "dir": direction, "peer": item[peer]})
    return links


def _is_mm(value: object) -> bool:
    """A wire's diameter from the references (mm, a positive number); anything else is left out of the ETK."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _coax_strip_sizes(config: Mapping[str, Any], side_name: str) -> dict[str, Any]:
    """Strip sizes of one coax end for the sketch etkDrawCoax: L1–L3, L± of the БД.КОАКС connector, D1–D3 of the cable
    (СПР.КАБ, put on the end by `techcard_build.enrich_coax_diameters`)."""
    coax = config.get("coax") if isinstance(config.get("coax"), Mapping) else {}
    side = coax.get("sideB" if side_name == "B" else "sideA")
    side = side if isinstance(side, Mapping) else {}
    kind, gender = coax_connector_kind(side)
    depth = str(side.get("contactDepth") or "").strip()
    return {"cable": coax.get("cableArt") or "", "connector": side.get("article") or "",
            **({"connectorType": kind, "gender": gender} if kind else {}), **({"contactDepth": depth} if depth else {}), **{
        key: side.get(key) or "" for key in ("d1", "d2", "d3", "l1", "l2", "l3", "lPlus", "lMinus")}}


def _coax_strip_program(sizes: Mapping[str, Any], kind: str) -> dict[str, Any]:
    """Distances from the conductor tip; keep the reference dimensions unmodified.

    MA_59V059 / MA_59V065 store X/Y/Z in L3/L2/L1. Summed tolerances
    are worst-case limits, not independent replacements for the source controls.
    HFM describes final folded geometry, not an approved straight-braid cut.
    """
    def boundary(layer: str, label: str, value: str, tolerance: str) -> dict[str, str]:
        return {"layer": layer, "label": label, "value": value, "tolerance": tolerance}

    if kind in {"straight", "angled"}:
        dimensions = []
        for key in ("l3", "l2", "l1"):
            match = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(?:±\s*(\d+(?:[.,]\d+)?))?\s*(?:мм)?\s*", str(sizes.get(key) or ""))
            if not match:
                return {"boundaries": [], "source": "X = L3; Y = L2; Z = L1 (БД.КОАКС)",
                        "note": "Программа от торца не рассчитана: проверьте исходные X/Y/Z."}
            dimensions.append((_decimal(match[1]), _decimal(match[2] or "0.2")))
        (x, tx), (y, ty), (z, tz) = dimensions
        source = " · ".join(f"{name} = {_format(value)}±{_format(tol)} мм" for name, (value, tol) in zip("XYZ", dimensions))
        if not x > y > 0 or z <= 0:
            return {"boundaries": [], "source": source,
                    "note": "Программа от торца не рассчитана: требуется X > Y > 0, Z > 0; X = L3, Y = L2, Z = L1."}
        return {"source": source, "note": "От торца жилы: оболочка X+Z, оплётка Y+Z, диэлектрик Z. "
                "Допуски сумм — предельные; контролировать также исходные X/Y/Z. Отдельная ступень фольги не задана.",
                "boundaries": [boundary("dielectric", "Диэлектрик / жила", _format(z), f"±{_format(tz)}"),
                               boundary("braid", "Оплётка", _format(y + z), f"±{_format(ty + tz)}"),
                               boundary("jacket", "Оболочка", _format(x + z), f"±{_format(tx + tz)}")]}
    if kind == "bulkhead":
        return {"source": "2FA1-NXSP-C30E2 rev.B, лист 2: жила 2,7±0,1; открытый диэлектрик 1,0±0,1; "
                "до оплётки 8,5±0,2; до оболочки 13,9±0,2 мм.",
                "note": "От торца жилы. Граница фольги: 2,7+1,0 = 3,7 мм, предельное ±0,2 мм. "
                "Фольгу сохранить внутри корпуса, оплётку — снаружи насечки.",
                "boundaries": [boundary("dielectric", "Диэлектрик / жила", "2,7", "±0,1"),
                               boundary("foil", "Фольга", "3,7", "±0,2"),
                               boundary("braid", "Оплётка", "8,5", "±0,2"),
                               boundary("jacket", "Оболочка", "13,9", "±0,2")]}
    if kind == "hfm":
        return {"source": "MA_AMV003 c00, с.3–4, M4: R — край опорной втулки; v=7,85±0,2; y=5,55±0,2; "
                "w≤4,5; s=1,75±0,2; z=2,1±0,2 мм.",
                "note": "Конечная геометрия от торца после подрезки: оболочка v+s; жила v−y; фольга v−w "
                "(показан номинальный предел); отогнутая оплётка v−y+z. Допуски сумм — предельные. "
                "Не использовать начальный размер a=13 мм как конечную разделку.",
                "boundaries": [boundary("dielectric", "Диэлектрик / жила", "2,30", "±0,4"),
                               boundary("foil", "Фольга", "3,35", "минимум номинально"),
                               boundary("braid", "Отогнутая оплётка", "4,40", "±0,6"),
                               boundary("jacket", "Оболочка", "9,60", "±0,4")]}
    return {}


_FEMALE = re.compile(r"(?<![a-z])female(?![a-z])", re.IGNORECASE)
_MALE = re.compile(r"(?<![a-z])male(?![a-z])", re.IGNORECASE)


def coax_connector_kind(end: Mapping[str, Any]) -> tuple[str, str]:
    """The connector of a coax end the way the fitter names it: «SMA-Male» (the БД.КОАКС type, Male/Female capitalised) and
    the Russian half name by its contacts, «вилка» (male, pins) / «розетка» (female, sockets) — owner 17.10, the same
    words as `connector_housings.GENDER_WORD`. No type — ('', ''); a type without male/female (plug…) — no half name."""
    kind = " ".join(str(end.get("type") or "").split())
    if not kind:
        return "", ""
    gender = "розетка" if _FEMALE.search(kind) else "вилка" if _MALE.search(kind) else ""
    kind = _MALE.sub("Male", _FEMALE.sub("Female", kind))
    return kind, gender


def with_coax_connectors(op: Mapping[str, Any], config: Mapping[str, Any]) -> Mapping[str, Any]:
    """A view of a coax operation whose end fields (`coax`, `coaxB`, `coaxEnd`) name the connector type and half
    (`connectorType`, `gender`) — also an ETK issued before they were stored. Nothing to add — the same operation.
    Runs on read: the ends it adds are named by the config's end letters (`endLetters`)."""
    with end_letters(end_letters_of(config)):
        return _with_coax_connectors(op, config)


def _with_coax_connectors(op: Mapping[str, Any], config: Mapping[str, Any]) -> Mapping[str, Any]:
    fields = op.get("fields")
    if not isinstance(fields, Mapping) or not isinstance(config.get("coax"), Mapping):
        return op
    patched = dict(fields)
    for key, side in (("coax", "A"), ("coaxB", "B"), ("coaxEnd", "B" if op.get("side") == "B" else "A")):
        end = fields.get(key)
        if not isinstance(end, Mapping):
            continue
        source = _coax(config).get("sideB" if side == "B" else "sideA") or {}
        kind, gender = coax_connector_kind(source)
        add: dict[str, Any] = {}
        if kind and not end.get("connectorType"):
            add.update(connectorType=kind, gender=gender)
        depth = str(source.get("contactDepth") or "").strip()
        if depth and not end.get("contactDepth"):
            add["contactDepth"] = depth  # заглубление контакта — на эскиз «Монтаж корпуса» и у выданного ЭТК
        if add:
            patched[key] = {**end, **add}
    parts = fields.get("coaxParts")
    if isinstance(parts, Mapping) and "ends" not in parts and _coax(config).get("sideA"):
        # ТУТ / втулки экрана надеваются на оба конца — эскиз рисует каждый разделанный конец со своим разъёмом.
        patched["coaxParts"] = {**parts, "ends": [
            {**_coax_strip_sizes(config, side), "side": "А" if side == "A" else _end_b(), "pinType": str(_coax(config).get(f"side{side}", {}).get("pinType") or ""),
             "shield": coax_end_shield(_coax(config).get(f"side{side}") or {})}
            for side in ("A", "B") if _coax(config).get(f"side{side}") and op.get("side") in (side, "", None)]}
    return {**op, "fields": patched} if patched != dict(fields) else op


COAX_END_TYPES = frozenset({"coaxSupportCrimp", "coaxPin", "coaxPinCrimp", "coaxHousing", "coaxSolderShield", "coaxCapCrimp", "coaxCapScrew"})


def coax_sketch_fields(op: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
    """What the sketch of a coax operation draws (etkDraw, владелец 15.10 «эскизов нет»): an end operation — the strip
    sizes and connector of its end (`coaxEnd`); TUT cut — the piece length (`lengthKd`, also the «[L КД]» of the card);
    putting on / shrinking TUT and sleeves — the part and how many per item (`coaxParts`). Cut and strip keep theirs."""
    operation_type = str(op.get("type") or "")
    coax = _coax(config)
    if operation_type == "coaxHeat" and op.get("protective"):
        # Под прозрачной ТУТ — этикетка или (заводской номер на трубке) усаженная маркировочная трубка.
        return {"coaxProtectiveHeat": True, **({"coaxCoverOver": "tube"} if _coax_serial_tube(coax) else {})}
    if operation_type in COAX_END_TYPES:
        end = _coax_end(op, config)
        return {"coaxEnd": {**_coax_strip_sizes(config, "B" if op.get("side") == "B" else "A"),
                            "side": _side_label(op), "pinType": str(end.get("pinType") or ""),
                            "shield": coax_end_shield(end)}}
    if operation_type == "coaxCutTut":
        if _printer_mark(op):
            return {}
        if groups := _coax_protective_tubes(op, config):
            return {"coaxProtectiveTubes": [{key: _format(value) if key != "place" else value
                                             for key, value in group.items()} for group in groups],
                    "lengthKd": "; ".join(
                f"{_format(group['length'])} мм ({'центральные' if group['place'] == 'middle' else 'концевые'})"
                for group in groups)}
        length = _format(coax.get("tutLength"))
        return {"lengthKd": f"{length}мм"} if length != "0" else {}
    parts = {
        "coaxInsTut": ("tube", _coax_tut(op, coax), coax.get("tutLength")),
        "coaxHeat": ("tube", _coax_tut(op, coax), coax.get("tutLength")),
        "coaxInsSleeve": ("sleeve", coax.get("sleeveArt") or coax.get("sleeveName"), ""),
        "coaxShield": ("sleeve", coax.get("sleeveArt") or coax.get("sleeveName"), ""),
    }.get(operation_type)
    if not parts or _printer_mark(op):
        return {}
    kind, name, length = parts
    length_text = _format(length) if length else "0"
    if groups := _coax_protective_tubes(op, config):
        length_text = " / ".join(_format(group["length"]) for group in groups)
    clamp = [_side_label({"side": side}) for side in _list(op.get("clampSides"))] if operation_type == "coaxInsSleeve" else []
    return {"coaxParts": {
        "kind": kind, "name": str(name or "").strip(), "count": int(_coax_units(op)),
        "cable": str(coax.get("cableArt") or coax.get("cableName") or ""), "length": "" if length_text == "0" else length_text,
        **({"clampSides": clamp} if clamp else {}),
        **({"clampCount": len(clamp) * int(_coax_cables(config))} if clamp and _coax_cables(config) > 1 else {}),
    }}


_PUT_ON = re.compile(r"Надеть обжимную гильзу на внешнюю оболочку кабеля\.?")
_SLIDE = re.compile(r"Сдвинуть гильзу по кабелю вслед за ТУТ\.?")
_ORIENT = re.compile(r"Визуально проверить правильность ориентации гильзы[^.]*\.?")


def _clamp_put_on_text(text: str, clamp: int, total: int) -> str:
    """«Надеть» с прижимным экраном (владелец 19.10): карта INS_SLEEVE_coax говорит о гильзе; на прижимной стороне надеваются гайка
    (резьбой к разъёму), шайба и уплотнитель — на всех сторонах (карта переписана), на части (к шагу добавлена оговорка)."""
    if clamp >= total:
        text = _PUT_ON.sub("Надеть на внешнюю оболочку кабеля гайку (резьбой в сторону разъёма), затем шайбу, уплотнитель и зажимное кольцо (конус) — "
                           "в порядке по чертежу.", text)
        text = _SLIDE.sub("Сдвинуть гайку, шайбу, уплотнитель и зажимное кольцо по кабелю вслед за ТУТ, за зону разделки.", text)
        return _ORIENT.sub("Визуально проверить порядок и ориентацию деталей (гайка резьбой к разъёму, конус узкой частью к торцу), отсутствие вмятин, "
                           "повреждений резьбы и загрязнений.", text)
    return _PUT_ON.sub("Надеть обжимную гильзу на внешнюю оболочку кабеля — только на обжимную сторону; на прижимной стороне вместо неё надеть гайку "
                       "(резьбой в сторону разъёма), шайбу, уплотнитель и зажимное кольцо (конус) в порядке по чертежу.", text)


HEX_MISSING = "HEX не задан — по чертежу разъёма"
_COLLET_PIN = re.compile(r"припаянн\w*\s+центральн\w*\s+контакт\w*", re.IGNORECASE)
_PLAIN_NUMBER = re.compile(r"^\d+(?:[.,]\d+)?$")
PIN_CRIMP_CODE = "PRS_PIN_coax"


def _pin_crimped_by_own_card(op: Mapping[str, Any], config: Mapping[str, Any]) -> bool:
    """The housing's side has a centre-contact crimp on the dedicated PRS_PIN_coax card (свод 708К. 4/5). Routes still
    on the former shield-card fallback keep their wording until the saved-route correction moves them."""
    side = "B" if op.get("side") == "B" else "A"
    return any(isinstance(item, Mapping) and item.get("type") == "coaxPinCrimp"
               and ("B" if item.get("side") == "B" else "A") == side
               and (str(item.get("opNum") or "") == PIN_CRIMP_CODE
                    or str(item.get("templateId") or "").casefold().startswith("prs-pin-coax"))
               for item in config.get("ops") or [])


SHIELD_CLAMP = "прижим"


def coax_end_shield(end: Mapping[str, Any]) -> str:
    """Тип экрана конца коакс-сборки словами генератора: «прижим» (зажим, clamp), «пайка», «компрессия» (компрессионное
    кольцо — как обжим, но без HEX), «накрутка», «самообжим» (Push-On) и «корпус» (экран зажимает корпус) — без операции по экрану, иначе «обжим» (прежний тип
    по умолчанию). Как `coaxShieldKind_` в tcGenLogic.ts."""
    text = str(end.get("shield") or "").casefold()
    if re.search(r"прижим|зажим|clamp", text):
        return SHIELD_CLAMP
    if re.search(r"пайк|паян|solder", text):
        return "пайка"
    if re.search(r"компресс|compress", text):
        return "компрессия"
    if re.search(r"накру[тч]|резьб|twist", text):
        return "накрутка"
    if re.search(r"самообжим|push-?on", text):
        return "самообжим"
    if re.search(r"корпус", text):
        return "корпус"  # микро-коакс (MHF, U.FL): экран зажимает корпус разъёма — без гильзы и HEX (владелец 19.10)
    return "обжим"


def coax_crimp_hex(config: Mapping[str, Any]) -> list[dict[str, str]]:
    """HEX матрицы обжима втулки экрана по концам коакс-сборки (владелец 16.10): `crimpHex` конца — из БД.КОАКС пары
    «разъём × кабель» (workflows.techcard_build), пусто — «HEX не задан — по чертежу разъёма», никогда не догадка."""
    coax = _coax(config)
    result = []
    for key, label in (("sideA", "А"), ("sideB", _end_b())):
        end = coax.get(key)
        if not isinstance(end, Mapping) or not str(end.get("article") or "").strip():
            continue
        if coax_end_shield(end) != "обжим":
            # HEX есть только у обжимного экрана: у прижимного и паяного нет гильзы под матрицу — значение в базе не читается (владелец 19.10).
            continue
        value = str(end.get("crimpHex") or "").strip()
        if value and _PLAIN_NUMBER.match(value):
            value += " мм"
        result.append({"side": label, "connector": str(end.get("article") or "").strip(), "hex": value})
    return result


_DEPTH_NOMINAL = re.compile(r"^(.*?)\s*\(номинал\)$")


def _depth_phrase(value: Any) -> str:
    """«0,38…1,14» → «0,38…1,14 мм»; «не менее 2,50» → «не менее 2,50 мм»; «9,14 (номинал)» → «9,14 мм (номинал)»
    (владелец 20.10: односторонний предел и номинал пишутся как есть, единица — после числа)."""
    text = str(value or "").strip()
    nominal = _DEPTH_NOMINAL.match(text)
    return f"{nominal.group(1)} мм (номинал)" if nominal else f"{text} мм"


def _vswr_scope(control: Mapping[str, Any] | None) -> str:
    """How many units of the batch the check measures, as the step says it; no setting — nothing (text as before)."""
    mode = control.get("mode") if isinstance(control, Mapping) else None
    if mode == "all":
        return ("контроль сплошной — каждое изделие партии"
                + ("; паспорт по ВАЦ на каждое изделие по заводскому номеру" if control.get("passport") else ""))
    if mode == "sample":
        every = control.get("every")
        return f"контроль выборочный: первое изделие партии и далее каждое {every}-е (1 из {every})"
    return ""


# Assembly VSWR method (СТО ФРАК-002-2026, 12.3; СТО ФРАК-003-2026, 5.8.1 (КСВН; прежний 4.8.16) «с двух концов»): a two-port sweep gives
# S11 from side А and S22 from side Б; a one-port check with a matched load is only the agreed fallback. Warm-up —
# РЭ ч. 1, табл. 17.
VSWR_METHOD = "СТО ФРАК-002-2026"
VSWR_TWO_ENDS = "с двух концов (S11 — сторона А, S22 — сторона Б)"
VSWR_WARMUP = "не менее 40 мин"

# Torque of the item's connectors mated to the ВАЦ bench — only a documented number, never a shop one (owner 04.12.2026).
# СТО ФРАК-002-2026 ред. 3, прил. Б (Planar РЭ ч. 1 п. 4.5, 4.6; РЭ АКМ п. 6.3.3): N — 1,1–1,5 Н·м; any joint with an SMA
# connector — 0,56 Н·м (the SMA series limit; 10.4.1 п. 3; RP-SMA too — the same 1/4"-36 nut and body, only the pin and
# socket swapped, coordinator 04.12.2026); precision 3,5 / 2,92 / 2,4 мм mated with each other — 0,8–1,0 Н·м; BNC —
# bayonet to the lock; TNC — by the maker's documentation. Snap-on series (MCX, SMB, FAKRA…) are not tightened. Any
# other threaded series (UHF, F, СР-50, SSMC…) has no documented number — the maker's
# documentation. The БД.КОАКС connector rows carry no torque column (04.12.2026), so nothing is read from them.
TORQUE_BY_MAKER = "по документации изготовителя разъёма"
VSWR_TORQUE = f"SMA — 0,56 Н·м; N — 1,1–1,5 Н·м; прочие — {TORQUE_BY_MAKER}"
# The line the builder wrote before 04.12.2026 and the seed CTRL_VSWR_coax (and the production template delivered from it)
# still carries — SMA 0,8–1,0 contradicts прил. Б. In a coaxVswr card it, like the generic line, becomes the torque of
# the assembly's own connectors.
VSWR_TORQUE_LEGACY = "N — 1,1–1,5 Н·м; 3,5 мм и SMA — 0,8–1,0 Н·м"
_TORQUE_SERIES = (
    (re.compile(r"^(?:RP-)?SMA\b", re.IGNORECASE), "0,56 Н·м"),
    (re.compile(r"^N\b"), "1,1–1,5 Н·м"),
    (re.compile(r"^(?:3[.,]5|2[.,]92|2[.,]4)\s*mm\b", re.IGNORECASE), "0,8–1,0 Н·м (в паре с SMA 0,56 Н·м)"),
    (re.compile(r"^BNC\b", re.IGNORECASE), "байонет до фиксации"),
    (re.compile(r"^(?:MCX|MMCX|SMB|SSMB|SMP|Fakra|HFM|MHF\d*|U\.FL|QMA)\b", re.IGNORECASE), "до фиксации защёлки"),
)


def _torque_series(kind: str) -> str:
    """«SMA-male R/A» → «SMA», «RP-SMA-female» → «RP-SMA», «2.92mm-male» → «2,92 мм»."""
    series = re.sub(r"[-\s]+(?:male|female|plug|jack)\b.*$", "", kind, flags=re.IGNORECASE).strip()
    return re.sub(r"^(\d)[.,](\d+)\s*mm$", r"\1,\2 мм", series, flags=re.IGNORECASE)


def vswr_torque(config: Mapping[str, Any]) -> str:
    """The torque line of the «Подключить к ВАЦ» step for the assembly's own connector series (side А, then Б):
    «SMA — 0,56 Н·м», «SMA — 0,56 Н·м; TNC — по документации изготовителя разъёма». No connector type known — the
    generic прил. Б line `VSWR_TORQUE`."""
    coax = _coax(config)
    parts: list[str] = []
    for key in ("sideA", "sideB"):
        end = coax.get(key)
        kind = coax_connector_kind(end)[0] if isinstance(end, Mapping) else ""
        if not kind:
            continue
        value = next((torque for pattern, torque in _TORQUE_SERIES if pattern.search(kind)), TORQUE_BY_MAKER)
        line = f"{_torque_series(kind) or kind} — {value}"
        if line not in parts:
            parts.append(line)
    return "; ".join(parts) or VSWR_TORQUE


def _norm_text(value: object) -> str:
    """A computed КСВН norm as the shop writes it — two decimals, «2,00», «1,45» (it is a 0,05 step, owner 01.12.2026)."""
    return format(_decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f").replace(".", ",")


def _band_step(end: Mapping[str, Any]) -> str:
    """« до 3 ГГц» — a connector КСВН taken from its «КСВН по полосам» step (owner 01.12.2026); the single «КСВ» — ''."""
    step = end.get("vswrBand")
    return f" до {_format(step.get('toGhz'), 3)} ГГц" if isinstance(step, Mapping) and step.get("toGhz") is not None else ""


def _cable_reflection_part(norm: Mapping[str, Any]) -> str:
    """«кабель BS1889 RL ≥ 20 дБ» — the cable's reflection term of the norm (variant (б), owner 02.12.2026): its maker's
    article (else its name) and return loss; a cable card without RL adds no term — ''."""
    cable = norm.get("cable") if isinstance(norm.get("cable"), Mapping) else {}
    if cable.get("returnLossDb") is None:
        return ""
    label = str(cable.get("article") or cable.get("name") or "").strip()
    return f"кабель {label} RL ≥ {_format(cable['returnLossDb'], 2)} дБ".replace("  ", " ")


def vswr_step(norm: Mapping[str, Any], control: Mapping[str, Any] | None = None) -> tuple[str, str]:
    """(text, tolerance) of the «Контроль КСВН» step from the assembly's `coaxVswrNorm`: «Измерить КСВН с двух концов
    (S11 — сторона А, S22 — сторона Б) в полосе 1…6000 МГц, метод — по СТО ФРАК-002-2026. Норма ≤ 2,06 (по
    комплектующим: SMA-C174P ≤1,43; SMA-C316F ≤1,41).» — with a cable return loss also «…; кабель BS1889 RL ≥ 20 дБ».
    Norm not defined (no КСВ of a connector) or not computed ({} — no
    references) — the reason, and the decision is ОТК's; never a default norm. `control` (generator «Контроль КСВН»)
    adds which units of the batch are measured: «…; контроль выборочный: первое изделие партии и далее каждое 50-е
    (1 из 50)»."""
    scope = _vswr_scope(control)
    method = f"метод — по {VSWR_METHOD}" + (f"; {scope}" if scope else "")
    if not norm:
        return (f"Измерить КСВН {VSWR_TWO_ENDS}, {method}; норма не рассчитана — нет данных справочников, решение "
                "принимает ОТК."), "решение ОТК"
    band = _list(norm.get("bandMhz")) + [None, None]
    start = _format(band[0] if band[0] is not None else 1, 2)
    band_text = (f"в полосе {start}…{_format(band[1], 2)} МГц" if band[1]
                 else f"в полосе от {start} МГц (верхняя граница не определена — нет «Частота до» у разъёмов и кабеля)")
    head = f"Измерить КСВН {VSWR_TWO_ENDS} {band_text}, {method}"
    if norm.get("source") == "customer" and norm.get("vswrMax") is not None:
        # Норма заказчика (технолог, владелец 23.10) — приёмка по ней в её полосе; по комплектующим — справочно.
        maximum = _format(norm["vswrMax"], 3)
        basis = str(norm.get("basis") or "").strip()
        components = norm.get("components") if isinstance(norm.get("components"), Mapping) else {}
        if components.get("status") == "ok" and components.get("vswrMax") is not None:
            reference = f"по комплектующим ≤ {_norm_text(components['vswrMax'])} — справочно"
        else:
            reference = ("по комплектующим норма не определена"
                         + (f" ({components['reason']})" if components.get("reason") else "") + " — справочно")
        text = (f"{head}. Норма заказчика ≤ {maximum} в полосе {start}…{_format(band[1], 2)} МГц"
                + (f" ({basis})" if basis else "") + f"; {reference}.")
        return text, f"≤ {maximum}"
    if norm.get("status") != "ok" or norm.get("vswrMax") is None:
        reason = str(norm.get("reason") or "нет данных разъёмов")
        return f"{head}; норма не определена — {reason}, решение принимает ОТК.", "решение ОТК"
    maximum = _norm_text(norm["vswrMax"])
    parts = "; ".join([f"{end.get('article')} ≤{_format(end.get('vswr'), 2)}" + _band_step(end)
                       for end in _list(norm.get("ends")) if isinstance(end, Mapping)]
                      + [part for part in (_cable_reflection_part(norm),) if part])
    text = f"{head}. Норма ≤ {maximum}" + (f" (по комплектующим: {parts})" if parts else "") + "."
    if norm.get("s21Db") is not None and band[1]:
        text += f" Справочно: затухание S21 на {_format(band[1], 2)} МГц ≈ {_format(norm['s21Db'], 2)} дБ."
    return text, f"≤ {maximum}"


def _hex_phrase(items: list[Mapping[str, str]]) -> str:
    """«HEX 5,41 мм» — один размер на все концы; иначе по концам: «А (S-111F) — HEX 5,41 мм; В (N-111F) — HEX не
    задан — по чертежу разъёма»."""
    values = {item["hex"] for item in items}
    if len(values) <= 1:
        value = next(iter(values), "")
        return f"HEX {value}" if value else HEX_MISSING
    return "; ".join(f"{item['side']} ({item['connector']}) — " + (f"HEX {item['hex']}" if item["hex"] else HEX_MISSING)
                     for item in items)


# Operations that may carry the chosen rotary machine (`machine`): coax and any cable cut with stripping on the rotor.
ROTARY_CUTS = frozenset({"coaxCut", "cutWireStrip"})


def _coax_machine(op: Mapping[str, Any]) -> dict[str, str]:
    """The rotary machine the technologist chose for cutting coax with stripping (generator, owner 14.10): model,
    inventory number and name from БД.ОБ, and the id of its equipment model when the references know it
    (workflows/techcard_build.enrich_equipment); {} — no choice (the card's equipment stays as it is). A cable cut with
    stripping on the rotor (`cutWireStrip`, card CUT_COAX+…strip) carries it too: the generator picks it by cable Ø."""
    machine = op.get("machine")
    if op.get("type") not in ROTARY_CUTS or not isinstance(machine, Mapping) or not str(machine.get("model") or "").strip():
        return {}
    chosen = {key: str(machine.get(key) or "").strip() for key in ("model", "inventory", "name")}
    if str(machine.get(EQUIPMENT_ID) or "").strip():
        chosen[EQUIPMENT_ID] = str(machine[EQUIPMENT_ID]).strip()
    return chosen


# A rotary cut-and-strip machine in a card's equipment («BZW-886+Q2 | Станок резки провода с роторной зачисткой мал.»).
_ROTARY_MACHINE = re.compile(r"роторн", re.IGNORECASE)


def _machine_tooling(tooling: list[dict[str, Any]], machine: Mapping[str, str]) -> list[dict[str, Any]]:
    """The chosen machine wins over the card's list: of the rotary machines in «Оборудование» only the chosen one stays
    (the card CUT_COAX+…strip lists both, «мал.» and «больш.»); a card without it gets it in place of its rotary machine
    (or at the end of «Оборудование»). The equipment rows are renumbered."""
    model = machine["model"].casefold()
    model_id = machine.get(EQUIPMENT_ID) or ""
    own = lambda tool: tool["section"] == "Оборудование" and (
        bool(model_id and tool.get(EQUIPMENT_ID) == model_id) or model in tool["name"].casefold()
        or bool(machine["inventory"] and tool["inventory_number"] == machine["inventory"]))
    rotary = lambda tool: tool["section"] == "Оборудование" and bool(_ROTARY_MACHINE.search(tool["name"]))
    chosen = {
        "section": "Оборудование", "number": "", "name": " | ".join(part for part in (machine["model"], machine["name"]) if part),
        "inventory_number": machine["inventory"], "program": "", "parameters": "", "norm": "", "unit": "",
        **({EQUIPMENT_ID: model_id} if model_id else {}), **_origin(PICKED_LINE),
    }
    has_own = any(own(tool) for tool in tooling)
    result: list[dict[str, Any]] = []
    placed = has_own
    for tool in tooling:
        if own(tool):
            result.append({**tool, EQUIPMENT_ID: model_id} if model_id else tool)
        elif not rotary(tool):
            result.append(tool)
        elif not placed:
            result.append({**chosen, "program": tool["program"], "parameters": tool["parameters"]})
            placed = True
    if not placed:
        last = max((index for index, tool in enumerate(result) if tool["section"] == "Оборудование"), default=len(result) - 1)
        result.insert(last + 1, chosen)
    number = 0
    for index, tool in enumerate(result):
        if tool["section"] == "Оборудование":
            number += 1
            result[index] = {**tool, "number": str(number)}
    return result


def _fields(op: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
    operation_type = str(op.get("type") or "")
    fields: dict[str, Any] = {}
    if operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"}:
        cut_wires = _wires(op, config)
        fields["cutTolerance"] = _cut_tolerance(op, [length for length, _ in _cut_lengths(cut_wires)])
        fields["lengthKd"] = _length_kd(cut_wires)
    if str(op.get("opNum") or "") == "INS_TUT_long":
        # Монтаж длинной трубки (правила 4): рисунок листа берёт длину и материал трубки отсюда (рукав — wrap*, слой ТУТ — tubeLen / tut*).
        length = _decimal(op.get("wrapLen") or op.get("tubeLen"))
        name = str(op.get("wrapName") or op.get("wrapArt") or op.get("tutName") or op.get("tutArt") or "").strip()
        if length > 0:
            fields["tubeLen"] = _format(length)
        if name:
            fields["tubeName"] = name
    strip = config.get("strip") if operation_type == "cutWire" else op.get("strip") if operation_type in {"cutWireStrip", "cutWireCrimp", "stripCable"} else None
    if isinstance(strip, Mapping):
        fields["strip"] = {"a": bool(strip.get("a")), "b": bool(strip.get("b")), "lenA": strip.get("lenA") or "", "lenB": strip.get("lenB") or ""}
        # Кабель в оболочке (владелец 15.10): кроме оболочки (lenA/lenB) зачищаются жилы — под обжим или пайку. Коаксиал
        # под пайку (генератор G4, 17.12): ещё оплётка от торца (braidA/braidB), жилы — диэлектрик; нет поля — как раньше.
        for key in ("coreA", "coreB", "braidA", "braidB"):
            if key in strip:
                fields["strip"][key] = str(strip.get(key) or "")
        if operation_type == "cutWireCrimp" and op.get("tin"):
            # Свободный конец станок зачищает и лудит: без своей длины у операции — длина зачистки под лужение.
            end = "a" if op.get("side") == "B" else "b"
            fields["strip"][end] = True
            fields["strip"][f"len{end.upper()}"] = fields["strip"][f"len{end.upper()}"] or _tin_strip_length(config, end)
    # Скрутка экрана многожильного кабеля (10.12.2026): куда экран — изолировать, на корпус или на контакт; выбор в
    # распиновке генератора, строка «Экран» в параметрах операции.
    shield_note = op.get("shieldNote") if operation_type == "stripCable" else None
    if isinstance(shield_note, str) and shield_note.strip():
        fields["shield"] = {"note": shield_note.strip()[:200]}
    if operation_type == "twist":
        twist = config.get("twist") if isinstance(config.get("twist"), Mapping) else {}
        wires = config.get("wires") or []
        pairs = []
        # Свивка ветви или группы сростков (генератор, 17.10) — только свои пары (`twistPairs`), шаг — общий, формы.
        own = op.get("twistPairs")
        for index, pair in enumerate(own if isinstance(own, list) and own else twist.get("pairs") or []):
            names = [str(wires[item].get("art") or wires[item].get("name") or "") for item in pair if 0 <= item < len(wires)]
            if names:
                pairs.append(f"{index + 1}) {' + '.join(names)}")
        fields["twist"] = {"pitch": twist.get("pitch") or "", "pairs": "\n".join(pairs), "count": len(pairs) or 1}
    if operation_type == "coaxCut":
        # Длина реза кабеля (с припуском) — в «Общие» шапки, допуск — по ней же, как у провода.
        coax_data = config.get("coax") if isinstance(config.get("coax"), Mapping) else {}
        length = _format(coax_data.get("cableLength"))
        if length != "0":
            fields["lengthKd"] = f"{length}мм"
            fields["cutTolerance"] = _cut_tolerance(op, [_decimal(length)])
    if operation_type == "coaxStrip":
        # Размеры разделки стороны для эскиза etkDrawCoax_: L1–L3 — разъёма (БД.КОАКС), D1–D3 — кабеля (СПР.КАБ).
        fields["coax"] = _coax_strip_sizes(config, "B" if op.get("side") == "B" else "A")
    if operation_type == "coaxCut" and isinstance(op.get("stripSides"), list):
        # Резка с разделкой на роторном станке (владелец 14.10): размеры разделки обоих концов — в эскиз операции;
        # голый конец без разъёма размеров не имеет.
        if "A" in op["stripSides"]:
            fields["coax"] = _coax_strip_sizes(config, "A")
        if "B" in op["stripSides"]:
            side_b = _coax_strip_sizes(config, "B")
            if side_b["connector"]:
                fields["coaxB"] = side_b
    if operation_type == "coaxCut" and _coax(config).get("fakraCutStrip"):
        fields["coaxStripSides"] = op.get("stripSides", [])
        for key, side_key in (("coax", "sideA"), ("coaxB", "sideB")):
            end = _coax(config).get(side_key) or {}
            if key in fields and end.get("kind") in {"straight", "angled"}:
                fields[key]["dimensionOrder"] = "XYZ"
            elif key in fields and end.get("kind") in {"hfm", "bulkhead"}:
                # These dimensions use the manufacturer's own bases, not three ascending distances from the tip.
                fields[key]["dimensionOrder"] = "HFM" if end["kind"] == "hfm" else "Amphenol"
            if key in fields and "dimensionOrder" in fields[key]:
                fields[key]["stripProgram"] = _coax_strip_program(fields[key], end["kind"])
    if operation_type == "coaxCut" and _coax(config).get("lengthBasis") == "finished":
        fields.update({"finishedLength": _coax(config).get("finishedLength"), "lPlusA": _coax(config).get("lPlusA"),
                       "lPlusB": _coax(config).get("lPlusB"), "cutTolerance": "0…+5 мм", "drawingTolerance": "0…+10 мм"})
    if op.get("marks") and operation_type.startswith("coax"):
        fields["coaxMarks"] = deepcopy(op["marks"])
        if operation_type == "coaxCutTut" and (_printer_mark(op) or any(
            _MARK_SERIAL_TOKEN.search(str(mark.get("text") or "")) for mark in _mark_items(op)
        )):
            fields["marks"] = _coax_mark_rows(op, config)
    if operation_type == "coaxCutTut" and _printer_mark(op) and isinstance(serial := _coax(config).get("serial"), Mapping):
        # «Заводской номер на изделии» (владелец 27.11): шаблон FRX.<проект>.<изделие>.{№} и изделие в номере
        # (designation; счётчик — на проект и изделие) — согласованно, их читает печать и выдача номера (production);
        # носитель, профиль этикетки и QR-код.
        template = str(serial.get("template") or "")
        designation = str(serial.get("designation") or serial.get("product") or "")
        fields["serial"] = {"template": template, "designation": designation, **{
            key: deepcopy(serial[key]) for key in ("productKind", "carrier", "qr", "profile", "tubeLengthMm") if key in serial}}
    if operation_type == "coaxInsSleeve" and _coax(config).get("fakraCutStrip"):
        end = _coax_end(op, config)
        if end.get("kind") in {"straight", "angled"}:
            fields["coaxFakraPrep"] = end["kind"]
    if op.get("connColor"):
        fields["connColor"] = deepcopy(op["connColor"])
    if (laser := _laser_mark(op)) is not None:
        fields["laserMark"] = deepcopy(dict(laser))  # карта станка ОБ.019 читает поле как есть
    if (media := _mark_media(op)) is not None:
        fields["markMedia"] = deepcopy(dict(media))
    fields.update(coax_sketch_fields(op, config))
    if operation_type == "coaxShield":
        hexes = coax_crimp_hex(config)
        if not hexes and any(coax_end_shield(end) == "компрессия" for end in (_coax(config).get(k) for k in ("sideA", "sideB")) if isinstance(end, Mapping)):
            fields["compression"] = True  # только компрессионные разъёмы: матрицы HEX нет, ЭТК говорит про компрессионный инструмент
        else:
            fields["crimpHex"] = hexes
    if operation_type == "coaxHousing" and (depth := str(_coax_end(op, config).get("contactDepth") or "").strip()):
        fields["contactDepth"] = depth  # заглубление контакта от торца корпуса (БД.КОАКС) — в шаг «Контроль» карты
    if operation_type == "coaxVswr":
        # Норма КСВН по комплектующим (владелец 22.10, справочники дописывают `coax.vswrNorm`); {} — не рассчитана.
        norm = _coax(config).get("vswrNorm")
        fields["coaxVswrNorm"] = deepcopy(dict(norm)) if isinstance(norm, Mapping) else {}
        control = vswr_control(_coax(config).get("vswrControl"))
        if control:
            fields["coaxVswrControl"] = control  # сплошной или выборочный контроль (генератор, владелец 22.10)
    if operation_type == "coaxHousing" and "цанг" in str(_coax_end(op, config).get("pinType") or "").casefold():
        # Цанговый центральный контакт (владелец 16.10): пайки пина не было — карта корпуса не говорит «припаянный».
        fields["collet"] = True
    elif operation_type == "coaxHousing" and _pin_crimped_by_own_card(op, config):
        # Свод 708К. 4/5: контакт этой стороны обжат своей операцией PRS_PIN_coax — корпус не говорит «припаянный».
        fields["crimpedPin"] = True
    machine = _coax_machine(op)
    if machine:
        fields["machine"] = machine
    if operation_type.startswith("coax") and op.get("noTooling"):
        fields["noTooling"] = True
    if (operation_type == "insMark" or _kd_print(op) or _kit_mark_print(op)) and _kd_marks(_mark_items(op)):
        fields["marks"] = _mark_rows(op, config)
        # Правила генератора 5 (G5): фаза меток пишется в лист — иначе «Печать маркировки» по слову «Установка» в названии карты
        # читается как монтаж и велит надевать метки. Карты прежних правил сохраняют прежний вид листа.
        if _sheet_rules(config) and op.get("markPhase") in {"print", "install"}:
            fields["markPhase"] = op["markPhase"]
    elif _mark_fit(op):
        # Its own key, not `marks`: label printing and serial numbers read `marks` of every operation, and these labels are
        # already there in the print operation — the fitting table must not count them a second time.
        fields["markPlaces"] = _mark_rows(op, config)
    wires = _wires(op, config)
    if _kind(op) or operation_type in {"cutWire", "cutWireStrip", "cutWireCrimp"}:
        pin_values = op.get("pins") if isinstance(op.get("pins"), list) else []
        fields["wires"] = [{
            "name": str(wire.get("name") or ""), "art": str(wire.get("art") or ""),
            "qty": float(_number(wire.get("qty"), Decimal(1))), "length": wire.get("length") or "",
            "pins": _pins(pin_values[index]) if _kind(op) and index < len(pin_values) else [],
            **{key: float(wire[key]) for key in ("outerDiameter", "conductorDiameter") if _is_mm(wire.get(key))},
        } for index, wire in enumerate(wires)]
        if any(item["pins"] for item in fields["wires"]):
            fields["pinout"] = True
    links = _links(op, config)
    if links:
        fields["links"] = links
    terminal_norm = op.get("terminalNorm")
    if isinstance(terminal_norm, Mapping):
        for source, target in (("applicator", "applicator"), ("crimpHeight", "crimpHeight"), ("pullForce", "pullForce"), ("bySection", "crimpBySection")):
            if source in terminal_norm:
                fields[target] = deepcopy(terminal_norm[source])
    # Обе стороны с разными терминалами: станку нужны оба аппликатора, нормы — по сторонам. Один терминал — нормы те же.
    terminal_norm_b = op.get("terminalNormB")
    if isinstance(terminal_norm_b, Mapping) and _endpoint_b(op) and _terminal(_side_b_op(op)) != _terminal(op):
        for key in ("applicator", "crimpHeight", "pullForce"):
            value_a, value_b = str(fields.get(key) or ""), str(terminal_norm_b.get(key) or "")
            if key == "applicator" and value_b and value_b != value_a:
                fields[key] = f"{value_a}/{value_b}"
            elif key != "applicator" and (value_a or value_b) and value_b != value_a:
                fields[key] = f"{value_a or NOT_SET} (А) / {value_b or NOT_SET} ({_end_b()})"
    crimp_ends = _crimp_ends(op, fields, wires)
    if crimp_ends:
        fields["crimpEnds"] = crimp_ends
    fields.update(_shape_fields(op))
    return fields


NOT_SET = "не задано"
# references.technology NO_DATA_MARK: the terminal is not in БД.ТЕР — on a contact's spec line that is «не задано».
_NO_DATA = "⚠ НЕТ ДАННЫХ"
# A section outside the maker's table (owner 10.12.2026): the norm is calculated — `bySection` rows and `crimpEnds`
# entries carry what was calculated and how (`techcard_build._enrich_side`); none of the keys on a maker's norm.
CALCULATED_NOTE_KEYS = ("crimpHeightNote", "pullForceNote")
# The words of the terminal-norm warnings the generator's «Проверка» recognises (`tcGenCheck.ts`); one copy shared with
# the frontend in `frontend/src/terminalNormWarnings.json` (contract test `test_terminal_norm_warning_contract.py`).
MISSING_TERMINAL_NORM = "нет нормы терминала"
CALCULATED_TERMINAL_NORM = "норма терминала"
CALCULATED_TERMINAL_MARK = CALCULATED_MARK
SUMMED_TERMINAL_MARK = SUMMED_MARK  # several wires in one contact, the height is for their copper together (`techcard_build._enrich_side`)


def _calculated_notes(fields: Mapping[str, Any], key: str) -> str:
    """The notes `key` of the crimp entries (`shared.crimp_norm.notes_text`)."""
    return notes_text(fields.get("crimpEnds"), key)


def _wire_group(labels: Sequence[str]) -> str:
    """One name for the wires a contact crimps: the wire itself, or the words the colours of one grade share
    («НВ4 0,2 белый», «НВ4 0,2 зелёный» → «НВ4 0,2»); nothing in common — «N проводов»."""
    names = list(dict.fromkeys(label.strip() for label in labels if label.strip()))
    if len(names) <= 1:
        return names[0] if names else ""
    common: list[str] = []
    for column in zip(*(name.split() for name in names)):
        if any(word != column[0] for word in column):
            break
        common.append(column[0])
    return " ".join(common) or _wires_text(len(names))


def _crimp_ends(
    op: Mapping[str, Any], fields: Mapping[str, Any], wire_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Crimp spec of every contact the operation crimps, per end and wire section — for the contact's line in
    «Комплектующие» and the per-end header chips: ends A/B (one entry for both when the contact and its norms match),
    wires and section, applicator, crimp height, pull force, strip. Several wires in one contact are one entry («2×20 AWG»). An empty value is not in БД.ТЕР («не задано»); `gap` —
    why the base's cells give this wire nothing: who reads the entries must not take a neighbour's number for it."""
    operation_type = str(op.get("type") or "")
    if operation_type not in CRIMP_TYPES:
        return []
    sides = [("B" if op.get("side") == "B" else "A", op, op.get("terminalNorm"))]
    if _endpoint_b(op):
        sides.append(("B", _side_b_op(op), op.get("terminalNormB")))
    if not any(isinstance(norm, Mapping) for _, _, norm in sides):
        return []
    wires = [str(wire.get("art") or wire.get("name") or "") for wire in wire_rows]
    strip = fields.get("strip") if isinstance(fields.get("strip"), Mapping) else {}
    entries: list[dict[str, Any]] = []
    for end, side_op, norm in sides:
        art = _terminal(side_op)
        if not art:
            continue
        norm = norm if isinstance(norm, Mapping) else {}
        rows = [item for item in norm.get("bySection") or [] if isinstance(item, Mapping)]
        machine_strip = str(strip.get(f"len{end}") or "").strip() if strip.get(end.lower()) else ""
        common_applicator = str(norm.get("applicator") or "")
        common_applicator = "" if common_applicator == _NO_DATA else common_applicator
        for item in rows or [None]:
            row = item or {}
            applicator = str(row.get("applicator") or common_applicator)
            if operation_type == "cutWireCrimp" and applicator:
                applicator = _machine_applicator(applicator)
            listed = row.get("wires")
            section_wires = listed if isinstance(listed, list) else wires if len(rows) <= 1 else []
            entries.append({
                "ends": [end], "art": art, "name": str(_endpoint(side_op).get("termName") or ""),
                "wire": _wire_group([str(value) for value in section_wires]), "section": str(row.get("section") or ""),
                "applicator": applicator,
                "crimpHeight": str((row if item else norm).get("crimpHeight") or ""),
                "pullForce": str((row if item else norm).get("pullForce") or ""),
                "strip": machine_strip or str(row.get("strip") or ""),
                # Calculated outside the maker's table (owner 10.12.2026) — the card says so beside the value.
                **{key: str(row[key]) for key in CALCULATED_NOTE_KEYS if row.get(key)},
                **({"gap": str((row if item else norm)["gap"])} if (row if item else norm).get("gap") else {}),
            })
    merged: list[dict[str, Any]] = []
    for entry in entries:
        twin = next((item for item in merged if {**item, "ends": [], "name": ""} == {**entry, "ends": [], "name": ""}), None)
        if twin:
            twin["ends"].extend(end for end in entry["ends"] if end not in twin["ends"])
        else:
            merged.append(entry)
    return merged


def _placeholder_map(
    op: Mapping[str, Any], config: Mapping[str, Any], previous: str, result: str,
    wire_data: Mapping[str, Any], fields: Mapping[str, Any],
) -> dict[str, str]:
    endpoint = _endpoint(op)
    endpoint_side = {
        "termName": endpoint.get("termName") or "", "termArt": endpoint.get("termArt") or "",
        "termQty": _term_count(op, config), "connName": endpoint.get("connName") or "",
        "connArt": endpoint.get("connArt") or "", "connQty": _term_count(op, config),
    }
    side_a = endpoint_side if endpoint and op.get("side") != "B" else config.get("sideA") or {}
    side_b = endpoint_side if endpoint and op.get("side") == "B" else config.get("sideB") or {}
    endpoint_b = _endpoint_b(op)
    if endpoint_b:
        side_b = {**endpoint_side, **{key: endpoint_b.get(key) or "" for key in ("termName", "termArt", "connName", "connArt")}}
    values = {
        "index": config.get("assemblyIndex") or "", "name": config.get("assemblyName") or "",
        "wire_name": wire_data.get("name") or "", "wire_art": wire_data.get("art") or "",
        "wire_qty": wire_data.get("qty") or "", "length": wire_data.get("length") or "",
        "semifinished": previous, "result": result, "op_num": op.get("opNum") or "",
        "t_prep": op.get("tPrep") or "", "t_op": op.get("tOp") or "", "t_machine": op.get("tMachine") or "",
        # «[L КД] мм» в шаблоне: число без своей единицы, иначе «20мм мм».
        "tolerance": fields.get("cutTolerance") or "", "length_kd": re.sub(r"\s*мм$", "", str(fields.get("lengthKd") or "")),
    }
    for suffix, side in (("a", side_a), ("b", side_b)):
        for field in ("termName", "termArt", "termQty", "connName", "connArt", "connQty"):
            values[f"{re.sub(r'(?<!^)(?=[A-Z])', '_', field).lower()}_{suffix}"] = side.get(field) or ""
    return {PLACEHOLDERS[key]: str(value) for key, value in values.items()}


# Combined operation cards («резка + опрессовка», «резка с разделкой + маркировка», «резка коаксиала + разделка») list
# only the cutting defects, while the operation also crimps / marks / strips. Their ETK adds the defects of the card
# that performs that transition on its own, as labelled groups.
COMBINED_DEFECTS = (
    (re.compile(r"\+\d*crimp", re.IGNORECASE), "PRS_TERMINAL_auto", "Опрессовка"),
    (re.compile(r"\+tin\b", re.IGNORECASE), "SDR_tin", "Лужение"),
    (re.compile(r"\+\d*mark", re.IGNORECASE), "INS_MARK", "Маркировка"),
    (re.compile(r"^CUT_COAX\+\d*strip", re.IGNORECASE), "STRIP_COAX_auto", "Разделка коаксиала"),
)
_DEFECT_INTRO = re.compile(r"^(типовые дефекты|в соответствии|согласно)", re.IGNORECASE)
_DEFECT_GROUP = re.compile(r"^\d+[.)]\s*([^:;]{2,120}?)\s*:\s*$")


def _labelled_defects(text: str, label: str) -> str:
    """The component card's defects without its intro, every group titled «<label> — …»."""
    lines: list[str] = []
    for source in text.replace("\r", "").split("\n"):
        line = source.strip()
        if not line:
            continue
        if _DEFECT_INTRO.match(line):
            head, colon, rest = line.partition(":")
            # «ТИПОВЫЕ ДЕФЕКТЫ (NG): a; b» carries the list after the colon; «… считаются:» is only a lead-in.
            if colon and rest.strip() and "(" in head:
                lines.append(rest.strip())
            continue
        group = _DEFECT_GROUP.match(line)
        if group:
            title = group.group(1)
            lines.append(f"{label} — {title[:1].lower()}{title[1:]}:")
            continue
        lines.append(line)
    if not lines:
        return ""
    if not (lines[0].startswith(f"{label} — ") and lines[0].endswith(":")):
        lines.insert(0, f"{label}:")
    return "\n".join(lines)


_DEFECT_CRITERIA = re.compile(r"^критерии, метод контроля", re.IGNORECASE)


def _combined_defects(code: str, defects: str, cards_by_code: Mapping[str, OperationCardTemplate]) -> str:
    parts = [defects.rstrip()] if defects.strip() else []
    for pattern, component, label in COMBINED_DEFECTS:
        card = cards_by_code.get(component)
        if not pattern.search(code) or card is None or not card.defects.strip():
            continue
        extra = _labelled_defects(card.defects, label)
        if extra:
            parts.append(extra)
    if len(parts) < 2:
        return "\n".join(parts)
    # Every СТО card ends with «Критерии, метод контроля и действие — по СТО…»: a combined card says it once, at the end
    # (owner 24.10: no repeats in the ETK).
    lines, criteria = [], []
    for line in "\n".join(parts).split("\n"):
        if _DEFECT_CRITERIA.match(line.strip()):
            if line.strip() not in criteria:
                criteria.append(line.strip())
            continue
        lines.append(line)
    return "\n".join(lines + criteria)


# Мерительный инструмент, которым шаг карты велит мерить, а в перечне инструмента карты его нет (шаблоны резки
# SUPPLYMAP: «…длину зачистки штангенциркулем», у CUT_WIRE+1crimp ещё микрометр и разрывная машина) — дописывается.
STEP_TOOLS = (
    (re.compile(r"штангенциркул", re.IGNORECASE), "Штангенциркуль ШЦ-I (ГОСТ 166-89)", ""),
    (re.compile(r"микрометр", re.IGNORECASE), "EW-2550 | Прибор для измерения высоты опрессовки (микрометр)", "ОБ.034.2"),
    (re.compile(r"разрывн", re.IGNORECASE), "EW-2510 | Машина испытательная разрывная", "ОБ.033.2"),
)


def _machine_applicator(value: str) -> str:
    """Станку резки с обжимом нужен аппликатор автомата (A…) из списка БД.ТЕР «S9/M1/A19»: он и в поле операции, и в
    программе станка. Нет такого — список как есть."""
    automatic = [token.strip() for token in re.split(r"[/,;]", value) if re.fullmatch(r"[AА]\d+", token.strip(), re.IGNORECASE)]
    return "/".join(automatic) or value


def _equipment_links(op: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    """The template's «Оборудование» rows linked to an equipment model, by the row's position (`equipmentTools`, put
    on the operation by workflows/techcard_build.enrich_equipment)."""
    links: dict[int, Mapping[str, Any]] = {}
    raw = op.get(EQUIPMENT_TOOLS)
    for item in raw if isinstance(raw, list) else ():
        if isinstance(item, Mapping) and str(item.get(EQUIPMENT_ID) or "").strip():
            try:
                links[int(item.get("position"))] = item
            except (TypeError, ValueError):
                continue
    return links


def _linked_tool(tool: Any, row: dict[str, Any], link: Mapping[str, Any] | None, substitute: Any) -> dict[str, Any]:
    """An «Оборудование» row of the template still as it was linked (text and number) carries the model id, and the
    name and number the model has now in БД.ОБ (an unchanged model keeps the template's text as it is)."""
    if (link is None or tool.section != "Оборудование" or tool.name.strip() != str(link.get("tool") or "").strip()
            or tool.inventory_number.strip() != str(link.get("inventory_number") or "").strip()):
        return row
    name, number = str(link.get("name") or ""), str(link.get("inventory") or "")
    if name and name != str(link.get("tool") or ""):
        row["name"] = substitute(name)
    if number != str(link.get("inventory_number") or ""):
        row["inventory_number"] = number
    row[EQUIPMENT_ID] = str(link[EQUIPMENT_ID]).strip()
    return row


# Пакет ЭТК 04.12.2026: a Контроль tolerance that only cites a document (IPC…, «Согласно КД», «по КД / ЭТК», СТО…) gets
# the operation's own value when the ETK knows it — the check names what to compare against, not where to look it up.
_REFERENCE_TOLERANCE = re.compile(r"^\s*(?:IPC|Согласно КД|по КД|СТО\b)", re.IGNORECASE)
_PLUS_MINUS_TOLERANCE = re.compile(r"^\s*(?:\(\+/-\)|±)")
_LENGTH_CHECK = re.compile(r"длин\w*\s+(?:тестов\w+\s+|пробн\w+\s+)?отрез|общую длину|длину реза", re.IGNORECASE)
_COLOUR_CHECK = re.compile(r"проверить\s+(?:цвет|код)", re.IGNORECASE)
# Shop-practice defaults the technologist accepted (coordinator, 04.12.2026): each one is written into the ETK text with
# this note so it stays traceable to the decision, never passed off as a КД value.
TECHNOLOGIST_DEFAULT = "принято технологом по умолчанию 04.12.2026"
TUT_CUT_TOLERANCE = f"±1 мм ({TECHNOLOGIST_DEFAULT})"  # мерная резка ТУТ — default 04.12.2026
MIDDLE_LABEL_TOLERANCE_MM = 50  # средняя метка — L/2 ±50 мм, default 04.12.2026
COVER_OVERLAP_MM = 5  # прозрачная ТУТ перекрывает метку ≥ 5 мм с каждой стороны, default 04.12.2026


def _reference_only(tolerance: str) -> bool:
    return tolerance.strip() in {"", "-", "—"} or bool(_REFERENCE_TOLERANCE.match(tolerance))


def _with_control_value(tolerance: str, value: str) -> str:
    """The data value replaces a reference-only tolerance; a bare «(+/-) 0,05 мм» follows one value («HEX 4,3 мм (+/-)
    0,05 мм») and is named «допуск» after several; another tolerance stays after it."""
    current = tolerance.strip()
    if _reference_only(current):
        return value
    if _PLUS_MINUS_TOLERANCE.match(current):
        return f"{value}; допуск {current}" if ";" in value else f"{value} {current}"
    return f"{value}; {current}"


def _control_tolerance(text: str, tolerance: str, control: Mapping[str, str], filled: set[str]) -> str:
    """One Контроль step of a coax card: each known value (`_coax_control_values`) fills the first step it belongs to —
    cut length the length check, tubes the first document-only check, connector colour the colour/code check; the HFM
    blocking line joins the first check of the cut."""
    if control.get("hfm") and "hfm" not in filled:
        filled.add("hfm")
        tolerance = _with_control_value(tolerance, control["hfm"])
    for key, matches in (("cut", _LENGTH_CHECK.search(text)), ("tubes", True), ("connColor", _COLOUR_CHECK.search(text))):
        if control.get(key) and key not in filled and matches and _reference_only(tolerance):
            filled.add(key)
            tolerance = control[key]
    return tolerance


def _coax_control_values(op: Mapping[str, Any], config: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, str]:
    """Values a coax card's Контроль tolerances take from the operation (пакет ЭТК 04.12.2026); unknown — nothing, the
    card's own tolerance stays (never a new «не задано»)."""
    operation_type = str(op.get("type") or "")
    values: dict[str, str] = {}
    if operation_type == "coaxCut":
        cut = re.sub(r"\s*мм$", "", str(fields.get("lengthKd") or "")).strip()
        if cut:
            values["cut"] = f"Lрез {cut} мм {fields.get('cutTolerance') or ''}".strip()
        if hfm := _hfm_braid_line(op, config):
            values["hfm"] = hfm
    if operation_type == "coaxInsTut" and not _printer_mark(op):
        groups = _coax_protective_tubes(op, config)
        if groups:
            pieces = ", ".join(f"{_format(group['units'])} × {_format(group['length'])} мм" for group in groups)
        else:
            length = _format(_coax(config).get("tutLength"))
            pieces = f"{_format(_coax_units(op))} × {length} мм" if length != "0" else ""
        if pieces:
            values["tubes"] = f"{pieces} {_tube_material(config, bool(groups), op)}"
    color = op.get("connColor")
    if operation_type == "coaxConnColor" and isinstance(color, Mapping) and color.get("method") != "none" \
            and str(color.get("color") or "").strip():
        code = str(color.get("code") or "").strip()
        values["connColor"] = (f"{str(color['color']).strip()}" + (f" ({code})" if code else "")
                               + f", {int(_coax_units(op))} шт. на изделие")
    return values


def _hfm_braid_line(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    """The one blocking line of an HFM cut (пакет ЭТК 04.12, item 3): the straight braid length before fold-back has no
    source yet (maker drawing not traced) — stated once, in the cut's Контроль tolerance only."""
    sides = [side for side in _list(op.get("stripSides")) if side in ("A", "B")
             and str((_coax(config).get(f"side{side}") or {}).get("kind") or "") == "hfm"]
    if not sides:
        return ""
    names = " и ".join("А" if side == "A" else _end_b() for side in sides)
    return f"HFM, {'стороны' if len(sides) > 1 else 'сторона'} {names}: длина прямой оплётки до отворота — не задано"


def _resolve_card(
    card: OperationCardTemplate, replacements: Mapping[str, str], fields: Mapping[str, Any],
    cards_by_code: Mapping[str, OperationCardTemplate] | None = None,
    equipment: Mapping[int, Mapping[str, Any]] | None = None,
    control: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """`control` — data values of the operation for its Контроль tolerances (`_coax_control_values`); none — as before."""
    # Dedicated FAKRA/HFM cards carry stage-specific maker dimensions. The generic
    # connector depth/HEX cannot describe both contact insertion and housing closure.
    maker_dimensions = bool(re.match(r"^(?:INS|STRIP|PRS|SDR|HEAT)_(?:FAKRA_(?:ST|RA|BH)|HFM)(?:_|$)", card.code))
    def substitute(value: object) -> str:
        text = str(value or "")
        for token, replacement in replacements.items():
            text = text.replace(token, replacement)
        twist = fields.get("twist")
        if isinstance(twist, Mapping):
            text = text.replace(TWIST_PITCH, f"{twist.get('pitch')} мм" if twist.get("pitch") else "нет в карте")
            text = text.replace(TWIST_PAIRS, str(twist.get("pairs") or "нет в карте").replace("\n", "; "))
        return text

    steps = []
    depth_checked = vswr_checked = False
    # A calculated crimp height (owner 10.12.2026) is named once in the card's own height step — a production card says
    # «Высота обжима жилы — по ДИ контакта» with a fixed tolerance, and the maker's ДИ has no value for that section.
    calculated_heights = [item for item in fields.get("crimpEnds") or []
                          if isinstance(item, Mapping) and item.get("crimpHeightNote") and item.get("crimpHeight")]
    height_named = not calculated_heights
    filled: set[str] = set()
    parts_fields = fields.get("coaxParts") if isinstance(fields.get("coaxParts"), Mapping) else {}
    for place, step in enumerate(card.steps):
        text = substitute(step.text)
        if card.code.startswith("CUT_COAX") and fields.get("lengthKd"):
            length = re.sub(r"\s*мм$", "", str(fields["lengthKd"])) + " мм"
            text = text.replace("Задать длину отрезка L по КД", f"Задать длину реза {length}")
            text = text.replace("длину отрезка (L)", f"длину реза {length}")
            text = text.replace("общую длину реза", f"длину реза {length}")
            ends = [fields[key] for key in ("coax", "coaxB") if isinstance(fields.get(key), Mapping)]
            dimensions_known = bool(ends) and all(
                bool(end["stripProgram"].get("boundaries")) if "stripProgram" in end
                else all(end.get(key) for key in ("l1", "l2", "l3")) for end in ends)
            if dimensions_known and re.search(r"разделк|ступен", text, re.IGNORECASE):
                text = text.replace("по КД, ДИ разъёма", "по размерам сторон в этой карте")
                text = text.replace("по КД", "по размерам сторон в этой карте")
        strip_sides = fields.get("coaxStripSides")
        if isinstance(strip_sides, list) and len(strip_sides) == 1:
            side = "А" if strip_sides[0] == "A" else _end_b()
            text = text.replace("С ДВУХ СТОРОН", f"ТОЛЬКО СО СТОРОНЫ {side}")
            # Both letters of the template's phrase: a template edited from a keyed card may store either. No template on
            # main or in production says «для сторон А и В» (22.12.2026), so a card without the key reads as before.
            text = text.replace("для сторон А и Б", f"для стороны {side}").replace("для сторон А и В", f"для стороны {side}")
            text = text.replace("на обоих концах", f"на стороне {side}")
            text = text.replace("ступени обеих сторон", f"ступени стороны {side}")
        if parts_fields.get("clampSides"):
            text = _clamp_put_on_text(text, int(parts_fields.get("clampCount") or len(parts_fields["clampSides"])), int(parts_fields.get("count") or 0))
        if fields.get("coaxFakraPrep"):
            text = text.replace("неразделанный кабель", "кабель с разделанным концом")
            text = text.replace("до разделки", "после разделки при резке")
            if fields["coaxFakraPrep"] == "straight":
                if text.startswith("Надеть обжимную гильзу"):
                    text = "Надеть на кабель последовательно крышку 59Z163-000/51, уплотнитель 59K14B-1M4/50, гильзу экрана; сохранить ориентацию деталей."
                elif "Порядок предварительного надевания" in text:
                    text = "Проверить порядок: крышка, уплотнитель, гильза. Детали проходят свободно, оболочка и разделанный конец не повреждены. Окончательная герметизация выполняется отдельной операцией."
        if fields.get("coaxProtectiveHeat"):
            # Носитель номера — маркировочная трубка: прозрачная ТУТ закрывает уже усаженную трубку, а не этикетку.
            what = "маркировочную трубку" if fields.get("coaxCoverOver") == "tube" else "этикетку"
            if text.startswith("Надвинуть ТУТ"):
                text = (f"Убедиться, что прозрачная ТУТ закрывает {what} на её месте по КД, не ближе 100 мм от разъёма. "
                        f"Не сдвигать {what} при усадке.")
            elif "ТУТ после усадки" in text:
                text = (f"ВИЗУАЛЬНЫЙ КОНТРОЛЬ: прозрачная ТУТ плотно облегает {what} и кабель, без складок и пузырей; "
                        "надпись читаема, не повреждена нагревом; места меток соответствуют КД.")
        tolerance = substitute(step.tolerance)
        if step.kind == "Контроль" and tolerance in {"", "-", "—"}:
            lowered = text.casefold()
            if fields.get("crimpHeight") is not None and re.search(r"datasheet|высота обжима|геометр", lowered):
                tolerance = heights_text(fields.get("crimpHeight"), fields.get("crimpEnds")) or "мм"
                height_named = height_named or bool(_calculated_notes(fields, "crimpHeightNote"))
            elif fields.get("pullForce") is not None and re.search(r"pull[\s-]?test|разрыв|усилие обрыва", lowered):
                tolerance = f"{fields.get('pullForce')} Н".strip()
                if note := _calculated_notes(fields, "pullForceNote"):
                    tolerance = f"{tolerance} ({note})"
        if not height_named and step.kind == "Контроль" and re.search(r"высота обжима", text.casefold()):
            text = f"{text.rstrip()} " + " ".join(
                height_sentence(item.get("section") or item.get("art"), item["crimpHeight"], item["crimpHeightNote"]) for item in calculated_heights)
            height_named = True
        if re.search(r"тестовый\s*рез", text.casefold()) and tolerance.strip() in {"", "-", "—"}:
            tolerance = str(fields.get("cutTolerance") or "")
        if tolerance.strip() == "мм":
            # «[L КД] мм» без длины в генераторе — единица без числа не допуск.
            tolerance = "по КД"
        if fields.get("collet"):
            text = _COLLET_PIN.sub("центральный контакт (цанговый, без пайки)", text)
        elif fields.get("crimpedPin"):
            text = _COLLET_PIN.sub("обжатый центральный контакт", text)
        if fields.get("compression") and step.kind == "Контроль" and "hex" in text.casefold():
            text = f"{text.rstrip()} Компрессионный разъём: компрессионный инструмент, матрица HEX не применяется."
        if not maker_dimensions and isinstance(fields.get("crimpHex"), list) and step.kind == "Контроль" and "hex" in text.casefold():
            # Обжим втулки экрана: размер HEX по разъёму и кабелю из БД.КОАКС — допуск шага контроля (пакет ЭТК 04.12);
            # нет размера хотя бы у одного конца — как прежде, явно «не задан» в тексте шага, не новый блокирующий допуск.
            phrase = _hex_phrase(fields["crimpHex"])
            if HEX_MISSING in phrase:
                text = f"{text.rstrip()} Размер: {phrase}."
            else:
                tolerance = _with_control_value(tolerance, phrase)
        if not maker_dimensions and fields.get("contactDepth") and step.kind == "Контроль" and not depth_checked:
            # Монтаж корпуса: заглубление контакта от торца корпуса из БД.КОАКС (владелец 19.10) — первый шаг контроля;
            # значение — его допуск (пакет ЭТК 04.12), текст шага только называет проверку.
            if "заглублен" not in text.casefold():
                text = f"{text.rstrip()} Проверить заглубление контакта от торца корпуса."
            tolerance = _with_control_value(tolerance, f"заглубление {_depth_phrase(fields['contactDepth'])}")
            depth_checked = True
        if step.kind == "Контроль" and control:
            tolerance = _control_tolerance(text, tolerance, control, filled)
        if isinstance(fields.get("coaxVswrNorm"), Mapping) and step.kind == "Контроль" and not vswr_checked \
                and "ксвн" in text.casefold():
            # Контроль КСВН: полоса и норма по комплектующим, не общая «≤1,3» (владелец 22.10).
            text, tolerance = vswr_step(fields["coaxVswrNorm"], fields.get("coaxVswrControl"))
            vswr_checked = True
        steps.append({"number": step.number, "kind": step.kind, "text": text, "tolerance": "" if tolerance in {"-", "—"} else tolerance,
                      **_origin(place)})
    tooling = []
    applicator_set = False
    for position, tool in enumerate(card.tooling):
        program = substitute(tool.program)
        free_program = not program or (fields.get("cutCrimp") and program in {"-", "—"})
        if not applicator_set and fields.get("applicator") and tool.section == "Оборудование" and free_program:
            program = str(fields["applicator"])
            applicator_set = True
        name = substitute(tool.name)
        if not maker_dimensions and isinstance(fields.get("crimpHex"), list) and tool.section == "Матрицы":
            name = f"{name.rstrip()} — {_hex_phrase(fields['crimpHex'])}"
        tooling.append(_linked_tool(tool, {
            "section": tool.section, "number": tool.number, "name": name,
            "inventory_number": tool.inventory_number, "program": program,
            "parameters": substitute(tool.parameters), "norm": tool.norm, "unit": tool.unit, **_origin(position),
        }, (equipment or {}).get(position), substitute))
    if isinstance(fields.get("machine"), Mapping):
        tooling = _machine_tooling(tooling, fields["machine"])
    if fields.get("noTooling"):
        # Оснастка операции не определена (владелец 25.10, FAKRA 708К): строк оснастки нет — ни карты, ни подсказок шагов.
        return {"name": card.name, "safety": card.safety, "defects": _combined_defects(card.code, card.defects, cards_by_code or {}),
                "steps": steps, "tooling": []}
    _add_step_tools(tooling, steps)
    defects = _combined_defects(card.code, card.defects, cards_by_code or {})
    return {"name": card.name, "safety": card.safety, "defects": defects, "steps": steps, "tooling": tooling}


def _wire_data(op: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
    """The cut's wires as one placeholder set (several wires joined line by line); other operations have none."""
    return _combined_wire_data(_wires(op, config)) if op.get("type") in CUT_TYPES else {}


def _typed_fields(op: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
    fields = _fields(op, config)
    if config.get("topologyVersion") == 1:
        fields.update({key: deepcopy(op[key]) for key in ("physicalEnds", "tubePlacement", "spliceIds", "epId") if key in op})
    if op.get("type") == "cutWireCrimp":
        fields["cutCrimp"] = True
        if fields.get("applicator"):
            fields["applicator"] = _machine_applicator(str(fields["applicator"]))
    return fields


class CardFinder:
    """The library cards of a build: an operation's card by its `templateId`; a former side's id (0192 merged the
    (A)/(B) pairs, a saved config may still name a side) — the merged card (`operation_cards.resolve_template_id`).
    Any other unknown id finds no card, as before."""

    def __init__(self, cards: Sequence[OperationCardTemplate]):
        self.by_id = {card.source_id: card for card in cards}
        self._ids_by_code: dict[str, list[str]] = defaultdict(list)
        for card in cards:
            self._ids_by_code[card.code].append(card.source_id)

    def __call__(self, op: Mapping[str, Any]) -> OperationCardTemplate | None:
        found = resolve_template_id(op.get("templateId"), op.get("opNum"), self.by_id, self._ids_by_code)
        return self.by_id[found] if found else None


def _card_title(card: OperationCardTemplate, op: Mapping[str, Any]) -> str:
    """The ETK title of an operation's card: the template's title; a code that was an (A)/(B) pair keeps the side
    mark, now from the operation («(А)» / «(В)»), so stage names of other codes stay as they were."""
    sided = card.code in FORMER_PAIR_CODES and op.get("side") in ("A", "B")
    return end_title(end_phrases(card.title + (f" ({_side_label(op)})" if sided else "")))


def _card_warning(op: Mapping[str, Any], position: int, code: str) -> str:
    missing_card = code or op.get("templateId") or "шаблон не выбран"
    return f"Операция {position} ({op.get('type') or ''}): нет карточки {missing_card}" + _card_missing_mark()


def _card_missing_mark() -> str:
    """Edition 1: «… — заведите карточку операции (принятием не снимается)»; a card built before — nothing (its text stays)."""
    return f" — заведите карточку операции ({NOT_ACCEPTABLE})" if _EDITION.get() >= CARD_MISSING_EDITION else ""


def _terminal_warnings(op: Mapping[str, Any], position: int, code: str) -> list[str]:
    """«нет нормы терминала …» (both ends in one warning, as before) and, apart, one warning per terminal and reason the base's
    cells give the wires nothing for (`gap`: `references.technology.cell_gap`, `_shared_norm`), per terminal whose norm is calculated outside the maker's table, and per contact with
    several wires whose height is that of their copper together."""
    messages: list[str] = []
    gap_messages: list[str] = []
    calculated_messages: list[str] = []
    summed_messages: list[str] = []
    for norm_key, side_op in (("terminalNorm", op), ("terminalNormB", _side_b_op(op))):
        terminal_norm = op.get(norm_key)
        if not isinstance(terminal_norm, Mapping) or (norm_key == "terminalNormB" and not _endpoint_b(op)):
            continue
        rows = [item for item in terminal_norm.get("bySection") or [] if isinstance(item, Mapping) and not item.get("found")]
        missing_sections = [str(item.get("section") or "сечение не определено") for item in rows if not item.get("crimpHeightFrom") and not item.get("gap")]
        calculated = [item for item in rows if item.get("crimpHeightFrom")]
        terminal = _terminal(side_op)
        gaps: dict[str, list[str]] = {str(terminal_norm["gap"]): ["провода неизвестного сечения"]} if terminal_norm.get("gap") else {}
        for item in rows:
            if item.get("gap"):
                gaps.setdefault(str(item["gap"]), []).append(str(item.get("section") or ""))
        for item in terminal_norm.get("bySection") or []:
            if isinstance(item, Mapping) and item.get("crimpHeightSum"):
                message = f"Операция {position} ({code}): {CALCULATED_TERMINAL_NORM} {terminal} для {item.get('section')} {item['crimpHeightNote']}"
                summed_messages += [message] if message not in summed_messages else []
        for gap, sections in gaps.items():
            message = f"Операция {position} ({code}): {MISSING_TERMINAL_NORM} {terminal} для {', '.join(sections)}: {gap}"
            gap_messages += [message] if message not in gap_messages else []
        if missing_sections and not any(f"{MISSING_TERMINAL_NORM} {terminal} для" in message for message in messages):
            rivals = ", ".join(f"«{article}»" for article in terminal_norm.get("rivals") or [])
            messages.append(f"Операция {position} ({code}): {MISSING_TERMINAL_NORM} {terminal} для {', '.join(missing_sections)}"
                            + (f": в базе несколько строк с этим артикулом — {rivals}" if rivals else ""))
        if calculated and not any(f"{CALCULATED_TERMINAL_NORM} {terminal} для" in message for message in calculated_messages):
            calculated_messages.append(_calculated_norm_warning(position, code, terminal, calculated))
    return ([("; ".join(messages))] if messages else []) + gap_messages + calculated_messages + summed_messages


NO_PINOUT_WARNING = "нет распиновки"
# Warnings that alone never issue an automatic revision of an issued card (`etk_refresh._only_new_quiet_warnings`): they
# show on the next manual build, «Пересобрать» or issue. The pinout one (12.12.2026) and the unknown wire name (13.12).
WIRE_SIMILAR_WARNING = "не найден в БД; похож"
# A wire Ø typed in the card that the base gives otherwise (review #1452): the typed one stays, the warning says both.
WIRE_TYPED_WARNING = "оставлено введённое в карте"
QUIET_WARNINGS = (NO_PINOUT_WARNING, WIRE_SIMILAR_WARNING, WIRE_TYPED_WARNING)
_QUIET_IDENTITY = (
    # «Провод «X» не найден в БД; похожая строка: …» — the wire and the kind; the similar marks may change with the base.
    re.compile(r"^(Провод «.*?» не найден в БД); похож"),
    # «Ø провода «X» в карте 2,2 мм, в БД 1,4 мм» — the wire and the kind of Ø; the numbers may change.
    re.compile(r"^((?:Ø|Ø жилы) провода «.*?») в карте .*, в БД "),
)


def quiet_warning_identity(text: str) -> str | None:
    """What a quiet warning is about (`QUIET_WARNINGS`): the wire and the kind for the wire warnings — a later change of
    the similar marks or the numbers is the same warning, not a new one; the whole text for the pinout one. A warning
    that is not quiet — None."""
    for pattern in _QUIET_IDENTITY:
        match = pattern.match(text)
        if match:
            return match.group(1)
    return text if NO_PINOUT_WARNING in text else None


def _wire_section(name: object) -> Decimal | None:
    """The cross-section, mm², from a wire's name: the number before «мм» («Провод … 30 AWG 0,055 мм² …» → 0.055), else the
    first plain number («ПВАМ 1,5 белый» → 1.5, «Провод НВ4 0,2» → 0.2); a name with an AWG size and no «мм» — None."""
    text = str(name or "")
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*мм", text)
    if match is None and re.search(r"AWG", text, re.IGNORECASE):
        return None
    match = match or re.search(r"(?<![\w,.])(\d+(?:[.,]\d+)?)(?![\w,.])", text)
    return Decimal(match.group(1).replace(",", ".")) if match else None


def _power_pair(wires: Sequence[Mapping[str, Any]]) -> bool:
    """A power connector: one or two wire rows (plus and minus, told by the wire colour) of 1.0 mm² and more. Its card
    marks the polarity by colour, not by cavity numbers, so no pinout is expected."""
    sections = [_wire_section(wire.get("name")) for wire in wires]
    return 0 < len(wires) <= 2 and all(section is not None and section >= 1 for section in sections)


def _pinout_warnings(op: Mapping[str, Any], config: Mapping[str, Any], position: int, code: str) -> list[str]:
    """12.12.2026 (project 663К.2: two cards issued with «Распиновки нет в карте»): the contacts of a multi-wire
    connector go into numbered cavities, and an insert operation whose wires carry no cavity numbers — all or some —
    leaves the assembler guessing. One warning per operation, the connector named as the card names it (the operation
    label). Not warned: a single piece (the cavity is implied) and RJ plugs (the cable order is the pinout). Crimp
    operations and solder-to-connector are not covered: a lug soldered to several wires cannot be told from a
    multi-cavity connector without the reference."""
    # `wireSources` is written by the generator on every connector operation (even with no pins): an operation without
    # it is a hand-built or converted one, which never carried a pinout — nothing to say.
    if op.get("type") != "insTerm" or code.strip().upper().startswith("INS_RJ") or not isinstance(op.get("wireSources"), list):
        return []
    wires = _wires(op, config)
    # Units as the form counts them (`endUnits_`): cables × cores — one 4-core cable is four cavities, not one piece.
    units = sum(_number(wire.get("qty"), Decimal(1)) * max(Decimal(1), _number(wire.get("cores"), Decimal(1)))
                for wire in wires)
    if units <= 1 or _power_pair(wires):
        return []
    pin_values = op.get("pins") if isinstance(op.get("pins"), list) else []
    missing = [index for index in range(len(wires)) if index >= len(pin_values) or not _pins(pin_values[index])]
    if not missing:
        return []
    endpoint = _endpoint(op)
    art = str(endpoint.get("connArt") or endpoint.get("connName") or "").strip()
    label = str(op.get("label") or "").strip() or f"разъём стороны {_side_label(op)}" + (f" ({art})" if art else "")
    shown = code.strip() or str(op.get("type") or "")
    return [f"Операция {position} ({shown}): {NO_PINOUT_WARNING} — {label}: провода без номеров гнёзд ({len(missing)} из {len(wires)})"]


def _calculated_norm_warning(position: int, code: str, terminal: str, rows: Sequence[Mapping[str, Any]]) -> str:
    """The warning of a norm calculated outside the maker's table (owner 10.12.2026): which sections, from which
    section the height, where the pull-off force came from — no «не задано», the card has a value to check."""
    sections = ", ".join(dict.fromkeys(str(item.get("section") or "") for item in rows))
    basis = ", ".join(dict.fromkeys(
        f"{item['crimpHeightFrom']} {('−10 %' if item.get('crimpHeightThinner') else '+10 %')}" for item in rows))
    pulls = list(dict.fromkeys(str(item.get("pullForceNote") or "") for item in rows if item.get("pullForceNote")))
    pull = (f"отрыв {pulls[0]}" if len(pulls) == 1 else f"отрыв {'; '.join(pulls)}") if pulls \
        else "отрыв из таблицы производителя" if all(item.get("pullForce") for item in rows) else "отрыв не задан"
    return (f"Операция {position} ({code}): {CALCULATED_TERMINAL_NORM} {terminal} для {sections} {CALCULATED_TERMINAL_MARK}, вне диапазона "
            f"производителя — высота обжима от {basis}, {pull}; подтвердить на пробных образцах")


def _typed_connector(op: Mapping[str, Any], fallback: object) -> str:
    """The connector part of the ETK operation key: the sheet suffix, else the side, else `fallback`. An operation of a
    «Сложная сборка» ПФ (generator, 16.10: put the tubes on a branch, twist it, splice a group) names it (`branch`:
    «А1 «5»», «С1, С2») — four branch put-ons are told apart by it, not by their position. A key, not display text: it
    keeps the old end letter «В» in a card with `endLetters` too (stored edits and links find their operation by it)."""
    branch = str(op.get("branch") or "").strip()
    with end_letters(""):
        suffix = " ".join(part for part in (_suffix(op), branch) if part)
    return suffix or str(op.get("side") or fallback)


def _physical_connector(op: Mapping[str, Any]) -> str:
    """The persisted ETK key includes connector text. Give topology operations a stable, non-positional ID."""
    ends = op.get("physicalEnds") or []
    if ends:
        label = "; ".join(f"провод {end['idx'] + 1}, жила {end['unit'] + 1}, конец {'А' if end['side'] == 'A' else 'В'}"
                          for end in sorted(ends, key=lambda end: (end["idx"], end["unit"], end["side"]))[:2])
        if len(ends) > 2:
            label += f"; всего концов: {len(ends)}"
    else:
        label = _typed_connector(op, "операция")
    # Distinguishes e.g. preload and positioning on the same ends without showing internal opKey codes.
    identity = hashlib.sha256(op["opKey"].encode("utf-8")).hexdigest()[:16]
    return f"{label} · № {identity}"


def _coax_recipe_steps(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[str]:
    """Operator instructions; source documents and derivations stay in the structured fields."""
    if not str(op.get("type") or "").startswith("coax"):
        return []
    coax = _coax(config)
    steps: list[str] = []
    if op.get("type") in {"coaxCutTut", "coaxInsTut", "coaxHeat"} and (groups := _coax_protective_tubes(op, config)):
        material = str(coax.get("tutName") or coax.get("tutArt") or "ТУТ")
        tube = _coax_serial_tube(coax)
        action = {"coaxCutTut": "Нарезать", "coaxInsTut": "Надвинуть на усаженную маркировочную трубку" if tube else "Надеть",
                  "coaxHeat": "Усадить поверх маркировочной трубки" if tube else "Усадить поверх этикеток"}[op["type"]]
        steps.extend(f"{action} {material}: {_coax_tube_text(group, _part_quantity(config))}." for group in groups)
    if op.get("type") == "coaxCut" and (cables := _coax_cables(config)) > 1:
        count = int(cables)
        word = "кабель" if count % 10 == 1 and count % 100 != 11 else (
            "кабеля" if count % 10 in {2, 3, 4} and count % 100 not in {12, 13, 14} else "кабелей")
        quantity = _part_quantity(config)
        steps.append(f"{count} {word} на сборку: {_format(quantity)} сборок × {count} = {_format(quantity * cables)} шт.")
    if op.get("type") == "coaxCut" and op.get("stripSides"):
        # Пакет ЭТК 04.12 (item 5): strip geometry has one owner — the sketch (fields `coax` / `coaxB`); the cut keeps only
        # what the sketch cannot say: missing sizes and the end's process notes. The HFM braid gap is the Контроль
        # tolerance's (`_hfm_braid_line`), not a step.
        for side in op["stripSides"]:
            end = coax.get(f"side{side}") or {}
            label = "А" if side == "A" else _end_b()
            sizes = _coax_strip_sizes(config, side)
            program = _coax_strip_program(sizes, str(end.get("kind") or "")) if coax.get("fakraCutStrip") else {}
            known = bool(program.get("boundaries")) if program else any(sizes.get(key) for key in ("l1", "l2", "l3"))
            if not known:
                steps.append(f"Сторона {label}: размеры от торца требуют проверки — согласовать разделку.")
            if end.get("kind") == "hfm":
                steps.append(f"Сторона {label} (HFM): опорную гильзу обжать после полной разделки отдельной операцией.")
            elif end.get("kind") == "bulkhead":
                steps.append(f"Сторона {label} (Amphenol): 1,0 мм — участок открытого диэлектрика. Фольгу сохранить внутри "
                             "корпуса, оплётку — снаружи насечки. ТТК, гильзу и изолирующий диск надеть следующей операцией.")
    if op.get("protective") and op.get("type") == "coaxInsTut" and not _coax_serial_tube(coax):
        steps.append("Надеть прозрачные отрезки ТУТ на кабель и сдвинуть к середине до монтажа деталей концов.")
    for mark in _list(op.get("marks")):
        if not isinstance(mark, Mapping):
            continue
        place = "середина кабеля" if mark.get("place") == "middle" else "от разъёма " + ("А" if mark.get("place") == "A" else _end_b())
        label = ("по листу надписей задания" if _MARK_SERIAL_TOKEN.search(str(mark.get("text") or ""))
                 else f"«{mark.get('text', '')}»")
        if op.get("type") == "coaxCutTut":
            action = "Напечатать трубку с надписью" if op.get("markMaterial") == "tube" and _printer_mark(op) else "Напечатать метку"
        elif op.get("markMaterial") == "tube" and _printer_mark(op):
            action = "Надеть маркировочную трубку с надписью"
        else:
            action = "Наклеить метку"
        steps.append(f"{action} {label}: {place}, не ближе {_format(mark.get('minMm', 100))} мм от разъёма.")
    if op.get("markPhase") == "install" and coax.get("markProtect") and op.get("markMaterial") != "tube":
        steps.append("Сдвинуть прозрачную ТУТ поверх наклеенных этикеток; усадить в заключительной операции.")
    color = op.get("connColor")
    if isinstance(color, Mapping) and color.get("method") != "none":
        method = {"paint": "маркером-краской", "laser": "лазерной гравировкой", "tape": "цветной лентой"}.get(str(color.get("method")), "")
        steps.append(f"Маркировать разъёмы {method}: {color.get('color', '')} ({color.get('code', '')}), "
                     f"{int(_coax_units(op))} шт. на изделие. Материал: {color.get('art') or 'нет в карте'}.")
    return steps



# Short common coax cards (свод инструкций 708К., 17.11.2026). `coax.shortCards` — the generator writes it for the
# finished-length recipe; saved 708К. inputs get it from docs/data/etk-short-common-1118. With it the common operations
# (cut with strip, label print, TUT cut and put-on, label install, TUT shrink, VSWR) carry one short resolved action
# list instead of recipe lines prepended to the generic card: exactly one control, whose tolerance holds the resolved
# numbers. The card still supplies its name, safety, defects and tooling; unknown data stays visibly «не задано».
# Without the flag nothing changes (other projects keep their cards).
SHORT_CARDS = "shortCards"
_SIDE_RU = {"A": "А", "B": "В"}


def _side_ru(side: str) -> str:
    """«А» / «В» of a side key «A» / «B» — the second end «Б» in a card with `endLetters` «АБ»."""
    return _end_b() if side == "B" else _SIDE_RU[side]


_STO_MARKING = "СТО ФРАК-001-2026, раздел 4.6"
_JOINT_OVERLAP = ("нахлёст — по чертежу; если значения нет в карте, трубка перекрывает оголённые жилы и хвостовик "
                  "(ГОСТ 23592-96, п. 4.4.7)")


def _step(kind: str, text: str, tolerance: str = "") -> dict[str, str]:
    return {"kind": kind, "text": text, "tolerance": tolerance}


def _pieces(count: Decimal) -> str:
    return _count_text(int(count), "отрезок", "отрезка", "отрезков")


def _cables_word(count: int) -> str:
    return _count_text(count, "кабель", "кабеля", "кабелей")


def _mark_distances(marks: Sequence[Mapping[str, Any]]) -> str:
    """«не ближе 100 мм от разъёма» for the end labels; several minima — each one."""
    values = sorted({_format(mark.get("minMm", 100)) for mark in marks if mark.get("place") in _SIDE_RU})
    return "; ".join(f"не ближе {value} мм от разъёма" for value in values)


def _short_marks(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    marks = [mark for mark in _list(op.get("marks")) if isinstance(mark, Mapping)]
    return marks or [mark for mark in _list(_coax(config).get("marks")) if isinstance(mark, Mapping)]


# A BOM name copied from a web shop: «ТУТ (HF)-4/2 прозр КВТ- Трубка термоусадочная … купить - цена, фото … Доставка».
_SHOP_WORDS = re.compile(r"купить|цена|доставка|характеристик", re.IGNORECASE)
_SHOP_TAIL = re.compile(r"[-–—]\s*Трубка термоусадочная|\bкупить\b", re.IGNORECASE)


def clean_material_name(name: object) -> str:
    """The material name without a shop listing tail (its head stays); a plain name — as it is."""
    text = str(name or "").strip()
    if not _SHOP_WORDS.search(text):
        return text
    return re.sub(r"[\s\-–—]+$", "", _SHOP_TAIL.split(text, maxsplit=1)[0]).strip()


def _tube_material(config: Mapping[str, Any], protective: bool, op: Mapping[str, Any] | None = None) -> str:
    """The article first: a BOM name may be a whole shop listing (then only its clean head). End TUT beside printed
    marks (`endTut`) names its own tube."""
    coax = op if op is not None and op.get("endTut") and (op.get("tutArt") or op.get("tutName")) else _coax(config)
    return (str(coax.get("tutArt") or "").strip() or clean_material_name(coax.get("tutName"))
            or ("прозрачная ТУТ" if protective else "ТУТ"))


def _short_shrink_op(op: Mapping[str, Any], config: Mapping[str, Any]) -> Mapping[str, Any]:
    """Short cards name the shrink material without a shop listing — in the requirement step and its fields alike, so a
    re-derived requirement still matches the stored one."""
    def clean(material: Mapping[str, Any]) -> dict[str, Any]:
        name = clean_material_name(material.get("name"))
        return {**material, "name": "" if name == str(material.get("article") or "").strip() else name}

    materials = material_association(op, config)
    result = dict(op)
    if materials:
        result["shrinkMaterials"] = [clean(material) for material in materials]
    if isinstance(op.get("shrinkRequirements"), list):
        result["shrinkRequirements"] = [{**item, "material": clean(item["material"])}
                                        if isinstance(item, Mapping) and isinstance(item.get("material"), Mapping) else item
                                        for item in op["shrinkRequirements"]]
    return result


def _tube_per_assembly(groups: Sequence[Mapping[str, Any]]) -> str:
    """«2 отрезка по 35 мм (концевые), 1 отрезок по 55 мм (центральные)» — per assembly."""
    return ", ".join(f"{_pieces(group['units'])} по {_format(group['length'])} мм "
                     f"({'центральные' if group['place'] == 'middle' else 'концевые'})" for group in groups)


def _plain_tube(op: Mapping[str, Any], config: Mapping[str, Any]) -> tuple[str, str]:
    """(«2 отрезка по 20 мм», «ТУТ 6/3: 20 мм ×2») of a plain coax TUT; no length — said so."""
    length = _format(_coax(config).get("tutLength"))
    units = _coax_units(op)
    material = _tube_material(config, False, op)
    if length == "0":
        return f"{_pieces(units)}, длина не задана", f"{material}: длина не задана"
    return f"{_pieces(units)} по {length} мм", f"{material}: {length} мм ×{_format(units)}"


def _strip_tolerance(fields: Mapping[str, Any], side: str) -> tuple[str, str]:
    """(tolerance of one stripped side, blocking note or ""). Program boundaries win; legacy L1–L3 without a tolerance
    and missing sizes are said as they are, never «по КД»."""
    sizes = fields.get("coax" if side == "A" else "coaxB")
    label = _side_ru(side)
    missing = (f"{label}: размеры не заданы",
               f"Сторона {label}: размеры разделки не заданы — согласовать с технологом до запуска.")
    if not isinstance(sizes, Mapping):
        return missing
    program = sizes.get("stripProgram") if isinstance(sizes.get("stripProgram"), Mapping) else None
    if program is not None:
        boundaries = [item for item in _list(program.get("boundaries")) if isinstance(item, Mapping)]
        if boundaries:
            values = "; ".join(f"{str(item.get('label') or '').lower().replace(' / жила', '')} {item.get('value')} "
                               f"{item.get('tolerance') or ''}".strip() for item in boundaries)
            return f"{label}: {values} мм от торца жилы", ""
        note = str(program.get("note") or "Программа от торца не рассчитана.").strip()
        note = note[:1].lower() + note[1:]
        return (f"{label}: программа от торца не рассчитана",
                f"Сторона {label}: {note} Согласовать разделку до запуска.")
    values = "; ".join(f"{name} {sizes[key]}" for key, name in (("l1", "L1"), ("l2", "L2"), ("l3", "L3")) if sizes.get(key))
    return (f"{label}: {values} мм, допуск не задан", "") if values else missing


def _short_cut(op: Mapping[str, Any], config: Mapping[str, Any], fields: Mapping[str, Any]) -> list[dict[str, str]]:
    coax = _coax(config)
    sides = [side for side in _list(op.get("stripSides")) if side in _SIDE_RU]
    cut = re.sub(r"\s*мм$", "", str(fields.get("lengthKd") or "")).strip()
    names = " и ".join(_side_ru(side) for side in sides)
    strip = f" и разделку {'стороны' if len(sides) == 1 else 'сторон'} {names} по эскизу операции" if sides else ""
    cable = str(coax.get("cableArt") or coax.get("cableName") or "").strip()
    # Пакет ЭТК 04.12 (item 5): set-up nominals (Lрез, L, припуски, допуск изделия) have one owner — the operation header
    # (fields lengthKd, finishedLength, lPlusA/lPlusB, drawingTolerance); acceptance — the Контроль tolerance.
    steps = [_step("Операция", f"Заправить кабель{' ' + cable if cable else ''} в станок, задать длину реза Lрез по шапке "
                               f"операции{strip}; прижим роликов и глубину ножей выставить без смятия кабеля и повреждения "
                               "слоёв.")]
    tolerances = [f"Lрез {cut} мм {fields.get('cutTolerance') or 'допуск не задан'}" if cut else "Lрез не задана"]
    hfm_sides: list[str] = []
    for side in sides:
        tolerance, note = _strip_tolerance(fields, side)
        tolerances.append(tolerance)
        kind = str((coax.get(f"side{side}") or {}).get("kind") or "")
        if kind == "hfm":
            hfm_sides.append(_side_ru(side))
        elif kind == "bulkhead":
            note = (f"Сторона {_side_ru(side)} (Amphenol): 1,0 мм — участок открытого диэлектрика; фольгу сохранить "
                    "внутри корпуса, оплётку — снаружи насечки. ТТК, гильзу и изолирующий диск надеть следующей операцией.")
        if note:
            steps.append(_step("Операция", note))
    if hfm_sides:
        # The straight braid length before fold-back has no source yet — said once, in the tolerance (`_hfm_braid_line`).
        steps.append(_step("Операция", f"{'Стороны' if len(hfm_sides) > 1 else 'Сторона'} {' и '.join(hfm_sides)} (HFM): "
                                       "опорную гильзу обжать после полной разделки отдельной операцией."))
        tolerances.append(_hfm_braid_line(op, config))
    steps.append(_step("Операция", "Выполнить 2–3 пробных реза" + (" с разделкой." if sides else ".")))
    steps.append(_step("Контроль", "Проверить пробные образцы: длину реза — линейкой или рулеткой"
                       + (", ступени разделки — штангенциркулем, диаметр диэлектрика — по параметрам кабеля; под лупой — "
                          "без надрезов жилы, повреждений диэлектрика и замыкания экрана" if sides else "")
                       + ". Повторять через каждые 50 шт., после смены бухты и регулировки ножей.", "; ".join(tolerances)))
    cables = int(_coax_cables(config))
    per = f" ({_cables_word(cables)} на сборку)" if cables > 1 else ""
    steps.append(_step("Операция", f"Запустить партию{per}; " + ("разделанные концы уложить" if sides else "отрезки уложить")
                       + " без перегибов и смятия; радиус изгиба не менее двух наружных диаметров кабеля "
                         "(ГОСТ 23592-96, п. 4.2.4)."))
    return steps


def _print_quantity(marks: Sequence[Mapping[str, Any]], config: Mapping[str, Any]) -> str:
    """«по таблице «Результат» (3 вида, 3 шт. на изделие)» — kinds and the per-item count of the printed marks. Per item,
    not per batch: the card text keys the cutting groups (production.cutting), which must not split by batch size."""
    cables = _coax_cables(config)
    per_item = sum((Decimal(1) if mark.get("scope") == "assembly" else cables) for mark in marks)
    return f"по таблице «Результат» ({_count_text(len(marks), 'вид', 'вида', 'видов')}, {_format(per_item)} шт. на изделие)"


def _short_print(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]] | None:
    marks = _short_marks(op, config)
    if not marks:
        return None
    # Тексты и места — одной таблицей «Результат» (fields.marks), не второй раз в шаге (аудит 23.11, B3); допуск — что
    # сверить с ней: число видов и штук, лента (пакет ЭТК 04.12).
    if op.get("markMaterial") == "tube" and _printer_mark(op):
        return [
            _step("Операция", "Заправить кассету маркировочной трубки в принтер Supvan TP80E (ОБ.057), задать тексты, "
                              "длину отрезка и количество по таблице «Результат». Номер заводской — по листу задания."),
            _step("Операция", "Выполнить тестовую печать, затем напечатать и отрезать партию трубок."),
            _step("Контроль", "Проверить на тестовой печати и в партии тексты и количество: надпись читается, без "
                              "смазывания, пропусков и обрезанных знаков.", f"{_print_quantity(marks, config)}; {_STO_MARKING}"),
        ]
    return [
        _step("Операция", "Заправить этикеточную ленту в маркиратор, задать тексты и количество этикеток по таблице "
                          "«Результат». Номер программы и параметры печати — не задано."),
        _step("Операция", "Выполнить тестовую печать, затем напечатать партию и разложить этикетки по текстам и местам "
                          "установки."),
        _step("Контроль", "Проверить на тестовой печати и в партии тексты, регистр и количество: надпись читается, без "
                          "смазывания, пропусков и обрезанных знаков, не стирается лёгким протиранием.",
              f"{_print_quantity(marks, config)}; лента 18 мм; {_STO_MARKING}"),
    ]


def _mark_places(marks: Sequence[Mapping[str, Any]]) -> str:
    """Where the marks go, without their texts (they are in «Места установки меток»): «среднюю — на середину кабеля;
    концевые — у разъёмов А и В, не ближе 100 мм от разъёма»."""
    parts = ["среднюю — на середину кабеля"] if any(mark.get("place") == "middle" for mark in marks) else []
    ends = [_side_ru(side) for side in ("A", "B") if any(mark.get("place") == side for mark in marks)]
    if ends:
        many = len(ends) > 1
        parts.append(f"{'концевые' if many else 'концевую'} — у {'разъёмов' if many else 'разъёма'} {' и '.join(ends)}, "
                     + _mark_distances(marks))
    return "; ".join(parts)


def _middle_mark_tolerance(marks: Sequence[Mapping[str, Any]], config: Mapping[str, Any]) -> str:
    """Middle mark at L/2 ±50 мм (default 04.12.2026); L — the finished length, else the cut length. The card carries no
    base of L (between which faces the drawing measures it), so the text names the place the fitter measures from — the
    face of connector A — and never «от конца сборки», which reads as the nose of either connector (29.12.2026)."""
    if not any(mark.get("place") == "middle" for mark in marks):
        return ""
    coax = _coax(config)
    length = _decimal(coax.get("finishedLength") if coax.get("lengthBasis") == "finished" else coax.get("cableLength"))
    where = (f"L/2 = {_format(length / 2)} ±{MIDDLE_LABEL_TOLERANCE_MM} мм от торца разъёма А" if length.is_finite() and length > 0
             else f"середина кабеля ±{MIDDLE_LABEL_TOLERANCE_MM} мм")
    return f"средняя — {where} ({TECHNOLOGIST_DEFAULT})"


def _end_mark_tolerance(marks: Sequence[Mapping[str, Any]]) -> str:
    distance = _mark_distances(marks)
    return f"концевые — {distance}" if distance else ""


def _cover_groups(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The clear cover tubes per assembly — the groups of the protective put-on operation; none — []."""
    return next((_coax_protective_tubes(raw, config) for raw in _list(config.get("ops"))
                 if isinstance(raw, Mapping) and raw.get("protective") and raw.get("type") == "coaxInsTut"), [])


def _cover_tolerance(config: Mapping[str, Any], what: str) -> str:
    """The clear cover over a label or the number tube: the mark is at most cover − 10 мм (owner 20.11) and the cover
    overlaps it ≥ 5 мм each side (default 04.12.2026)."""
    groups = _cover_groups(config)
    if not groups:
        return ""  # no clear cover tubes known — no length limit to state
    limits = ", ".join(f"≤ {_format(group['length'] - COAX_COVER_EXTRA_MM)} мм "
                       f"({'средняя' if group['place'] == 'middle' else 'концевые'})" for group in groups)
    return (f"{what} {limits}; ТУТ перекрывает её ≥ {COVER_OVERLAP_MM} мм с каждой стороны "
            f"({TECHNOLOGIST_DEFAULT})")


def _short_label(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]] | None:
    marks = _short_marks(op, config)
    if not marks:
        return None
    # Тексты меток — в таблице «Места установки меток» (пакет ЭТК 04.12): шаг называет только места, допуск — положение.
    places = _mark_places(marks)
    protect = bool(_coax(config).get("markProtect"))
    position = [part for part in (_middle_mark_tolerance(marks, config), _end_mark_tolerance(marks)) if part]
    if op.get("markMaterial") == "tube" and _printer_mark(op):
        steps = [_step("Операция", f"Надеть маркировочную трубку с номером на кабель до монтажа корпусов разъёмов: {places}; "
                                   "усадка — следующей операцией" + (", прозрачная ТУТ — после неё." if protect else "."))]
        steps.append(_step("Контроль", "Проверить текст, место и читаемость номера на трубке.",
                           "; ".join([*position, _STO_MARKING])))
        return steps
    steps = [_step("Операция", "Наклеить этикетки на чистую сухую оболочку ровной обёрткой, без складок и отслоения "
                               f"краёв: {places}.")]
    cover = []
    if protect:
        groups = _cover_groups(config)
        pieces = ", ".join(f"{'центральную' if group['place'] == 'middle' else 'концевые'} {_format(group['length'])} мм — "
                           f"{'на среднюю этикетку' if group['place'] == 'middle' else 'на концевые'}"
                           for group in sorted(groups, key=lambda group: group["place"] != "middle"))
        steps.append(_step("Операция", "Надвинуть предварительно надетую прозрачную ТУТ по центру каждой этикетки"
                                       + (f" ({pieces})" if pieces else "") + " без смещения и смятия; усадка — отдельной "
                                       "операцией."))
        cover = [part for part in (_cover_tolerance(config, "этикетка"),) if part]
    steps.append(_step("Контроль", "Проверить текст, сторону, место и читаемость каждой этикетки"
                       + (" через прозрачную ТУТ" if protect else "") + ".",
                       "; ".join([*position, *cover, _STO_MARKING])))
    return steps


def _short_tut_cut(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    groups = _coax_protective_tubes(op, config)
    material = _tube_material(config, bool(groups), op)
    steps = [_step("Операция", f"Заправить {material} в автомат мерной резки; зазор подающих роликов — без сплющивания "
                               "трубки. Выполнить 2–3 пробных реза.")]
    if groups:
        # production.cutting recognises exactly these batch lines (grouping across batch sizes): keep their wording.
        quantity = _part_quantity(config)
        steps.extend(_step("Операция", f"Нарезать {material}: {_coax_tube_text(group, quantity)}.") for group in groups)
        lengths = "; ".join(f"{_format(group['length'])} мм ({'центральные' if group['place'] == 'middle' else 'концевые'})"
                            for group in groups)
    else:
        pieces, _ = _plain_tube(op, config)
        steps.append(_step("Операция", f"Нарезать партию: {pieces} на сборку."))
        length = _format(_coax(config).get("tutLength"))
        lengths = f"{length} мм" if length != "0" else "длина не задана"
    # Допуск мерной резки ТУТ ±1 мм — принято технологом по умолчанию 04.12.2026 (TUT_CUT_TOLERANCE).
    steps.append(_step("Контроль", "Проверить длину пробных и выборочно — отрезков партии; рез ровный, перпендикулярный, "
                                   "без заусенцев, надрывов и сплющивания.", f"{lengths}; {TUT_CUT_TOLERANCE}"))
    steps.append(_step("Операция", "Уложить отрезки по длинам в чистую тару, вдали от нагрева и солнечных лучей."))
    return steps


def _tubes_accepted(groups: Sequence[Mapping[str, Any]]) -> str:
    """Acceptance of put-on tubes, not the step again: «3 шт. на сборку (35 мм ×2, 55 мм ×1); надрывы и проколы не
    допускаются» (пакет ЭТК 04.12)."""
    total = sum(group["units"] for group in groups)
    if len(groups) == 1:
        return f"{_format(total)} шт. по {_format(groups[0]['length'])} мм на сборку; надрывы и проколы не допускаются"
    pieces = ", ".join(f"{_format(group['length'])} мм ×{_format(group['units'])}" for group in groups)
    return f"{_format(total)} шт. на сборку ({pieces}); надрывы и проколы не допускаются"


def _short_tut_on(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    groups = _coax_protective_tubes(op, config)
    material = _tube_material(config, bool(groups), op)
    if groups and _coax_serial_tube(_coax(config)):
        per_assembly = _tube_per_assembly(groups)
        return [
            _step("Операция", f"Надвинуть {material} на усаженную маркировочную трубку по центру: {per_assembly} на сборку."),
            _step("Контроль", "Трубка с номером закрыта полностью, прозрачная ТУТ без надрывов и проколов; усадка — "
                              "отдельной операцией.", _tubes_accepted(groups)),
        ]
    if groups:
        per_assembly = _tube_per_assembly(groups)
        return [
            _step("Операция", f"Надеть {material} на кабель до монтажа деталей концов: {per_assembly} на сборку."),
            _step("Операция", "Сдвинуть трубки к середине кабеля, вне зон монтажа и нагрева."),
            _step("Контроль", "Проверить количество и длины трубок; надрывов и проколов нет.", _tubes_accepted(groups)),
        ]
    pieces, tolerance = _plain_tube(op, config)
    length = _decimal(_coax(config).get("tutLength"))
    if length.is_finite() and length > 0:
        tolerance = _tubes_accepted([{"length": length, "units": _coax_units(op)}])
    return [
        _step("Операция", f"Надеть {material} до монтажа разъёмов: {pieces} на сборку."),
        _step("Операция", "Отвести трубки от зон пайки и монтажа разъёмов, чтобы они не нагревались на следующих операциях."),
        _step("Контроль", "Проверить количество, типоразмер и порядок трубок; надрывов и проколов нет.", tolerance),
    ]


def _short_mark_tube_heat(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    """The printed marking tube with the factory number is shrunk on its own, before the clear cover goes over it."""
    return [
        _step("Операция", SHRINK_PLACEHOLDER),
        _step("Операция", "Расположить маркировочную трубку с номером по центру кабеля и усадить равномерно горячим "
                          "воздухом через рефлектор без местного перегрева."),
        _step("Контроль", "После охлаждения: трубка плотно облегает кабель, номер читается, смещения и прожогов нет.",
              _mark_distances(_short_marks(op, config))),
    ]


def _short_heat(op: Mapping[str, Any], config: Mapping[str, Any]) -> list[dict[str, str]]:
    # The first step is the material requirement (etk_heat_shrink replaces the placeholder); never a heat-gun setting.
    groups = _coax_protective_tubes(op, config)
    if groups and _coax_serial_tube(_coax(config)):
        return [
            _step("Операция", SHRINK_PLACEHOLDER),
            _step("Операция", f"Расположить прозрачную ТУТ по центру усаженной маркировочной трубки ({_tube_per_assembly(groups)} "
                              "на сборку) и усадить равномерно горячим воздухом через рефлектор без местного перегрева."),
            _step("Контроль", "После охлаждения проверить: номер закрыт полностью и читается, ТУТ плотно облегает "
                              "трубку и кабель; смещения, складок, пузырей и прожогов нет.",
                  "; ".join(part for part in (_cover_tolerance(config, "трубка с номером"),
                                              _mark_distances(_short_marks(op, config))) if part)),
        ]
    if groups:
        return [
            _step("Операция", SHRINK_PLACEHOLDER),
            _step("Операция", f"Расположить прозрачную ТУТ по центру каждой этикетки ({_tube_per_assembly(groups)} на "
                              "сборку) и усадить равномерно горячим воздухом через рефлектор, не сдвигая этикетки и без "
                              "местного перегрева."),
            _step("Контроль", "После охлаждения проверить: этикетка закрыта полностью и читается, ТУТ плотно облегает "
                              "кабель; смещения, складок, пузырей и прожогов нет.",
                  "; ".join(part for part in (_cover_tolerance(config, "этикетка"),
                                              _mark_distances(_short_marks(op, config))) if part)),
        ]
    material = _tube_material(config, False, op)
    return [
        _step("Операция", SHRINK_PLACEHOLDER),
        _step("Операция", f"Надвинуть {material} на соединение с нахлёстом на корпус разъёма и оболочку кабеля и "
                          "равномерно усадить горячим воздухом через рефлектор без смещения и местного перегрева."),
        _step("Контроль", "После охлаждения проверить покрытие и прилегание: открытых участков соединения, складок, "
                          "пузырей и прожогов нет; трубка не проворачивается.", _JOINT_OVERLAP),
    ]


def _short_vswr(config: Mapping[str, Any], fields: Mapping[str, Any]) -> list[dict[str, str]]:
    """Band and limit resolved once; component provenance stays in `coaxVswrNorm`, not in the shop-floor sentence.
    No limit — the result is undetermined and ОТК decides, never a default norm."""
    norm = fields.get("coaxVswrNorm") if isinstance(fields.get("coaxVswrNorm"), Mapping) else {}
    band = _list(norm.get("bandMhz")) + [None, None]
    start = _format(band[0] if band[0] is not None else 1, 2)
    limit = ""
    if not norm:
        band_text, reason = "измерения (не определена — нет данных справочников)", "нет данных справочников"
    else:
        band_text = (f"{start}…{_format(band[1], 2)} МГц" if band[1]
                     else f"от {start} МГц (верхняя граница не определена — нет «Частота до» у разъёмов и кабеля)")
        reason = str(norm.get("reason") or "нет данных разъёмов")
        if norm.get("source") == "customer" and norm.get("vswrMax") is not None:
            basis = str(norm.get("basis") or "").strip()
            limit = f"≤ {_format(norm['vswrMax'], 3)} (норма заказчика" + (f", {basis}" if basis else "") + ")"
        elif norm.get("status") == "ok" and norm.get("vswrMax") is not None:
            limit = f"≤ {_format(norm['vswrMax'], 2)}"
    has_b = bool(str((_coax(config).get("sideB") or {}).get("article") or "").strip())
    scope = _vswr_scope(fields.get("coaxVswrControl"))
    channels = int(_coax_cables(config))
    check = ("Измерить КСВН с двух концов (S11 и S22)" + (f" каждого из {channels} каналов сборки" if channels > 1 else "")
             + (f"; {scope}" if scope else "") + "; сравнить наибольшее значение в полосе с нормой.")
    if not limit:
        check += f" Норма не определена — {reason}: результат не определён, решение принимает ОТК."
    return [
        _step("Операция", f"Прогреть векторный анализатор цепей {VSWR_WARMUP}, задать полосу {band_text} и выполнить "
                          f"полную двухпортовую калибровку на концах обоих измерительных кабелей; метод — по {VSWR_METHOD}."),
        _step("Операция", "Подключить сторону А к порту 1, " + (f"сторону {_end_b()}" if has_b else "второй конец")
              + " — к порту 2; резьбовые разъёмы затянуть динамометрическим ключом, защёлкивающиеся — до фиксации. "
              "Однопортовый замер с нагрузкой 50 Ом — только если сборку нельзя подключить двумя концами, с согласования "
              "ОТК.", vswr_torque(config)),
        _step("Контроль", check, limit or "решение ОТК"),
        _step("Операция", "Записать наибольший КСВН из S11 и S22 в графу «Факт/БРАК»; сборку с превышением нормы отложить в изолятор брака."),
    ]


def coax_short_steps(op: Mapping[str, Any], config: Mapping[str, Any], fields: Mapping[str, Any]) -> list[dict[str, str]] | None:
    """The short resolved steps of a common coax operation, numbered; None — the card with its recipe lines, as before."""
    coax = _coax(config)
    if not coax.get(SHORT_CARDS) or op.get("side"):
        return None
    operation_type = str(op.get("type") or "")
    tape = _printer_mark(op)
    # Printed marking tubes (markMaterial «tube») keep their own print/put-on/shrink cards.
    plain = bool(op.get("protective")) or coax.get("markMaterial") != "tube"
    steps: list[dict[str, str]] | None = None
    if operation_type == "coaxCut":
        steps = _short_cut(op, config, fields)
    elif operation_type == "coaxCutTut" and tape:
        steps = _short_print(op, config)
    elif operation_type == "coaxCutTut" and plain:
        steps = _short_tut_cut(op, config)
    elif operation_type == "coaxInsTut" and (tape or op.get("opKey") == "coaxInsLabel"):
        steps = _short_label(op, config)
    elif operation_type == "coaxInsTut" and plain:
        steps = _short_tut_on(op, config)
    elif operation_type == "coaxHeat" and tape:
        steps = _short_mark_tube_heat(op, config)
    elif operation_type == "coaxHeat" and plain:
        steps = _short_heat(op, config)
    elif operation_type == "coaxVswr":
        steps = _short_vswr(config, fields)
    if steps is None:
        return None
    return [{"number": str(index), **step} for index, step in enumerate(steps, start=1)]


def _add_step_tools(tooling: list[dict[str, Any]], steps: Sequence[Mapping[str, Any]]) -> None:
    """Measuring tools a step names but the card does not list (STEP_TOOLS)."""
    step_text = " ".join(str(step.get("text") or "") for step in steps)
    for pattern, name, inventory in STEP_TOOLS:
        if pattern.search(step_text) and not any(pattern.search(tool["name"]) for tool in tooling):
            number = sum(1 for tool in tooling if tool["section"] == "Инструмент") + 1
            tooling.append({"section": "Инструмент", "number": str(number), "name": name, "inventory_number": inventory,
                            "program": "", "parameters": "", "norm": "", "unit": ""})


def _typed_operation(
    op: Mapping[str, Any], config: Mapping[str, Any], *, position: int, code: str,
    card: OperationCardTemplate | None, cards_by_code: Mapping[str, OperationCardTemplate],
    previous: str, result: str, single: str, is_last: bool, semis: list[dict[str, str]], connector: str,
    warnings: list[str], result_rows: list[dict[str, str]] | None = None, manual: bool = False,
    output: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """One ETK operation from a generator operation (cut, crimp, mount, TUT, coax…): its card with the placeholders
    filled, kit lines, result rows, time and the fields of its sketch. `previous` / `result` — the product names of the
    generator chain (card placeholders), `single` — the name of the one piece it hands on, `semis` — its input,
    `result_rows` — its result rows when the chain set them (a ПФ of the generator's scheme)."""
    wire_data = _wire_data(op, config)
    fields = _typed_fields(op, config)
    printer_labels = op.get("type") == "coaxCutTut" and op.get("markMaterial") == "tape"
    if printer_labels and op.get("parts"):
        warnings.append(f"Операция {position}: лента из состава не расходуется — это расходник маркиратора ZCUT-RT660 (ОБ.102).")
    warnings.extend(_terminal_warnings(op, position, code))
    warnings.extend(_pinout_warnings(op, config, position, code))
    warnings.extend(_shape_warnings(op, config, position, code, {"steps": [{"text": step.text} for step in card.steps]} if card else None))
    replacements = _placeholder_map(op, config, previous, result, wire_data, fields)
    if op.get("type") == "coaxVswr":
        # The connect step of CTRL_VSWR_coax: the torque of this assembly's connectors, not the generic line.
        torque = vswr_torque(config)
        replacements = {**replacements, VSWR_TORQUE_LEGACY: torque, VSWR_TORQUE: torque}
    operation = {
        "position": position, "code": code, "type": str(op.get("type") or ""),
        "side": str(op.get("side") or ""), "connector": connector,
        "connector_article": str(_endpoint(op).get("connArt") or _endpoint(op).get("connName") or ""),
        "template_id": card.source_id if card else str(op.get("templateId") or ""),
        "title": _card_title(card, op) if card else "",
        "card": _resolve_card(card, replacements, fields, cards_by_code, _equipment_links(op),
                              _coax_control_values(op, config, fields) if str(op.get("type") or "").startswith("coax") else None)
        if card else None,
        "components": _components(op, config, code, manual=manual), "semis": semis,
        "result": _result_rows(op, config, result, is_last, single, manual=manual) if result_rows is None else result_rows,
        "result_label": "Изделие" if is_last else "Полуфабрикат",
        "time": _time(op, config, single),
        "times": _times(op, config),
        "fields": fields,
    }
    if op.get("opKey") and not manual:
        operation["opKey"] = str(op["opKey"])
        operation["operation_key"] = f"{code.strip()}::op:{op['opKey']}::{operation['side'].strip()}"
    if _mark_print(op) and result_rows is not None and _mark_items(op):
        operation["result"] = _printed_mark_rows(op, config)  # ПФ схемы: напечатанные метки, а не «Маркировка нанесена»
    _with_output(operation, single, output, single if is_last else "")
    shown = code.strip() or str(op.get("type") or "")  # no card code — the operation type, as «нет карточки» says
    if any(not row["norm"] for row in operation["time"]):
        warnings.append(f"Операция {position} ({shown}): не задана норма времени")  # wording of «Ручная сборка»
    issues = _operation_issues(op, config, code, operation["result"])
    if issues:
        operation["warnings"] = issues
        # A blank quantity is said on the operation only: «Ручная сборка» hands the same splice on with the batch
        # (etk-manual-fixes), and the document warnings stay equal on both paths.
        warnings.extend(f"Операция {position} ({shown}): {issue}" for issue in issues if not issue.startswith(UNRESOLVED_QUANTITY))
    label = str(op.get("label") or "").strip()
    if config.get("topologyVersion") == 1:
        operation.update({"opKey": op["opKey"], "dependsOn": deepcopy(op.get("dependsOn", []))})
        if label:
            operation["title"] = label
            if operation["card"] is not None:
                operation["card"]["name"] = label
    if label and operation["card"] is not None and operation["type"].startswith("coax"):
        # FAKRA/HFM (генератор 25.10): у каждой операции своё название («Обжим центрального контакта (А)»), а не общее имя карты.
        operation["card"]["name"] = label
    short = None
    if operation["card"] is not None:
        if printer_labels:
            tooling = operation["card"]["tooling"]
            label_stock = next((tool for tool in tooling if tool["section"] == "Расходники"
                                and re.search(r"лент|этикет", tool["name"], re.IGNORECASE)), None)
            if label_stock is None:
                label_stock = {"section": "Расходники", "number": str(1 + sum(tool["section"] == "Расходники" for tool in tooling)),
                               "inventory_number": "", "program": "", "parameters": "", "norm": "не задано", "unit": ""}
                tooling.append(label_stock)
            label_stock["name"] = "Лента Vell VL-S641, 18 мм — расходник маркиратора ZCUT-RT660 (ОБ.102)"
        short = coax_short_steps(op, config, fields)
        extra = [] if short is not None else _coax_recipe_steps(op, config)
        if short is not None:
            # Свод инструкций 708К. (17.11): one short resolved list replaces the card steps, not prepended to them.
            operation["card"]["steps"] = short
            if not fields.get("noTooling"):
                _add_step_tools(operation["card"]["tooling"], short)
        if extra:
            operation["card"]["steps"] = [{"number": str(i), "kind": "Операция", "text": text, "tolerance": ""}
                                          for i, text in enumerate(extra, start=1)] + operation["card"]["steps"]
            for i, step in enumerate(operation["card"]["steps"], start=1):
                step["number"] = str(i)
    if operation["card"] is not None and (laser := _laser_mark(op)) is not None:
        operation["card"]["steps"] = _with_mark_step(operation["card"]["steps"], _laser_step_text(laser))
    if operation["card"] is not None and _mark_fit(op):
        operation["card"]["steps"] = _mark_fit_steps(operation["card"]["steps"])
    if operation["card"] is not None and code.strip() == XT90_SOLDER_CODE:
        operation["card"]["steps"] = _xt90_no_vice(operation["card"]["steps"])
    if operation["card"] is not None and _sleeve_kind(op) in {"tube", "corrugated"}:
        operation["card"]["steps"] = (_long_tube_card_steps(op, operation["card"]["steps"])
                                      if _sheet_rules(config) and code.strip() == "INS_TUT_long" and op.get("type") == "insWrap" and _sleeve_kind(op) == "tube"
                                      else _sleeve_steps(op, operation["card"]["steps"]))
        _sleeve_tools(operation["card"]["tooling"], op)
        if op.get("type") == "insWrap":
            operation["card"]["defects"] = SLEEVE_DEFECTS[_sleeve_kind(op)]
    if operation["card"] is not None and _bare_sleeve_splice(op):
        operation["card"]["steps"] = _bare_sleeve_steps(op, config)
        operation["card"]["defects"] = BARE_SLEEVE_DEFECTS
    if operation["card"] is not None and _kd_print(op) and (marks := _mark_items(op)):
        operation["card"]["steps"] = _with_mark_step(
            operation["card"]["steps"], "Маркировка на трубке: " + "; ".join(_kd_print_text(item) for item in marks))
    if operation["card"] is not None and op.get("type") == "cutTut" and (media := _mark_media(op)) is not None:
        operation["card"]["steps"] = _with_mark_step(operation["card"]["steps"], _media_step_text(media, op))
        if (cover := _cover_cut(config)) is not None:
            operation["card"]["steps"] = _with_mark_step(operation["card"]["steps"], _cover_step_text(cover, op))
    if config.get("mode") == "rework":
        operation["title"] = label
        if operation["card"] is not None:
            operation["card"]["name"] = label
        if op.get("type") in {"stripCable", "tin"}:
            length = str(config["rework"]["stripLength"])
            action = "Зачистить" if op["type"] == "stripCable" else "Облудить зачищенный"
            instruction = {"kind": "Операция", "text": f"{action} конец {_side_label(op)}: длина зачистки {length} мм. "
                           "В этой операции обрабатывать только указанный конец.", "tolerance": ""}
            if operation["card"] is not None:
                operation["card"]["steps"] = [{**step, "number": str(index)} for index, step in enumerate(
                    [instruction, *operation["card"]["steps"]], start=1)]
    if op.get("type") == "insMark" and _kd_marks(_mark_items(op)):
        # Маркировка по КД: ход операции, дефекты, оборудование и время — по видам меток (etk_marking).
        apply_marking(operation, op, _mark_items(op), _part_quantity(config), warnings)
    if not _housing_only(op):
        apply_requirements(operation, _short_shrink_op(op, config) if short is not None else op, config)
    if operation["card"] is not None:
        _tube_cut_tolerance(operation["card"]["steps"], op)
    # The sheet's words: no «ДИ», «Полуфабрикат N», 2РМ; «по КД» → the card's own value (etk_wording).
    apply_wording(operation["card"], op, _wording_values(op, fields, semis))
    if operation["card"] is not None:
        _shape_steps(operation["card"], op)
    return operation


def _mm(value: object) -> str:
    """«5» / «5мм» / «5,5 мм» → «5 мм», «5,5 мм»; text that is not a length — as is."""
    text = str(value or "").strip()
    number = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(?:мм)?", text)
    return f"{_format(number.group(1))} мм" if number else text


def _ends_text(values: Mapping[str, str]) -> str:
    """One length for one end or for equal ends; «А 5 мм, В 7 мм» for two different."""
    known = {end: value for end, value in values.items() if value}
    if len(set(known.values())) <= 1:
        return next(iter(known.values()), "")
    return ", ".join(f"{_side_ru(end)} {value}" for end, value in known.items())


_TUBE_ROW = re.compile(r"(?<![\w-])(?:ТУТ|ТТК)|термоуса[жд]", re.IGNORECASE)
_TUBES_ON_ROW = re.compile(r"(?:трубк[аи]|термоусадк[аи])\s+надет", re.IGNORECASE)
# A row that tells the state of the incoming item («Сторона А собрана: провода припаяны к разъёму …», «Термоусадка надета,
# надета оплётка») is not a tube piece even when it names a tube inside.
_STATE_ROW = re.compile(r"надет|усажен|собран|припаян|вставлен|обжат|установлен|смонтирован", re.IGNORECASE)


def _wording_values(op: Mapping[str, Any], fields: Mapping[str, Any], semis: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the operation's data says for the «по КД» of its card steps (etk_wording.kd_text); empty — the card lacks it.
    The tubes: the operation's own materials and its ПФ input rows of tube pieces (coordinator 12.12: never «нет в карте»
    for data the card carries); wires that come in with the tubes already on («…; трубка надета на провода») — `tubesOn`."""
    values: dict[str, Any] = {}
    cut = str(fields.get("lengthKd") or "").strip()
    lengths = _sleeve_lengths(op) if op.get("type") == "cutTut" else []
    if cut:
        values["cut"] = re.sub(r"(\d)\s*мм$", r"\1 мм", cut)
    elif lengths:
        values["cut"] = ", ".join(f"{_format(length)} мм" for length in lengths)
    strip = fields.get("strip") if isinstance(fields.get("strip"), Mapping) else {}
    by_end = {end: _mm(strip.get(f"len{end}")) if strip.get(end.lower()) else "" for end in ("A", "B")}
    cores = {end: _mm(strip.get(f"core{end}")) for end in ("A", "B")}
    values.update({"stripA": by_end["A"], "stripB": by_end["B"], "strip": _ends_text(by_end), "core": _ends_text(cores)})
    if _decimal(op.get("wrapLen")) > 0:
        values["wrap"] = f"{_format(op.get('wrapLen'))} мм"
    tubes = put_on_context(op)[1]
    # A coax or marking-tube put-on receives other chains' tubes too (the clear cover, the black ends): only its own list.
    own_only = str(op.get("type") or "").startswith("coax") or bool(op.get("markTube"))
    rows = [] if own_only else [row for row in semis if isinstance(row, Mapping) and _TUBE_ROW.search(str(row.get("name") or ""))
                                and not _STATE_ROW.search(str(row.get("name") or ""))]
    if not tubes and rows:
        tubes = "; ".join(f"{row['name']} — {_format(row.get('norm'))} шт." if _decimal(row.get("norm")) > 0 else str(row["name"])
                          for row in rows)
    values["tubes"] = tubes
    values["tubesOn"] = any(isinstance(row, Mapping) and _TUBES_ON_ROW.search(str(row.get("name") or "")) for row in semis)
    values["marks"] = bool(fields.get("marks") or fields.get("coaxMarks") or op.get("markTexts") or op.get("marks"))
    endpoint = _endpoint(op)
    values["housing"] = str(endpoint.get("connArt") or endpoint.get("connName") or "").strip()
    values["contacts"] = str(endpoint.get("termArt") or endpoint.get("termName") or "").strip()
    return values


# «Проверить длину L пробных образцов (тестовый рез)», «Замерить длину тестовых отрезков».
def _tubes_on_numbers(operations: Sequence[dict[str, Any]]) -> None:
    """«отрезки ТУТ (надеты на провода в операции ‹…›)» (etk_wording.TUBES_ON): the number of the nearest earlier
    operation that put tubes on wires; none found — «в предыдущей операции»."""
    for index, operation in enumerate(operations):
        for step in (operation.get("card") or {}).get("steps") or []:
            if TUBES_ON not in str(step.get("text") or ""):
                continue
            earlier = next((item for item in reversed(operations[:index]) if item.get("type") in {"insTut", "coaxInsTut"}), None)
            number = earlier.get("position") if earlier else None
            step["text"] = (step["text"].replace(TUBES_ON, _op_number(int(number))) if isinstance(number, int)
                            else step["text"].replace(f"в операции {TUBES_ON}", "в предыдущей операции"))


_TUBE_LENGTH_CHECK = re.compile(r"длин\S*\s+(?:L\s+)?(?:пробн|тестов)|длин\S*\s+L\b.*тестов\S*\s+рез", re.IGNORECASE)


def _tube_cut_tolerance(steps: list[dict[str, Any]], op: Mapping[str, Any]) -> None:
    """A heat-shrink tube cut (CUT_TUT_*, CUT_NEYLON): its «[L КД] мм» check tolerance had no number — the lengths the
    cut knows with the accepted tube tolerance (TUT_CUT_TOLERANCE), the technologist's own tolerance when he set one.
    PVC / corrugated tubes have their own steps (`_sleeve_steps`)."""
    if op.get("type") != "cutTut" or _sleeve_kind(op) in {"tube", "corrugated"} or not (lengths := _sleeve_lengths(op)):
        return
    tolerance = str(op.get("cutTolerance") or "").strip() or TUT_CUT_TOLERANCE
    for step in steps:
        if step.get("kind") == "Контроль" and str(step.get("tolerance") or "").strip() == "по КД" \
                and _TUBE_LENGTH_CHECK.search(str(step.get("text") or "")):
            step["tolerance"] = f"{', '.join(f'{_format(length)} мм' for length in lengths)}; {tolerance}"


UNRESOLVED_QUANTITY = "количество результата не определено"


def _operation_issues(op: Mapping[str, Any], config: Mapping[str, Any], code: str, result: Sequence[Mapping[str, Any]]) -> list[str]:
    """What the technologist must resolve in the operation's input (audit 23.11): no wires on a side operation, a
    result without quantity, a printer card on a marking installation. Unknown stays unknown — nothing is defaulted."""
    issues: list[str] = []
    no_wires = bool(_kind(op)) and not _wires(op, config) and not (
        config.get("topologyVersion") == 1 and _list(op.get("physicalEnds")))
    if no_wires:
        issues.append("не заданы провода — количество результата не определено; укажите провода стороны в генераторе")
    elif any(not str(row.get("norm") or "").strip() for row in result if isinstance(row, Mapping)):
        issues.append(f"{UNRESOLVED_QUANTITY} — проверьте провода и количество во входе генератора")
    if op.get("markPhase") == "install" and code.strip().upper().startswith("PRINT_"):
        issues.append(f"шаблон печати {code.strip()} выбран для монтажа меток — название, оснастка и норма времени карты "
                      "не соответствуют операции; выберите шаблон монтажа в генераторе")
    return issues


CUT_TIME_TYPES = frozenset({"cutWire", "cutWireStrip", "cutWireCrimp", "cutTut", "cutTutLong"})


def _times(op: Mapping[str, Any], config: Mapping[str, Any] | None = None) -> dict[str, str]:
    times = {name: "" if op.get(key) is None else str(op[key]) for name, key in (
        ("operation_seconds", "tOp"), ("setup_seconds", "tPrep"), ("machine_seconds", "tMachine"))}
    # Правила 5: у резки «время операции» — норма БД.ОП на один отрез, а «на партию» считается по скорости станка; шапка листа называет
    # обе цифры по смыслу, а не «на шт.» рядом с суммой, с которой оно не сходится.
    if config is not None and _sheet_rules(config) and str(op.get("type") or "") in CUT_TIME_TYPES:
        times["each_label"] = "на отрез"
        times["batch_label"] = "на партию (по скорости станка)"
    # Правила 5: у «Погонной» операции (длинная трубка) время на штуку в шапке — от длины по узлам строки БД.ОП (33 с на 1400 мм), а не запасное
    # «время операции» строки, с которым итог на партию не сходился.
    if config is not None and _sheet_rules(config) and (seconds := _long_tube_seconds(op)) is not None:
        times["operation_seconds"] = _format(seconds)
    return times


def _physical_topology(config: Mapping[str, Any]) -> dict[str, Any]:
    """One edge per physical segment; connectors and splices share nodes, loose ends never do."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    wires = {wire.get("idx"): wire for wire in config.get("wires") or [] if isinstance(wire, Mapping)}

    def node(end: Mapping[str, Any]) -> str:
        kind = end["kind"]
        point = end["end"]
        identity = end["epId"] if kind == "pin" else end["spliceId"] if kind == "splice" else f"{point['idx']}.{point['unit']}.{point['side']}"
        key = f"{kind}:{identity}"
        if key not in nodes:
            label = (end.get("label") or end.get("conn") or end.get("epId")) if kind == "pin" else (
                end.get("label") or f"Сросток {end['spliceId']}") if kind == "splice" else (
                end["material"]["art"] or end["material"]["name"]) if kind == "lug" else "Свободный конец"
            nodes[key] = {"id": key, "conn": label, "side": "", "depth": 0, "kind": kind}
        return key

    for segment in _connections(config):
        edges.append({"from": node(segment["from"]), "to": node(segment["to"]), "wires": [segment["wire"]],
                      "count": 1, "length": float(_decimal(wires.get(segment["idx"], {}).get("length"))),
                      "idx": segment["idx"], "unit": segment["unit"],
                      **({"shield": True} if segment.get("shield") else {})})
    # Layout depth is undirected: physical A/B are not connector sides, and jumpers can form loops.
    neighbours: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        neighbours[edge["from"]].append(edge["to"])
        neighbours[edge["to"]].append(edge["from"])
    seen: set[str] = set()
    for root in nodes:
        if root in seen:
            continue
        seen.add(root)
        pending = [root]
        for current in pending:
            for peer in neighbours[current]:
                if peer not in seen:
                    seen.add(peer)
                    nodes[peer]["depth"] = nodes[current]["depth"] + 1
                    pending.append(peer)
    return {"nodes": list(nodes.values()), "edges": edges}


def _topology(config: Mapping[str, Any]) -> dict[str, Any]:
    if config.get("topologyVersion") == 1:
        return _physical_topology(config)
    nodes: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    splice = next((item for item in config.get("ops") or [] if item.get("type") == "splice"), None)
    # wireSources name the source connector by its BOM name (connName), nodes are keyed by article: map both.
    aliases: dict[str, str] = {}

    def node(identifier: str, connector: str, side: str = "") -> dict[str, Any]:
        if identifier not in by_id:
            by_id[identifier] = {"id": identifier, "conn": connector, "side": side, "depth": 0}
            nodes.append(by_id[identifier])
        return by_id[identifier]

    for op in config.get("ops") or []:
        if _kind(op) not in {"prs", "ins", "sdr"}:
            continue
        endpoint = _endpoint(op)
        connector = str(endpoint.get("connArt") or endpoint.get("connName") or "")
        if not connector:
            continue
        identifier = connector
        if op.get("side") == "B" and identifier in by_id and by_id[identifier]["side"] == "A":
            identifier += " (В)"
        node(identifier, connector, str(op.get("side") or ""))
        for alias in (endpoint.get("connName"), endpoint.get("connArt")):
            if alias:
                aliases.setdefault(str(alias), identifier)
        per_edge: dict[tuple[str, str], float] = {}
        sources = op.get("wireSources") if isinstance(op.get("wireSources"), list) else []
        for index, wire in enumerate(_wires(op, config)):
            source = str(sources[index] or "") if index < len(sources) else ""
            source = aliases.get(source, source)
            if source and source != identifier:
                node(source, source)
                pair = (source, identifier)
            elif not source and splice:
                hub = node("Сростки", f"Сростки ×{op.get('units') or splice.get('units') or 1}")
                hub["kind"] = "splice"
                pair = ("Сростки", identifier) if op.get("side") == "B" else (identifier, "Сростки")
            else:
                continue
            edge = edges.setdefault(pair, {"from": pair[0], "to": pair[1], "wires": [], "lengths": [], "count": 0})
            per_edge[pair] = per_edge.get(pair, 0) + float(_number(wire.get("qty"), Decimal(1)))
            edge["count"] = max(edge["count"], per_edge[pair])
            name = str(wire.get("art") or wire.get("name") or "")
            if name not in edge["wires"]:
                edge["wires"].append(name)
                edge["lengths"].append(float(_decimal(wire.get("length"))))
    for _ in nodes:
        moved = False
        for edge in edges.values():
            next_depth = by_id[edge["from"]]["depth"] + 1
            if by_id[edge["to"]]["depth"] < next_depth:
                by_id[edge["to"]]["depth"] = next_depth
                moved = True
        if not moved:
            break
    return {
        "nodes": nodes,
        "edges": [{
            "from": edge["from"], "to": edge["to"], "wires": edge["wires"],
            "count": edge["count"],
            "length": edge["lengths"][0] if edge["lengths"] and len(set(edge["lengths"])) == 1 else 0,
        } for edge in edges.values()],
    }


def _advances_chain(op: Mapping[str, Any]) -> bool:
    """Whether the operation's result becomes the semi-finished product the next operation takes. TUT pieces and the
    side work on them (cut / put on wires / end caps / folding / stripping) do not move the product name on."""
    operation_type = op.get("type")
    return operation_type not in {"cutTut", "coaxCutTut", "endCap", "foldCore", "stripCable"} and not (
        operation_type == "insTut" and not op.get("harness") and not _mark_tube(op)
    ) and not _mark_print(op)


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _chain_results(config: Mapping[str, Any]) -> list[str]:
    """The product name every generator operation hands on, replaying build_etk's previous_result chain (along the
    generator's own ПФ scheme when it drew one) — with the end letters of the config, also when read outside a build."""
    with end_letters(end_letters_of(config)):
        return _replayed_results(config)


def _replayed_results(config: Mapping[str, Any]) -> list[str]:
    if config.get("mode") == "rework":
        return [link.result for link in _generator_chain(_list(config.get("ops")), config, [])]
    scheme = _scheme_chain([op for op in _list(config.get("ops")) if isinstance(op, Mapping)], config)
    if scheme is not None:
        return [link.result for link in scheme]
    chain: list[Mapping[str, Any]] = []
    names: list[str] = []
    for op in _list(config.get("ops")):
        if not isinstance(op, Mapping):
            continue
        names.append(_result_name(op, config, "", [*chain, op]))
        if _advances_chain(op):
            chain.append(op)
    return names


def operation_time_summary(operation: Mapping[str, Any], quantity: Decimal) -> tuple[Decimal, bool]:
    """Known minutes and whether the total is incomplete; explicit zero remains a known norm."""
    def number(raw: Any) -> Decimal | None:
        if raw is None or isinstance(raw, bool) or not str(raw).strip():
            return None
        try:
            value = Decimal(str(raw).strip().replace(",", "."))
        except (InvalidOperation, ValueError):
            return None
        return value if value.is_finite() and value >= 0 else None

    times = operation.get("times") if isinstance(operation.get("times"), Mapping) else {}
    # Historical generated rows stored zero even when the source norm was blank.
    # A source zero (including numeric 0) or a row without generated provenance is explicit.
    missing_source = "times" in operation and not str(
        times.get("operation_seconds") if times.get("operation_seconds") is not None else ""
    ).strip()
    rows = _list(operation.get("time"))
    if rows:
        values = [number(row.get("norm")) if isinstance(row, Mapping) else None for row in rows]
        values = [None if missing_source and value == 0 else value for value in values]
        return sum((value for value in values if value is not None), Decimal(0)), any(value is None for value in values)
    seconds = number(times.get("operation_seconds"))
    return (seconds * quantity / 60, False) if seconds is not None else (Decimal(0), True)


def _row_minutes(operation: Mapping[str, Any]) -> Decimal | None:
    """Complete row norm, or None for absent/incomplete rows (never an invented zero)."""
    if not _list(operation.get("time")):
        return None
    minutes, unknown = operation_time_summary(operation, Decimal(1))
    return None if unknown else minutes


def _operation_minutes(operation: Mapping[str, Any], quantity: Decimal) -> Decimal:
    """The ETK time norm of the operation, minutes per batch; an operation without time rows (moved from SUPPLYMAP)
    counts its seconds per unit × batch (no setup, ETK_VERSION 4)."""
    return operation_time_summary(operation, quantity)[0]


def _document_batch(document: Mapping[str, Any]) -> Decimal:
    """The batch the ETK's time rows are counted for: the config's partQty, else the kit's part_quantity, else 1."""
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    kit = document.get("kit") if isinstance(document.get("kit"), Mapping) else {}
    quantity = _decimal(config.get("partQty")) or _decimal(kit.get("part_quantity"))
    return quantity if quantity > 0 else Decimal(1)


def operation_norms(document: Mapping[str, Any] | None) -> tuple[Decimal, tuple[Decimal | None, ...]]:
    """The ETK's own time norms — what production plans by: the batch the ETK is counted for and, for every operation
    of the document in order, its norm in minutes per batch — Σ of its time rows, as the ETK shows them and the block
    scheme sums them. None means absent or incomplete rows; `operation_time_summary` supplies the numeric lower
    bound and the unknown-time flag, and only absent rows may fall back to the card's seconds per unit."""
    if not isinstance(document, Mapping):
        return Decimal(1), ()
    operations = [item for item in _list(document.get("operations")) if isinstance(item, Mapping)]
    return _document_batch(document), tuple(_row_minutes(operation) for operation in operations)


def norms_include_setup(document: Mapping[str, Any] | None) -> bool:
    """An ETK built before ETK_VERSION 4 has the card's setup (tPrep) inside its time norms."""
    return isinstance(document, Mapping) and int(_decimal(document.get("schema_version"))) < 4


def _route_ops(document: Mapping[str, Any], *, strict: bool) -> tuple[list[RouteOp], str, Decimal]:
    """The operations as the block scheme sees them (position = 1-based place in `operations`), the final product's
    name and the batch. Not strict (a stored document on read): a config the names cannot be replayed from gives
    the names of the result rows instead of failing the read."""
    operations = [item for item in _list(document.get("operations")) if isinstance(item, Mapping)]
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    kit = document.get("kit") if isinstance(document.get("kit"), Mapping) else {}
    config_ops = [item for item in _list(config.get("ops")) if isinstance(item, Mapping)]
    aligned = len(config_ops) == len(operations)
    try:
        results = _chain_results(config) if aligned else []
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        if strict:
            raise
        results = []
    quantity = _document_batch(document)
    ops: list[RouteOp] = []
    for position, operation in enumerate(operations, start=1):
        source = config_ops[position - 1] if aligned else operation
        rows = "; ".join(dict.fromkeys(
            str(row["name"]) for row in _list(operation.get("result")) if isinstance(row, Mapping) and row.get("name")
        ))
        name = (results[position - 1] if results else "") or rows or str(operation.get("title") or operation.get("code") or "")
        ops.append(RouteOp(
            position=position, type=str(source.get("type") or operation.get("type") or ""),
            code=str(operation.get("code") or ""), name=name or f"Операция {position}",
            minutes=_operation_minutes(operation, quantity),
            unknown_time=operation_time_summary(operation, quantity)[1],
            side=str(source.get("side") or operation.get("side") or ""), key=str(source.get("opKey") or ""),
        ))
    return ops, str(config.get("assemblyName") or kit.get("name") or ""), quantity


# Вкладки генератора (13.10): типовые — «Межплатная» и «КОАКС» — режут ЭТК на ПФ сами (domain/pf_split.py);
# «Ручная сборка» — свои блоки. «Сложная сборка» с 16.10 тоже (владелец, 713К.4 КБ1: «нам нужно понимать иерархию» —
# резки одним ПФ, а не ПФ на операцию); правка — в «Править ПФ».
TYPICAL_TABS = frozenset({"inter", "coax"})
COMPLEX_TAB = "complex"
SPLIT_TABS = TYPICAL_TABS | {COMPLEX_TAB}
# Операции, которые генератор ставит только на «Сложной сборке» (сростки, герметизация, складывание жилы).
_COMPLEX_TYPES = frozenset({"splice", "seal", "foldCore"})


def generator_tab(config: Mapping[str, Any] | None) -> str:
    """The generator tab a build config came from: «manual», «coax», «inter» or «complex»; "" — no config (an ETK
    moved from SUPPLYMAP). The generator says it (`tab`, since 13.10); an older config is told by what only «Сложная
    сборка» writes: a big-assembly flag, splices, sealing, a folded core, a connector label."""
    if not isinstance(config, Mapping) or not config:
        return ""
    if config.get("mode") == "rework":
        return "rework"
    if config.get("mode") == MANUAL_MODE:
        return MANUAL_MODE
    tab = str(config.get("tab") or "").strip()
    if tab in TYPICAL_TABS or tab == COMPLEX_TAB:
        return tab
    if config.get("mode") == "coax":
        return "coax"
    ops = [item for item in _list(config.get("ops")) if isinstance(item, Mapping)]
    endpoints = [item.get(name) for item in ops for name in ("ep", "epB") if isinstance(item.get(name), Mapping)]
    if (config.get("bigAssembly") or any(item.get("type") in _COMPLEX_TYPES for item in ops)
            or any(str(end.get("label") or "").strip() or end.get("fold") for end in endpoints)):
        return COMPLEX_TAB
    return "inter"


def _generated_split(ops: Sequence[RouteOp], final_name: str, current: Route | None = None, *,
                     config: Mapping[str, Any] | None = None) -> Route | None:
    """The generator's ПФ split; its ПФ names call the second end as the card's `endLetters` say (`config`)."""
    try:
        return generator_split(ops, final_name, current, end_b="Б" if end_letters_of(config) else "В")
    except (RouteError, KeyError, ValueError):
        return None


def _route(
    document: Mapping[str, Any], *, strict: bool, warnings: list[str] | None = None,
) -> dict[str, Any] | None:
    """`document.route` of an assembled document. strict (the build): a hand-edited `build_config.route` must be
    valid — an error stops the build. Otherwise (the read path) the first scheme that fits wins, then the derived one.

    A config scheme the generator drew itself (`build_config.route.source` «generated», «Сложная сборка» 16.10) is
    checked the same way but stored as generated, so a later hand edit («Сохранить ПФ») wins over it on a rebuild; one
    that does not fit the operations does not stop the build — the generator's ПФ rule goes instead, with a warning."""
    ops, final_name, quantity = _route_ops(document, strict=strict)
    if not ops:
        return None
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    stored = document.get("route") if isinstance(document.get("route"), Mapping) else {}
    drawn = config.get("route")
    drawn_generated = isinstance(drawn, Mapping) and drawn.get("source") == "generated"
    candidates = [(drawn, True)] if strict else [
        (stored, bool(stored) and stored.get("source") != "derived"),
        (drawn, True),
    ]
    route = None
    failed: RouteError | None = None
    for raw, manual in candidates:
        if not raw:
            continue
        try:
            route = parse_route(raw, ops, final_name, manual=manual)
            if (raw is stored and stored.get("source") == "generated") or (raw is drawn and drawn_generated):
                route = _replace(route, generated=True)
            break
        except RouteError as error:
            if strict and not drawn_generated:
                raise
            failed = error
    # A generator tab cuts its ETK into ПФ by itself (owner 13.10, «Сложная сборка» since 16.10) — only a config that
    # says its tab, so a rebuild of an old config keeps its scheme until the generator builds it anew.
    if route is None and strict and (drawn_generated or str(config.get("tab") or "").strip() in SPLIT_TABS):
        route = _generated_split(ops, final_name, config=config)
        if failed is not None and warnings is not None:
            warnings.append(f"{failed} — схема генератора не подошла к операциям ЭТК, "
                            + ("ПФ разбиты по правилу генератора" if route else "ПФ — по операции"))
    if route is None and config.get("mode") == "rework":
        route = _replace(chain_route(ops, final_name), manual=False, generated=True)
    route = route or derive_route(ops, final_name)
    if strict and config.get("mode") == "coax":
        validate_coax_finishing(route, ops)
    totals = route_totals(route, {op.position: op.minutes for op in ops}, quantity,
                            unknown_positions={op.position for op in ops if op.unknown_time})
    if config.get("topologyVersion") == 1 and route.generated and all(edge.per_unit == 1 for edge in route.edges):
        # These edges encode precedence, not repeated material inputs. Shared ancestors ran only once.
        parents: dict[str, list[str]] = defaultdict(list)
        for edge in route.edges:
            parents[edge.target].append(edge.source)
        for block in route.blocks:
            upstream = {block.key}
            pending = [block.key]
            for key in pending:
                for parent in parents[key]:
                    if parent not in upstream:
                        upstream.add(parent)
                        pending.append(parent)
            totals[block.key] = _replace(totals[block.key], rolled_minutes=sum(
                (totals[key].unit_minutes for key in upstream), Decimal(0)))
    return route_json(route, totals)


def propose_route(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """«Предложить разбивку на ПФ»: the ПФ split the ETK should have — «Ручная сборка» its own blocks
    (`build_config.route`, else the chain of its list), any other ETK the generator's rule over its operations and
    current scheme. {route, same, rule}: `same` — the ETK is already cut so; nothing is saved. None — no operations."""
    if not isinstance(document, Mapping):
        return None
    ops, final_name, quantity = _route_ops(document, strict=False)
    if not ops:
        return None
    current_json = document_route(document)
    current = parse_route(current_json, ops, final_name, manual=True) if current_json else None
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    route: Route | None = None
    rule = "generator"
    if generator_tab(config) == "rework":
        rule = "blocks"
        route = _replace(chain_route(ops, final_name), manual=False, generated=True)
    if generator_tab(config) == MANUAL_MODE:
        rule = "blocks"
        try:
            route = parse_route(config["route"], ops, final_name, manual=True) if config.get("route") else chain_route(ops, final_name)
        except RouteError:
            route = None
    if route is None:
        rule = "generator"
        route = _generated_split(ops, final_name, current, config=config) or derive_route(ops, final_name)
    # A scheme still «one ПФ per operation» (`derived`) is not cut into ПФ even when the split comes out the same
    # (cut, crimp A, side A, crimp B, side B — a ПФ per operation): the proposal names the ПФ and launches by them.
    return {
        "route": route_json(route, route_totals(route, {op.position: op.minutes for op in ops}, quantity,
                            unknown_positions={op.position for op in ops if op.unknown_time})),
        "same": same_split(route, current) and (current_json or {}).get("source") != "derived",
        "rule": rule,
    }


# ── Ручная сборка (владелец 04.10): кастомные и нетиповые провода, под которые типовые генераторы не подходят.
# Технолог сам набирает операции — карточки из библиотеки (libraryOp) и свои (customOp: название, норма, ход операции,
# контроль с допуском, оснастка). Схема полуфабрикатов здесь всегда ручная: `build_config.route`, без неё — цепочка
# по списку; производство идёт по ней. Режимы типовых генераторов этот путь не трогает (их ЭТК прежние байт в байт).
MANUAL_MODE = "manual"
LIBRARY_OP = "libraryOp"
TOOL_SECTIONS = ("Инструмент", "Оборудование", "Расходники")
# Операции типового генератора (05.10: генератор и ручная сборка — одна модель, блоки с операциями). Такая операция
# в ручной сборке идёт со своими полями как есть (провода, длины, терминалы, нормы) и собирается тем же типовым кодом,
# что и в генераторе, — без потерь при переводе в libraryOp.
GENERATOR_TYPES = frozenset({
    "cutWire", "cutWireStrip", "cutWireCrimp", "cutTut", "insTut", "heatTut", "endCap", "foldCore", "stripCable",
    "twist", "tin", "insMark", "seal", "insWrap", "prsTerm", "insTerm", "solderConn", "splice", "insHousing",
    "coaxCut", "coaxCutTut", "coaxStrip", "coaxPin", "coaxPinCrimp", "coaxShield", "coaxSolderShield", "coaxInsSleeve", "coaxInsTut",
    "coaxHeat", "coaxHousing", "coaxCapCrimp", "coaxCapScrew", "coaxConnColor", "coaxSupportCrimp", "coaxVswr",
})


def _manual_error(message: str) -> ValueError:
    return ValueError(f"Ручная сборка: {message}")


def _manual_text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _manual_amount(value: object, default: Decimal) -> Decimal | None:
    """A number the technologist typed: empty → default, else a finite decimal (comma allowed); None — not a number."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip().replace(" ", "").replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


@dataclass(frozen=True)
class _ManualOp:
    position: int
    source: Mapping[str, Any]
    kind: str
    label: str
    code: str
    card: OperationCardTemplate | None
    quantity: Decimal           # pieces of work per one item
    operation_seconds: Decimal  # per piece
    setup_seconds: Decimal      # per batch
    product: str                # what it hands on, unless it closes a block (then the block's name)
    generator: bool = False     # a typed generator operation (GENERATOR_TYPES)
    previous: str = ""          # generator chain: the product it takes (card placeholders, its result name)


def _manual_ops(
    config: Mapping[str, Any], find_card: CardFinder, warnings: list[str],
) -> list[_ManualOp]:
    raw = config.get("ops")
    if not isinstance(raw, list) or not raw:
        raise _manual_error("добавьте хотя бы одну операцию — из библиотеки или свою")
    result: list[_ManualOp] = []
    previous = ""  # the generator chain over the list: a generator operation names its product after the one before
    chain: list[Mapping[str, Any]] = []  # the generator operations behind `previous` (the state it is folded from)
    seed = ""  # the hand-written product the chain started from
    for position, op in enumerate(raw, start=1):
        if not isinstance(op, Mapping):
            raise _manual_error(f"операция {position} — непонятная запись")
        kind = _manual_text(op.get("type"))
        card = None
        generator = kind in GENERATOR_TYPES
        if generator:
            card = find_card(op)
            code = card.code if card else _manual_text(op.get("opNum"))
            label = _manual_text(op.get("label")) or (card.name if card else "") or code or kind
            if card is None:
                warnings.append(_card_warning(op, position, code))
        elif kind == LIBRARY_OP:
            template = _manual_text(op.get("templateId"))
            if not template:
                raise _manual_error(f"операция {position}: не выбрана карточка из библиотеки")
            card = find_card(op)
            label = _manual_text(op.get("label")) or (card.name if card else "") or f"Операция {position}"
            code = card.code if card else _manual_text(op.get("opNum"))
            if card is None:
                warnings.append(f"Операция {position} ({label}): нет карточки {code or template} в библиотеке" + _card_missing_mark())
        elif kind == CUSTOM_OP:
            label, code = _manual_text(op.get("label")), ""
            if not label:
                raise _manual_error(f"операция {position}: укажите название своей операции")
        else:
            raise _manual_error(
                f"операция {position}: непонятный вид операции — выберите карточку из библиотеки или «Своя операция»"
            )
        named = f"операция {position} «{label}»"
        # A generator operation counts its own pieces (wires, terminals, TUT segments): no «на изделие» multiplier.
        quantity = Decimal(1) if generator else _manual_amount(op.get("qty"), Decimal(1))
        if quantity is None or quantity <= 0:
            raise _manual_error(f"{named}: количество на изделие должно быть числом больше нуля")
        setup = _manual_amount(op.get("tPrep"), Decimal(0))
        if setup is None or setup < 0:
            raise _manual_error(f"{named}: время подготовки должно быть числом не меньше нуля")
        seconds = _manual_amount(op.get("tOp"), Decimal(0))
        if seconds is None or seconds < 0:
            raise _manual_error(f"{named}: время на штуку должно быть числом не меньше нуля")
        if generator:
            chain_previous = previous
            written = _manual_text(op.get("result"))
            product = written or _result_name(op, config, previous, [*chain, op], seed)
            if _advances_chain(op):
                previous = product
                chain, seed = ([], written) if written else ([*chain, op], seed)
        else:
            chain_previous = ""
            product = previous = _manual_text(op.get("result")) or f"Полуфабрикат после «{label}»"
            chain, seed = [], product
        result.append(_ManualOp(position, op, kind, label, code, card, quantity, seconds, setup, product,
                                generator, chain_previous))
    return result


def _manual_list(op: _ManualOp, key: str, what: str) -> list[Any]:
    value = op.source.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _manual_error(f"операция {op.position} «{op.label}»: {what} должны быть списком")
    return value


def _manual_steps(op: _ManualOp) -> list[dict[str, str]]:
    """Steps of an own operation, numbered; a «Контроль» step keeps its допуск (shown highlighted in the ETK)."""
    steps: list[dict[str, str]] = []
    for item in _manual_list(op, "steps", "шаги хода операции"):
        if isinstance(item, Mapping):
            text, kind, tolerance = (_manual_text(item.get(key)) for key in ("text", "kind", "tolerance"))
        elif isinstance(item, str):
            text, kind, tolerance = item.strip(), "", ""
        else:
            raise _manual_error(f"операция {op.position} «{op.label}»: непонятный шаг «{item}»")
        if text:
            control = "контрол" in kind.casefold()
            steps.append({
                "number": str(len(steps) + 1), "kind": "Контроль" if control else "Операция",
                "text": text, "tolerance": "" if tolerance in {"-", "—"} else tolerance,
            })
    return steps


def _manual_tooling(op: _ManualOp) -> list[dict[str, str]]:
    """Tooling of an own operation by section (Инструмент · Оборудование · Расходники), numbered within a section."""
    tooling: list[dict[str, str]] = []
    counts: dict[str, int] = {}
    for item in _manual_list(op, "tooling", "строки оснастки"):
        if isinstance(item, Mapping):
            section, name = _manual_text(item.get("section")), _manual_text(item.get("name"))
        elif isinstance(item, str):
            section, name = "", item.strip()
        else:
            raise _manual_error(f"операция {op.position} «{op.label}»: непонятная строка оснастки «{item}»")
        if not name:
            continue
        section = next((known for known in TOOL_SECTIONS if known.casefold() == section.casefold()), TOOL_SECTIONS[0])
        counts[section] = counts.get(section, 0) + 1
        tooling.append({
            "section": section, "number": str(counts[section]), "name": name, "inventory_number": "",
            "program": "", "parameters": "", "norm": "", "unit": "",
        })
    return tooling


def _manual_components(op: _ManualOp, quantity: Decimal) -> list[dict[str, str]]:
    """Kit lines the technologist put on the operation, per item → per batch (ETK «Вход»)."""
    rows: list[dict[str, str]] = []
    for item in _manual_list(op, "components", "комплектующие"):
        if not isinstance(item, Mapping):
            raise _manual_error(f"операция {op.position} «{op.label}»: комплектующие — строки состава КБ")
        art, name = _manual_text(item.get("art")), _manual_text(item.get("name"))
        if not art and not name:
            continue
        per_item = _manual_amount(item.get("qty"), Decimal(1))
        if per_item is None or per_item <= 0:
            raise _manual_error(
                f"операция {op.position} «{op.label}»: количество «{art or name}» должно быть числом больше нуля"
            )
        rows.append({"art": art or name, "name": name, "norm": _format(per_item * quantity),
                     "unit": _manual_text(item.get("unit")) or "Шт."})
    return rows


def _manual_generator_operation(
    item: _ManualOp, config: Mapping[str, Any], cards_by_code: Mapping[str, OperationCardTemplate], *,
    semis: list[dict[str, str]], single: str, is_last: bool, seq: str, warnings: list[str],
) -> dict[str, Any]:
    """A generator operation inside «Ручная сборка»: the typed build of the generator (card, kit lines, result rows,
    time, fields) with the input from the scheme and the product named by its block. Its own name, kit lines,
    parameters and note — if the technologist added them — go on top, as for a library operation."""
    operation = _typed_operation(
        item.source, config, position=item.position, code=item.code, card=item.card, cards_by_code=cards_by_code,
        previous=item.previous, result=item.product, single=single, is_last=is_last, semis=semis,
        connector=_typed_connector(item.source, seq), warnings=warnings, manual=True,
    )
    if operation["card"] is not None and _manual_text(item.source.get("label")):
        operation["card"]["name"] = item.label
    operation["components"].extend(_manual_components(item, _part_quantity(config)))
    for key in ("params", "note"):
        if _manual_text(item.source.get(key)):
            operation["fields"][key] = _manual_text(item.source.get(key))
    return operation


def _etk_key(operation: Mapping[str, Any]) -> tuple[str, str, str]:
    """The ETK operation key (project_cards.operation_key): code, connector, side."""
    code, connector, side = (str(operation.get(field) or "").strip() for field in ("code", "connector", "side"))
    return code, connector, side


def _distinct_typed_keys(built: list[dict[str, Any]]) -> None:
    """Generator operations of one card, connector words and side (two cuts of one tube at different lengths, the same
    shrink on two connectors of a side) would share the ETK key and the build would be refused: the second and later
    ones get their ETK number on the connector. The first keeps its key, so a unique operation never changes."""
    taken: set[tuple[str, str, str]] = set()
    stable: set[str] = set()
    for operation in built:
        if operation.get("operation_key"):
            if operation["operation_key"] in stable:
                raise ValueError("Операции должны иметь уникальные смысловые ключи и сторону")
            stable.add(operation["operation_key"])
            continue
        key = _etk_key(operation)
        if key in taken:
            code, connector, side = key
            connector = f"{connector} · {operation['position']}" if connector else str(operation["position"])
            while (code, connector, side) in taken:
                connector = f"{connector} · {operation['position']}"
            operation["connector"] = connector
            key = (code, connector, side)
        taken.add(key)


def _distinct_generator_keys(items: Sequence[_ManualOp], built: list[dict[str, Any]], seqs: Sequence[str]) -> None:
    """Generator operations of one card, connector and side in a manual scheme — a scheme from the harness drawing has
    them per route block (X1 crimped in two blocks, a strip cut per block) — would share the ETK key. Only those get a
    tail on the connector: the operation's own connector when that tells them apart, else its `seq`. An operation whose
    key is unique keeps it as it was, so saved techcards and issued ETKs keep their keys."""
    counts = Counter(_etk_key(operation) for operation in built)
    groups: dict[tuple[str, str, str], list[tuple[_ManualOp, dict[str, Any]]]] = defaultdict(list)
    for item, operation in zip(items, built):
        if item.generator and counts[_etk_key(operation)] > 1:
            groups[_etk_key(operation)].append((item, operation))
    taken = set(counts)
    for (code, base, side), members in groups.items():
        own = [str(_endpoint(item.source).get("connName") or _endpoint(item.source).get("connArt") or "").strip()
               for item, _operation in members]
        by_connector = all(name and name != base for name in own) and len(set(own)) == len(own)
        for (item, operation), name in zip(members, own):
            tail = name if by_connector else seqs[item.position - 1]
            connector = f"{base} · {tail}" if base else tail
            while (code, connector, side) in taken:
                connector = f"{connector} · {item.position}"
            taken.add((code, connector, side))
            operation["connector"] = connector


def _block_products(
    items: Sequence[_ManualOp], route: Route, raw_route: Mapping[str, Any], config: Mapping[str, Any], final_name: str,
) -> list[_ManualOp]:
    """The generator operations' product names (and the product they take) along the block scheme: a block starts from
    the name of the block feeding it — the one that moved a product on, a tube cut only feeds its tubes — and folds its
    own operations onto it. An explicit `result` still wins; the other operations name as in `_manual_ops`."""
    by_position = {item.position: item for item in items}
    by_key = {block.key: block for block in route.blocks}
    named = {str(block.get("key") or "").strip() for block in raw_route.get("blocks") or []
             if isinstance(block, Mapping) and str(block.get("name") or "").strip()}
    feeders: dict[str, list[str]] = defaultdict(list)
    for edge in route.edges:
        feeders[edge.target].append(edge.source)
    done: dict[int, _ManualOp] = {}
    ends: dict[str, tuple[str, bool]] = {}  # block key → (what it hands on: its name, did it move a product on)

    def end_of(key: str) -> tuple[str, bool]:
        if key not in ends:
            ends[key] = walk(by_key[key])
        return ends[key]

    def walk(block: Block) -> tuple[str, bool]:
        fed = [end_of(source) for source in feeders[block.key]]
        previous = next((name for name, moved in fed if moved), fed[0][0] if fed else "")
        chain: list[Mapping[str, Any]] = []
        seed, moved = previous, False
        for position in sorted(block.ops):
            item = by_position[position]
            op = item.source
            written = _manual_text(op.get("result"))
            if item.generator:
                before = previous
                product = written or _result_name(op, config, previous, [*chain, op], seed)
                if _advances_chain(op):
                    previous, moved = product, True
                    chain, seed = ([], written) if written else ([*chain, op], seed)
                done[position] = _replace(item, product=product, previous=before)
            else:
                product = previous = written or f"Полуфабрикат после «{item.label}»"
                chain, seed, moved = [], product, True
                done[position] = _replace(item, product=product, previous="")
        if block.key in named:
            return block.name, moved
        return (final_name if block.final else done[sorted(block.ops)[-1]].product), moved

    for block in route.blocks:
        end_of(block.key)
    return [done[item.position] for item in items]


def _build_manual(
    config: Mapping[str, Any], cards: Sequence[OperationCardTemplate], *,
    operation_library_commit: str = "", technology_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cards_by_code: dict[str, OperationCardTemplate] = {}
    for item in cards:
        cards_by_code.setdefault(item.code, item)
    warnings: list[str] = []
    items = _manual_ops(config, CardFinder(cards), warnings)
    quantity = _part_quantity(config)
    final_name = str(config.get("assemblyName") or "")
    route_ops = [RouteOp(position=item.position, type=item.kind, code=item.code, name=item.product) for item in items]
    raw_route = config.get("route")
    route = parse_route(raw_route, route_ops, final_name, manual=True) if raw_route else chain_route(route_ops, final_name)
    if raw_route:
        # A scheme of blocks: the default product name of an operation comes from its own block and the block that
        # feeds it, not from the operation before it in the list (that one can sit in another branch).
        items = _block_products(items, route, raw_route, config, final_name)
        route_ops = [RouteOp(position=item.position, type=item.kind, code=item.code, name=item.product) for item in items]
        route = parse_route(raw_route, route_ops, final_name, manual=True)

    # The ETK key of an operation (code::connector::side) carries its `seq` — the number the generator gave it when it
    # was added and keeps through reorders — so a hand-edited ETK operation stays with its own operation on rebuild.
    # A numeric connector is not shown in the ETK title. No usable seq — the position.
    seqs = [str(item.source.get("seq") or "").strip() for item in items]
    if not all(re.fullmatch(r"[1-9]\d{0,5}", seq) for seq in seqs) or len(set(seqs)) != len(seqs):
        seqs = [str(item.position) for item in items]
    owner: dict[int, Block] = {position: block for block in route.blocks for position in block.ops}
    by_key = {block.key: block for block in route.blocks}
    product = {item.position: owner[item.position].name if item.position == max(owner[item.position].ops) else item.product
               for item in items}
    built: list[dict[str, Any]] = []
    for item in items:
        block = owner[item.position]
        order = sorted(block.ops)
        place = order.index(item.position)
        if place:
            semis = [_row(product[order[place - 1]], _format(quantity))]
        else:
            semis = [_row(by_key[edge.source].name, _format(edge.per_unit * quantity))
                     for edge in route.edges if edge.target == block.key]
        result = product[item.position]
        if item.generator:
            built.append(_manual_generator_operation(
                item, config, cards_by_code, semis=semis, single=result,
                is_last=block.final and item.position == order[-1], seq=seqs[item.position - 1], warnings=warnings,
            ))
            continue
        norm = item.operation_seconds * item.quantity * quantity / 60
        missing_norm = item.source.get("tOp") is None or not str(item.source["tOp"]).strip()
        if missing_norm:
            warnings.append(f"Операция {item.position} ({item.label}): не задана норма времени")
        if item.card is not None:
            replacements = _placeholder_map(item.source, config, "; ".join(row["name"] for row in semis), result, {}, {})
            card = _resolve_card(item.card, replacements, {}, cards_by_code, _equipment_links(item.source))
            card["name"] = item.label
            apply_wording(card, item.source)
        elif item.kind == CUSTOM_OP:
            card = {"name": item.label, "safety": "", "defects": "",
                    "steps": _manual_steps(item), "tooling": _manual_tooling(item)}
            if not card["steps"]:
                warnings.append(f"Операция {item.position} ({item.label}): не заполнен ход операции")
        else:
            card = None
        fields: dict[str, Any] = {}
        if item.quantity != 1:
            fields["perItem"] = _format(item.quantity)
        for key in ("params", "note"):
            if _manual_text(item.source.get(key)):
                fields[key] = _manual_text(item.source.get(key))
        built.append({
            "position": item.position, "code": item.code, "type": item.kind,
            "side": _manual_text(item.source.get("side")), "connector": seqs[item.position - 1], "connector_article": "",
            "template_id": item.card.source_id if item.card else _manual_text(item.source.get("templateId")),
            "title": _card_title(item.card, item.source) if item.card else item.label, "card": card,
            "components": _manual_components(item, quantity), "semis": semis, "result": [_row(result, _format(quantity))],
            "result_label": "Изделие" if block.final and item.position == order[-1] else "Полуфабрикат",
            "time": [{"name": result, "norm": "" if missing_norm else _format(norm, 2)}],
            "times": _times(item.source),
            "fields": fields,
        })

    _distinct_generator_keys(items, built, seqs)
    _tubes_on_numbers(built)
    connections = _connections(config) + _case_rows(config)
    document = {
        "schema_version": ETK_VERSION,
        "kit": {
            "project": str(config.get("projectNo") or ""), "item": str(config.get("itemId") or ""),
            "index": str(config.get("assemblyIndex") or ""), "name": final_name,
            "part_quantity": _format(quantity), "mode": MANUAL_MODE,
        },
        "operations": built,
        "topology": _topology(config),
        **({"connections": connections} if connections else {}),
        "warnings": warnings,
        "build_config": deepcopy(dict(config)),
        "source": {
            **({"operation_library_commit": operation_library_commit} if operation_library_commit else {}),
            **({"technology_snapshot": deepcopy(dict(technology_source))} if technology_source else {}),
        },
    }
    _with_otk_control(document)
    # Totals from the ETK time rows, as the read path (`document_route`) counts them.
    minutes = {operation["position"]: _operation_minutes(operation, quantity) for operation in built}
    document["route"] = route_json(route, route_totals(route, minutes, quantity,
        unknown_positions={op["position"] for op in built if operation_time_summary(op, quantity)[1]}))
    return document


@dataclass(frozen=True)
class _ChainLink:
    """One generator operation's place in the semi-finished chain: the product it takes (`previous`), the one it
    hands on (`result`, `single` — the one-piece row name, the product itself after the last operation) and its input
    rows (`semis`)."""

    previous: str
    result: str
    single: str
    is_last: bool
    semis: list[dict[str, str]]
    rows: list[dict[str, str]] | None = None  # the result rows, when the chain sets them itself (a ПФ of the scheme)
    output: dict[str, Any] | None = None  # the structured output (title, attrs) of `result`, see OUTPUT_TITLE


TUT_CUT_TYPES = frozenset({"cutTut", "coaxCutTut"})
# Which cut tubes an operation that puts tubes on takes as its second input, by opKey: the splice tube, the sleeves over
# connectors / on the jacket cut / on the harness, the marking, the end caps, the solder TUT. «Сложная сборка» cuts all
# tubes first (owner 16.10) — without this the splice would take the connector sleeves and the marking too. An
# operation not listed (older configs, coax) takes every tube cut so far, as before.
TUT_TAKES: dict[str, tuple[str, ...]] = {
    "insSpl": ("cutSpl",), "insSleeves": ("cutShr", "cutJs", "cutHs"), "onMark": ("cutMark", KD_PRINT_KEY), "endCap": ("cutCap",),
    "insTut": ("cutTut",), "coaxProtectIns": ("coaxProtectCut",), "coaxInsLabel": ("coaxPrintLabel",),
}


def _takes_tut(consumer: str, cut: str) -> bool:
    family = TUT_TAKES.get(consumer)
    if family is None:
        return True
    return any(cut == prefix if prefix in {"cutTut", "cutSpl", "cutMark", "cutCap", KD_PRINT_KEY} else cut.startswith(prefix) for prefix in family)


def _tut_pieces(op: Mapping[str, Any], config: Mapping[str, Any]) -> Decimal:
    """TUT pieces a TUT cut makes for the batch: «Резка ТУТ» — its `tutSegs` (the same source as its result rows),
    else `tutCount` per item; coax — `units` per item."""
    if segments := _tube_segments(op):
        return sum((count for _, count in segments), Decimal(0)) * _part_quantity(config)
    per_item = _coax_units(op) if op.get("type") == "coaxCutTut" else _decimal(op.get("tutCount"))
    return per_item * _part_quantity(config)


# «Сложная сборка» (owner 16.10, final): when the generator drew the ПФ scheme itself (`build_config.route`, source
# «generated»), the semi-finished chain follows the scheme, not the list. The first operation of a ПФ takes one row per
# incoming arrow — a kit's arrow by what it carries («НВ4 0,12 белый, синий — 2 шт», «ТТК 8/2 — 1 шт»), any other ПФ by
# its name — × the batch, with the ПФ it comes from («ПФ 1.2»); an inner operation takes what the previous operation of
# its ПФ handed on. Inside a ПФ the results are short («Оплётка надета», «ТТК усажена»); the last operation hands on
# the ПФ itself («Ветвь X2 «I3», сторона А»). Kits (cut batches, tubes, braid, marking) keep their own results, one row
# per piece. Any other config — the linear chain, as before.
SCHEME_SOURCE = "generated"
_EDGE_PIECES = re.compile(r"\s+—\s+(\d+(?:[.,]\d+)?)\s*шт\.?$")
_EDGE_TIMES = re.compile(r"^(.*?)\s*×\s*(\d+(?:[.,]\d+)?)$")
SCHEME_DONE = {
    "tin": "Концы облужены", "insMark": "Маркировка нанесена", "seal": "Место загерметизировано",
    "stripCable": "Концы разделаны", "endCap": "Концы изолированы", "foldCore": "Жила сложена",
    "insHousing": "Корпус собран", "lace": "Бандаж наложен", "pot": "Место залито компаундом",
}


def _edge_pieces(item: str) -> tuple[str, Decimal]:
    """What one item of an arrow says and how many pieces per product: «НВ4 0,12 белый, синий — 2 шт» → 2; a scheme
    drawn before («ТТК 8/2 ×1») reads as «ТТК 8/2 — 1 шт»; nothing said — one piece."""
    text = item.strip()
    match = _EDGE_PIECES.search(text)
    if match:
        return text, _decimal(match.group(1))
    match = _EDGE_TIMES.match(text)
    if match:
        count = _decimal(match.group(2))
        return f"{match.group(1)} — {_format(count)} шт", count
    return text, Decimal(1)


def _tube_word(op: Mapping[str, Any]) -> str:
    art = str(op.get("tutArt") or "").upper()
    return "ТТК" if "ТТК" in art else "ТУТ" if "ТУТ" in art else ""


def _scheme_step(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    """What an inner operation of a ПФ hands on, short: «Контакты установлены в разъём (сторона А)», «Оплётка надета»."""
    return _with_side(op, config, _scheme_step_name(op, config))


def _scheme_step_name(op: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    operation_type = str(op.get("type") or "")
    if operation_type.startswith("coax"):
        return _coax_result_name(op, config, [op])
    if _mark_print(op):
        return _printed_marks_noun(op)
    if operation_type == "insHousing" and str(op.get("opNum") or "").strip().upper() == "INS_SEAL_TUBE":
        # Уплотнение входа скрученной трубкой (389К.3, G2) — generator `insHousing` for the kit tube; not a housing.
        return "Вход уплотнён"
    kind = _kind(op)
    if kind == "ins":
        return "Контакты установлены в разъём"
    if kind == "sdr":
        return "Провода припаяны к разъёму"
    if kind == "prs":
        return "Терминалы обжаты"
    if _mark_cover(op) and operation_type in {"insTut", "heatTut"}:
        return "Прозрачная трубка надета поверх маркировки" if operation_type == "insTut" else "Прозрачная трубка поверх маркировки усажена"
    if _mark_tube(op):
        if operation_type == "insTut" and _is_tape_mark(op):
            return "Маркировка наклеена"
        return "Маркировка надета" if operation_type == "insTut" else "Маркировка усажена"
    if operation_type == "insWrap":
        return f"{SLEEVE_WORDS[_sleeve_kind(op)][0]} надета" if _sleeve_kind(op) else "Лента намотана"
    if operation_type in {"insTut", "heatTut"}:
        on = operation_type == "insTut"
        tube = _tube_word(op)
        if str(op.get("opKey") or "").startswith(("insSpl", "heatSpl")):
            return "Трубка надета на сростки" if on else "Трубка на сростках усажена"
        if tube:
            return f"{tube} надета" if on else f"{tube} усажена"
        if op.get("harness"):
            return "Трубки надеты" if on else "Термоусадка усажена"
        return "Трубка надета на провода" if on else "Трубка усажена"
    if operation_type == "twist":
        return "Пара свита" if _decimal(op.get("units")) == 1 else "Пары свиты"
    method = _splice_method(op) or ("solder" if operation_type == "splice" else "")
    if method:
        done = SPLICE_DONE[method]
        return done[:1].upper() + done[1:]
    return SCHEME_DONE.get(operation_type) or str(op.get("label") or "").strip() or "Операция выполнена"


def _kit_rows(op: Mapping[str, Any], config: Mapping[str, Any], result: str) -> list[dict[str, str]]:
    """A kit's result, one row per piece: wires of a cut batch as before, tube / braid / marking pieces by article and
    length («ТТК 8/2мм, черная — 15 мм», 3 × batch) instead of one long sentence."""
    quantity = _part_quantity(config)
    if _kd_print(op) and (marks := _mark_items(op)):
        # Метки по КД на трубке TP80E: строка на метку — надпись, трубка своего Ø и длина, на партию.
        return [_row(_kd_print_text(item), _format(_number(item.get("qty"), Decimal(1)) * quantity)) for item in marks]
    parts = _tut_parts(op)
    texts = [str(text).strip() for text in _list(op.get("markTexts")) if str(text).strip()] if _wire_marks(op) else []
    if texts and parts:
        # Маркировка проводов: каждая напечатанная метка — своя строка комплекта («XS1.1 to X2.2 — 15 мм»): оператор печатает по списку.
        length = f" — {parts[0]['len']} мм" if parts[0]["len"] else ""
        return [_row(f"{text}{length}", _format(quantity)) for text in texts]
    if parts:
        return [_row(f"{part['art']} — {part['len']} мм" if part["len"] else part["art"], _format(part["count"] * quantity))
                for part in parts]
    return _result_rows(op, config, result, False, result)


def _scheme_chain(
    operations: Sequence[Mapping[str, Any]], config: Mapping[str, Any], codes: Sequence[str] | None = None,
) -> list[_ChainLink] | None:
    """The chain along the ПФ scheme the generator drew (see SCHEME_SOURCE); None — no such scheme, or it does not fit
    the operations (the linear chain then, and the build falls back with its warning)."""
    # A saved FAKRA stage split groups independent blanks in one kit. Its cards still follow
    # the recipe's individual cable / label / tube outputs, not the kit's positional list.
    if _coax(config).get("fakraCutStrip") or _coax_cables(config) > 1:
        return None
    raw = config.get("route")
    if not isinstance(raw, Mapping) or raw.get("source") != SCHEME_SOURCE or not operations:
        return None
    final_name = str(config.get("assemblyName") or "").strip()
    try:
        route = parse_route(raw, [RouteOp(position=index) for index in range(1, len(operations) + 1)], final_name)
    except RouteError:
        return None
    labels = route_levels(route)
    quantity = _part_quantity(config)
    count = _format(quantity)
    names: dict[str, str] = {}
    for block in route.blocks:
        last = operations[block.ops[-1] - 1]
        names[block.key] = block.name or (final_name if block.final else "") or (
            _result_name(last, config, "") if block.kit else _scheme_step(last, config))
    by_key = {block.key: block for block in route.blocks}

    def number(key: str) -> tuple[int, ...]:
        return tuple(int(part) for part in labels[key].split("."))

    def sleeve_edge(edge: Any) -> bool:
        """An edge that brings the cut pieces of a braid / PVC tube / corrugated tube (its source is that cut)."""
        source = by_key[edge.source]
        return source.kit and _braid_cut(operations[source.ops[-1] - 1])

    def edge_rows(edge: Any, cover: Callable[[str], bool] | None = None, want: bool = False,
                  cover_pieces: int = 0) -> list[dict[str, str]]:
        """`cover` (the bandage's tube over it, G1): of an arrow from a kit ПФ keep only the bandage's pieces of that tube
        (`want`, `cover_pieces` of them) or all but them — the same tube on the harness stays where it is used. Arrows
        from other ПФ (branches, splice groups) are not the bandage's: they stay with the first op, none to the bandage."""
        source = by_key[edge.source]
        where = f"ПФ {labels[source.key]}"
        items = [item for item in edge.item.split("; ") if item.strip()] if source.kit else []
        if cover is not None:
            if not source.kit:
                if want:
                    return []
            else:
                kept: list[str] = []
                for item in items:
                    if not cover(item):
                        if not want:
                            kept.append(item)
                        continue
                    _, pieces = _edge_pieces(item)
                    take = min(pieces, Decimal(cover_pieces)) if cover_pieces > 0 else pieces
                    share = take if want else pieces - take
                    if share > 0:
                        kept.append(_with_pieces(item, share))
                items = kept
                if not items:
                    return []
        if config.get("topologyVersion") == 1 and source.kit and not items:
            cut = operations[source.ops[-1] - 1]
            # Printed marks are already the batch per inscription; × per_unit would count every row again.
            factor = Decimal(1) if _mark_print(cut) else edge.per_unit
            return [{**_plain_row(row), "norm": _format(_decimal(row["norm"]) * factor), "source": where}
                    for row in _kit_rows(cut, config, names[source.key])]
        found = [] if items else [{**_row(names[source.key], _format(edge.per_unit * quantity)), "source": where}]
        for item in items:
            text, pieces = _edge_pieces(item)
            found.append({**_row(text, _format(pieces * edge.per_unit * quantity)), "source": where})
        return found

    links: dict[int, _ChainLink] = {}
    for block in route.blocks:
        incoming = sorted((edge for edge in route.edges if edge.target == block.key), key=lambda edge: number(edge.source))
        previous = ""
        # The op that puts the branch's cut sleeve piece on (the first one with its own cut): where that piece is an input.
        put_on = next((item for item in block.ops if operations[item - 1].get("type") == "insWrap"
                       and _sleeve_kind(operations[item - 1]) and operations[item - 1].get("wrapCut")), None)
        # The bandage with a cover tube (G1): the cut pieces of that tube are an input of the bandage sheet, whose step
        # puts them on — not of the first op of the block (the trunk tube).
        lace_at = next((item for item in block.ops if _lace_cover(operations[item - 1]) is not None), None)
        cover_of = _cover_match(operations[lace_at - 1]) if lace_at is not None and lace_at != block.ops[0] else None
        cover_pieces = int(_places(operations[lace_at - 1])) if cover_of is not None else 0
        for index, position in enumerate(block.ops):
            op = operations[position - 1]
            last = index == len(block.ops) - 1
            is_last = block.final and last
            if block.kit:
                result = _result_name(op, config, previous, [operations[item - 1] for item in block.ops[:index + 1]])
            else:
                result = names[block.key] if last else _scheme_step(op, config)
            if index:
                semis = [{**_row(previous, count), "source": f"операция {_op_number(block.ops[index - 1])}"}]
            elif codes is not None and codes[position - 1].startswith("CUT_"):
                semis = []
            else:
                semis = [row for edge in incoming for row in edge_rows(edge, cover_of, False, cover_pieces) if not sleeve_edge(edge) or put_on in {None, position}]
            if index and position == put_on:
                # The cut sleeve piece is an input of the op that puts it on, not of the first op of the branch.
                semis = [*semis, *(row for edge in incoming if sleeve_edge(edge) for row in edge_rows(edge))]
            if index and cover_of is not None and position == lace_at:
                semis = [*semis, *(row for edge in incoming if not sleeve_edge(edge) for row in edge_rows(edge, cover_of, True, cover_pieces))]
            single = _single_name(config, result, is_last)
            rows =_kit_rows(op, config, result) if block.kit else [_row(single, count)]
            taken = previous if index and position not in {put_on, lace_at if cover_of is not None else None} else "; ".join(row["name"] for row in semis)
            output = _chain_output(op, config, [operations[item - 1] for item in block.ops[:index + 1]]) if block.kit else None
            links[position] = _ChainLink(taken, result, single, is_last, semis, rows, output)
            previous = result
    return [links[position] for position in range(1, len(operations) + 1)]


def _op_number(position: int) -> str:
    """«09»: an ETK operation number as the card shows it."""
    return str(position).zfill(2)


def _generator_chain(
    operations: Sequence[Mapping[str, Any]], config: Mapping[str, Any], codes: Sequence[str],
) -> list[_ChainLink]:
    """SUPPLYMAP etkSemis_/etkResult_ chain over the generator operations in order: every operation takes what the
    last chain-advancing one handed on; TUT pieces cut aside come in as a second input of the operation that puts them
    on. `codes` — the operation cards' codes (a cut — `CUT_…` — takes no semi-finished product). A config whose ПФ
    scheme the generator drew itself goes along the scheme (`_scheme_chain`)."""
    if config.get("mode") == "rework":
        links = []
        previous = ""
        count = _format(_part_quantity(config))
        for index, op in enumerate(operations):
            last = index == len(operations) - 1
            result = str(config.get("assemblyName") or "Доработанное изделие") if last else f"Изделие после «{op['label']}»"
            links.append(_ChainLink(previous, result, result, last,
                                    [_row(previous, count)] if previous else [], [_row(result, count)]))
            previous = result
        return links
    scheme = _scheme_chain(operations, config, codes)
    if scheme is not None:
        return scheme
    links: list[_ChainLink] = []
    previous_result = ""
    previous_norm = ""
    chain: list[Mapping[str, Any]] = []
    tut_cuts: list[dict[str, Any]] = []
    printed: list[dict[str, Any]] = []  # напечатанные метки (печать отдельно от монтажа), ждут своей операции монтажа
    tut_on_wires = False
    coax_grouped = False
    for index, (op, code) in enumerate(zip(operations, codes), start=1):
        result = _result_name(op, config, previous_result, [*chain, op])
        output = _chain_output(op, config, [*chain, op])
        if op.get("type") in TUT_CUT_TYPES:
            # A cut split into rows per length (A2) hands the same rows on to the operation that puts them on.
            split = [_plain_row(row) for row in _result_rows(op, config, result, False, result) if OUTPUT_TITLE in row]
            tut_cuts.append({"name": result, "norm": _tut_pieces(op, config), "key": str(op.get("opKey") or ""), "rows": split})
        if _mark_print(op):
            printed.extend(_plain_row(row) | {"text": str(mark.get("text") or "").strip()}
                           for row, mark in zip(_printed_mark_rows(op, config), _mark_items(op)))
        auxiliary = None
        taken = []
        if op.get("type") in {"insTut", "endCap", "coaxInsTut"}:
            consumer = str(op.get("opKey") or "")
            taken = [item for item in tut_cuts if _takes_tut(consumer, item["key"])]
            tut_cuts = [item for item in tut_cuts if item not in taken]
            auxiliary = {"name": "; ".join(item["name"] for item in taken), "norm": _format(sum((item["norm"] for item in taken), Decimal(0))),
                         "rows": [row for item in taken for row in (item["rows"] or [_row(item["name"], _format(item["norm"]))])]
                         if any(item["rows"] for item in taken) else []}
        tut_on = False
        if op.get("type") == "insTut" and not op.get("harness") and not _mark_tube(op):
            tut_on_wires = True
        elif tut_on_wires and _kind(op):
            tut_on, tut_on_wires = True, False
        # Печать меток не берёт провода: её вход — материал меток (комплектующие), выход — напечатанные метки (C2).
        semis = [] if code.startswith("CUT_") or _mark_print(op) else _semis_rows(op, config, previous_result, previous_norm, auxiliary, tut_on)
        if op.get("opKey") in {"coaxProtectIns", "coaxInsLabel"}:
            semis = ([_row(previous_result, previous_norm)] if previous_result else []) + [
                row for item in taken for row in (item["rows"] or [_row(item["name"], _format(item["norm"]))])]
        if op.get("type") == "insMark" and op.get("markPhase") == "install" and printed:
            # Монтаж меток берёт напечатанные метки своих надписей — те же строки и количества, что выдала печать (C2).
            own = {str(mark.get("text") or "").strip() for mark in _mark_items(op)}
            taken_marks = [row for row in printed if row["text"] in own]
            printed = [row for row in printed if row not in taken_marks]
            semis = [*semis, *({key: row[key] for key in ("name", "norm", "unit")} for row in taken_marks)]
        is_last = index == len(operations)
        rows = None
        if str(op.get("type") or "").startswith("coax") and _coax_cables(config) > 1:
            # INS_HFM_CONTACT builds each metallic contact; only the common plastic housing groups cables.
            coax_grouped = coax_grouped or code == "INS_HFM_HOUSING" or (
                op.get("type") == "coaxHousing" and (not _coax_end(op, config).get("kind") or (
                    _coax_end(op, config).get("kind") == "hfm" and str(op.get("opKey") or "").startswith("coaxBody"))))
            if op.get("type") != "coaxCutTut":
                assembly = coax_grouped and op.get("type") != "coaxCut"
                count = _part_quantity(config) * (1 if assembly else _coax_cables(config))
                rows = [_row(_single_name(config, result, is_last), _format(count))]
        if (rows is None and op.get("type") == "insTut" and not op.get("harness") and not _mark_tube(op)
                and config.get("mode") != MANUAL_MODE and semis and str(semis[0].get("norm") or "").strip()):
            # Трубки надеты на провода: дальше идут те же провода, сколько пришло (обход 08.12, techcards1:TC-05 —
            # 621К.2: две ТУТ на кабель давали «50 шт» при 25 кабелях на входе, а пайка брала 25).
            rows = [_row(_single_name(config, result, is_last), str(semis[0]["norm"]))]
        links.append(_ChainLink(previous_result, result, _single_name(config, result, is_last), is_last, semis, rows, output))
        if _advances_chain(op):
            previous_result = result
            previous_norm = rows[0]["norm"] if rows else _output_norm(op, config)
            chain.append(op)
        elif _mark_print(op):
            # Печать меток стоит в стороне от цепочки, но набор проводов дальше идёт по штуке на изделие, как раньше шёл
            # через неё (insMark — штучная, _output_norm): без этого резка (без количества) давала пусто / провода × партию.
            previous_norm = _output_norm(op, config)
    return links


def fill_generator_chain(document: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """`_filled_chain` with the end letters of the card's `build_config` (it runs on read, outside a build)."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    with end_letters(end_letters_of(config if isinstance(config, Mapping) else None)):
        return _filled_chain(document)


def _filled_chain(document: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """A stored generator ETK whose operations lack the semi-finished chain — coax ETKs built before 15.10 had no
    «Результат», no input from the previous operation and no sketch data (владелец: «нет результата в ТК КБ1») — gets
    them replayed from its own `build_config` on read, so the issued card needs no new revision. Only what is missing
    is filled: an operation with its result, input or sketch data (hand-edited or newer) keeps them; times stay as
    issued (they are what production planned by — «Пересобрать» recounts them). A config that no longer lines up with
    the operations (count or types differ) or cannot be replayed leaves the document as it is."""
    if not isinstance(document, Mapping):
        return document
    config = document.get("build_config")
    operations = _list(document.get("operations"))
    if not isinstance(config, Mapping) or config.get("mode") == MANUAL_MODE:
        return document
    raw = [item for item in _list(config.get("ops")) if isinstance(item, Mapping)]
    if not raw or len(raw) != len(operations) or any(
        not isinstance(stored, Mapping) or str(stored.get("type") or "") != str(op.get("type") or "")
        for stored, op in zip(operations, raw)
    ):
        return document
    coax = [str(op.get("type") or "").startswith("coax") for op in raw]
    if not any(coax):
        return document
    try:
        chain = _generator_chain(raw, config, [str(item.get("code") or "") for item in operations])
        filled: list[Any] = []
        changed = False
        for stored, op, link, is_coax in zip(operations, raw, chain, coax):
            item = dict(stored)
            if is_coax and not _list(item.get("result")):
                item["result"] = _result_rows(op, config, link.result, link.is_last, link.single)
                item["time"] = [{**row, "name": row.get("name") or link.single} if isinstance(row, Mapping) else row
                                for row in _list(item.get("time"))]
            if is_coax and not _list(item.get("semis")) and link.semis:
                item["semis"] = link.semis
            fields = item.get("fields") if isinstance(item.get("fields"), Mapping) else {}
            extra = {key: value for key, value in coax_sketch_fields(op, config).items() if key not in fields} if is_coax else {}
            if extra:
                item["fields"] = {**fields, **extra}
            changed = changed or item != stored
            filled.append(item)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, InvalidOperation):
        return document
    return {**document, "operations": filled} if changed else document


def _rework_config(config: Mapping[str, Any], cards: Sequence[OperationCardTemplate]) -> dict[str, Any]:
    """Validate the explicit rework contract and derive its physical quantities from the incoming product."""
    def fail(message: str) -> None:
        raise ValueError(f"Доработка давальческого изделия: {message}")

    def positive(value: object, label: str) -> Decimal:
        text = str(value).strip().replace(",", ".")
        if not isinstance(value, (int, float, Decimal)) and not re.fullmatch(r"\d+(?:\.\d+)?", text):
            fail(f"{label} — требуется положительное число")
        amount = _decimal(text)
        if not amount.is_finite() or amount <= 0:
            fail(f"{label} — требуется положительное число")
        return amount

    rework = config.get("rework")
    if not isinstance(rework, Mapping):
        fail("не заданы параметры")
    incoming = rework.get("input")
    if not isinstance(incoming, Mapping) or not incoming.get("id") or not (incoming.get("art") or incoming.get("name")) or incoming.get("unit") != "М.":
        fail("выберите входное изделие в метрах")
    incoming = {"id": str(incoming["id"]), "art": str(incoming.get("art") or ""),
                "name": str(incoming.get("name") or incoming.get("art") or ""), "unit": "М."}
    if config.get("route"):
        fail("операции доработки должны передавать одно изделие последовательно")
    length = positive(rework.get("cutLength"), "длина реза")
    quantity = positive(config.get("partQty"), "количество изделий")
    if quantity != quantity.to_integral_value() or quantity > 9007199254740991:
        fail("количество изделий должно быть целым")
    ends, treatment = rework.get("ends"), rework.get("treatment")
    if not isinstance(ends, str) or not isinstance(treatment, str) or ends not in {"A", "B", "AB"} or treatment not in {"none", "strip", "tin"}:
        fail("неверная обработка концов")
    sides = ["A", "B"] if ends == "AB" else [ends]
    if treatment != "none":
        strip = positive(rework.get("stripLength"), "длина зачистки")
        if strip * len(sides) > length:
            fail("зачистка выходит за длину реза")
    if not isinstance(rework.get("mark"), bool):
        fail("не задан выбор маркировки")
    expected = [("cutWire", "reworkCut", "", "Резка давальческого изделия")]
    if treatment != "none":
        for side in sides:
            letter = "А" if side == "A" else _end_b()
            expected.append(("stripCable", f"reworkStrip{side}", side, f"Зачистка конца {letter}"))
            if treatment == "tin":
                expected.append(("tin", f"reworkTin{side}", side, f"Лужение конца {letter}"))
    if rework["mark"]:
        expected.append(("insMark", "reworkMark", "", "Маркировка изделия"))
    ops = config.get("ops")
    if not isinstance(ops, list) or len(ops) != len(expected):
        fail("операции не соответствуют выбранной обработке")
    find_card = CardFinder(cards)
    allowed_codes = {"cutWire": {"CUT_WIRE_hand", "CUT_WIRE_auto"}, "stripCable": {"STRIP_WIRE", "STRIP_CABLE", "STRIP_CABLE_sheld"},
                     "tin": {"SDR_tin"}, "insMark": {"INS_MARK"}}
    enriched = next((wire for wire in _wires({}, config) if (wire.get("art") or wire.get("name")) == (incoming["art"] or incoming["name"])), {})
    wires = [{**{key: enriched[key] for key in ("outerDiameter", "conductorDiameter") if key in enriched},
              "art": incoming["art"], "name": incoming["name"], "qty": 1, "length": rework["cutLength"]}]
    normalized = []
    for raw, (kind, key, side, label) in zip(ops, expected):
        if not isinstance(raw, Mapping) or (raw.get("type"), raw.get("opKey"), raw.get("side", "")) != (kind, key, side):
            fail("операции не соответствуют выбранной обработке")
        card = find_card(raw)
        if card is None:
            fail(f"не выбрана карточка: {label}")
        if card.code not in allowed_codes[kind]:
            fail(f"карточка не соответствует операции: {label}")
        # Keep reference enrichment and times; discard unrelated manufacturing/consumption parameters.
        op = {k: deepcopy(v) for k, v in raw.items() if k in {
            "type", "opKey", "templateId", "opNum", "tPrep", "tOp", "tMachine", "linearTiming", "equipment",
            EQUIPMENT_ID, EQUIPMENT_TOOLS, "markKit",
        }}
        op["label"] = label
        if side:
            op["side"] = side
        if kind == "stripCable":
            op.update(tutCount=1, strip={"a": side == "A", "b": side == "B",
                                       "lenA": rework["stripLength"] if side == "A" else "",
                                       "lenB": rework["stripLength"] if side == "B" else ""})
        if kind == "tin":
            op["units"] = 1
        if kind == "insMark":
            marks = raw.get("marks")
            if not isinstance(marks, list) or not marks:
                fail("заполните маркировку")
            for mark in marks:
                if not isinstance(mark, Mapping) or not str(mark.get("text") or "").strip() or not str(mark.get("art") or "").strip():
                    fail("заполните надпись и материал маркировки")
                positive(mark.get("qty"), "количество меток")
                if mark_kind(str(mark.get("name") or mark.get("art") or "")) in TUBE_KINDS:
                    positive(mark.get("lengthMm"), "длина трубки")
            op["marks"] = deepcopy(marks)
        normalized.append(op)
    # Other generator modes may have left their connection/sketch settings in an imported config.
    base = {key: deepcopy(value) for key, value in config.items() if key not in {
        "coax", "connections", "caseLinks", "pinout", "bigAssembly", "wireSources", "twist", "spl", "seal", "cap", "hs", "wrap",
    }}
    return {**base, "tab": "rework", "rework": {**deepcopy(dict(rework)), "input": incoming}, "ops": normalized, "wires": wires, "strip": {},
            "tin": {"stripLen": str(rework.get("stripLength") or "")}}


def _ordered_physical_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Stable dependency order, with positional route references moved alongside their operations."""
    result = deepcopy(dict(config))
    raw = result.get("ops")
    if not isinstance(raw, list) or any(not isinstance(op, Mapping) for op in raw):
        raise ValueError("Не заданы операции сложной сборки")
    by_key: dict[str, int] = {}
    for position, op in enumerate(raw, start=1):
        key = op.get("opKey")
        if not isinstance(key, str) or not key.strip() or key in by_key:
            raise ValueError("Операции сложной сборки должны иметь уникальные ключи")
        by_key[key] = position
    for op in raw:
        dependencies = op.get("dependsOn", [])
        if not isinstance(dependencies, list) or any(not isinstance(key, str) or key not in by_key for key in dependencies):
            raise ValueError(f"Операция {op['opKey']}: отсутствующая зависимость сложной сборки")
    pending = list(raw)
    ordered: list[Mapping[str, Any]] = []
    done: set[str] = set()
    while pending:
        ready = next((index for index, op in enumerate(pending) if all(key in done for key in op.get("dependsOn", []))), None)
        if ready is None:
            raise ValueError("Невозможно упорядочить операции сложной сборки: цикл зависимостей")
        op = pending.pop(ready)
        ordered.append(op)
        done.add(op["opKey"])
    result["ops"] = ordered
    positions = {by_key[op["opKey"]]: index for index, op in enumerate(ordered, start=1)}
    route = result.get("route")
    if isinstance(route, Mapping):
        for block in route.get("blocks") or []:
            if isinstance(block, dict) and isinstance(block.get("ops"), list):
                block["ops"] = sorted(positions.get(pos, pos) for pos in block["ops"])
    elif ordered:
        # The contract may omit a drawn route. Keep dependencies in the ПФ graph as well as the list.
        last = ordered[-1]["opKey"]
        edges = [{"from": key, "to": op["opKey"]} for op in ordered for key in dict.fromkeys(op.get("dependsOn", []))]
        sources = {edge["from"] for edge in edges}
        edges.extend({"from": op["opKey"], "to": last} for op in ordered[:-1] if op["opKey"] not in sources)
        result["route"] = {"source": SCHEME_SOURCE, "blocks": [
            {"key": op["opKey"], "ops": [index], "name": str(op.get("label") or ""),
             **({"final": True} if op["opKey"] == last else {}),
             **({"kit": True} if op.get("type") in CUT_TYPES | TUT_CUT_TYPES else {})}
            for index, op in enumerate(ordered, start=1)], "edges": edges}
    return result


def _coax_finishing_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """Apply the finishing rule on rebuilds too; issued documents and pinned production tasks stay immutable."""
    if config.get("mode") != "coax":
        return config
    raw = config.get("ops")
    if not isinstance(raw, list) or any(not isinstance(op, Mapping) for op in raw):
        return config
    colors = [index for index, op in enumerate(raw) if op.get("type") == "coaxConnColor"]
    order = [index for index in range(len(raw)) if index not in colors]
    label = next((index for index in order if raw[index].get("opKey") == "coaxInsLabel"), None)
    coax = _coax(config)
    heat = next((index for index in order if raw[index].get("opKey") == "coaxHeat" and (
        raw[index].get("protective") or (coax.get("markMaterial") == "tape" and coax.get("markProtect")))), None)
    if label is not None and heat is not None:
        checks = [index for index in order if raw[index].get("type") == "coaxVswr"]
        order = [index for index in order if index not in {label, heat, *checks}] + [label, heat, *checks]
    order += colors
    if order == list(range(len(raw))) and not (label is not None and heat is not None):
        return config
    result = deepcopy(dict(config))
    result["ops"] = [deepcopy(raw[index]) for index in order]
    if label is not None and heat is not None and not result.get("tab"):
        result["tab"] = "coax"
    if result.get("opOrder"):
        result["opOrder"] = [str(op.get("opKey") or "") for op in result["ops"]]
    route = result.get("route")
    if isinstance(route, Mapping):
        if route.get("source") in {"generated", "derived"}:
            # Positional membership and source edges belonged to the old recipe. Re-derive the automatic PFs.
            result.pop("route")
            result["tab"] = "coax"
        else:
            positions = {old + 1: new + 1 for new, old in enumerate(order)}
            for block in route.get("blocks") or []:
                if isinstance(block, dict) and isinstance(block.get("ops"), list):
                    block["ops"] = [positions.get(pos, pos) for pos in block["ops"]]
    return result


_MARK_OPERATION_KEYS = frozenset({"coaxPrintLabel", "coaxInsLabel"})


KIT_NOT_IN_OPERATIONS_WARNING = "Состав КБ не вошёл ни в одну операцию"


def _kit_not_in_operations(config: Mapping[str, Any]) -> list[str]:
    """Позиции состава КБ, с которыми технолог собрал ЭТК «без них» (генератор и пакетная генерация пишут их в
    `build_config.kitNotInOperations`, #1278): ЭТК показывает их предупреждением, а не только история ревизий."""
    return [text for item in _list(config.get("kitNotInOperations")) if (text := str(item or "").strip())]


CABLE_CUT_CARD_WARNING = ("карты резки многожильного кабеля с разделкой нет — в ЭТК показана карта резки "
                          "коаксиального кабеля")


def _cable_cut_card_warnings(config: Mapping[str, Any], operations: Sequence[Mapping[str, Any]],
                             codes: Sequence[str]) -> list[str]:
    """713К.4 B06 (10.12.2026): cutting a multicore cable with stripping on the rotor asks for its own card (the generator
    writes `cardWant` = CUT_CABLE+Nstrip); while the library lacks it the operation carries the coax card — said in the
    document (on the sheet and in print). Cards built before 10.12 have no `cardWant`: nothing changes for them.

    One rule with the generator's «Проверка» (tcGenLogic `cableCardWarnings_` mirrors it): `cardWant` asks for
    CUT_CABLE+…, the operation's card is a coax rotor card CUT_COAX+… (a card the technologist picked by hand that is not
    a coax card — no warning: the text would be false); the cables are the rows of `config.wires` whose (art, name) the
    operation cuts — every one of them, `cores` is not needed (RJ configs carry none)."""
    wires = [item for item in config.get("wires") or [] if isinstance(item, Mapping)]
    key = lambda wire: (str(wire.get("art") or ""), str(wire.get("name") or ""))  # noqa: E731
    result = []
    for op, code in zip(operations, codes):
        want = str(op.get("cardWant") or "").strip()
        if (op.get("type") != "cutWireStrip" or not want.upper().startswith("CUT_CABLE+")
                or not code.strip().upper().startswith("CUT_COAX+")):
            continue
        own = {key(wire) for wire in op.get("wires") or [] if isinstance(wire, Mapping)}
        numbers = [str(pos) for pos, wire in enumerate(wires, start=1) if key(wire) in own]
        if numbers:
            result.append(f"{'Кабели' if len(numbers) > 1 else 'Кабель'} {', '.join(numbers)}: {CABLE_CUT_CARD_WARNING}")
    return result


# 13.12.2026: a wire name the cable bases do not know, while a mark there only adds words to it («ParLan Patch U/UTP
# Cat5e 4x2x0,60» vs «… Cat5e PVC 4х2х0,60»). The enricher (`techcard_build.enrich_wire_diameters`) puts those marks on
# the wire under `WIRE_SIMILAR_KEY` and never takes their values (another sheath may exist): a person fixes the name.
WIRE_SIMILAR_KEY = "refSimilar"
# The base's Ø of a wire whose Ø was typed in the card otherwise (`techcard_build.enrich_wire_diameters`): name → value.
WIRE_REFERENCE_KEY = "refValue"
_DIAMETER_WORDS = {"outerDiameter": "Ø провода", "conductorDiameter": "Ø жилы провода"}


def _wire_reference_warnings(config: Mapping[str, Any], operations: Sequence[Mapping[str, Any]]) -> list[str]:
    """Over the card's wires and the operations' wires, one warning per wire name: similar marks in the base
    (`WIRE_SIMILAR_KEY`), and per Ø typed in the card that the base gives otherwise (`WIRE_REFERENCE_KEY`)."""
    wires = [wire for wire in (*(config.get("wires") or []), *(wire for op in operations for wire in op.get("wires") or []))
             if isinstance(wire, Mapping)]
    similar: dict[str, list[str]] = {}
    typed: dict[tuple[str, str], tuple[object, object]] = {}
    for wire in wires:
        name = " ".join(str(wire.get("name") or wire.get("art") or "").split())
        marks = wire.get(WIRE_SIMILAR_KEY)
        if name and isinstance(marks, list) and marks and name not in similar:
            similar[name] = [str(item) for item in marks]
        reference = wire.get(WIRE_REFERENCE_KEY)
        for key in _DIAMETER_WORDS:
            if name and isinstance(reference, Mapping) and key in reference and (name, key) not in typed:
                typed[(name, key)] = (wire.get(key), reference[key])
    return [*(f"Провод «{name}» {WIRE_SIMILAR_WARNING}{'ая строка' if len(marks) == 1 else 'ие строки'}: "
              f"{', '.join(f'«{mark}»' for mark in marks)} — проверьте название в составе"
              for name, marks in similar.items()),
            *(f"{_DIAMETER_WORDS[key]} «{name}» в карте {_format(card)} мм, в БД {_format(base)} мм — {WIRE_TYPED_WARNING}"
              for (name, key), (card, base) in typed.items())]


def _case_rows(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Shield to the connector case (10.12.2026, 713К.4 B05): no contact, so not a link «end·pin → end·pin» — a row of
    the connection table with the case end only: `{"wire": "LiYCY 4x0,5 · экран", "shield": True, "to": {"end": "А1",
    "conn", "label", "case": True}}`. The generator writes `caseLinks` only from 10.12: older cards have none."""
    rows = []
    for item in config.get("caseLinks") or []:
        to = item.get("to") if isinstance(item, Mapping) else None
        end = str(to.get("end") or "").strip() if isinstance(to, Mapping) else ""
        if not end:
            continue
        rows.append({"wire": str(item.get("wire") or ""), "shield": True,
                     "to": {"end": end, "conn": str(to.get("conn") or ""), "label": str(to.get("label") or ""), "case": True}})
    return rows


def _unprinted_marks_warning(config: Mapping[str, Any], operations: Sequence[Mapping[str, Any]], codes: Sequence[str]) -> str:
    """Coax marks set in the input that no operation prints or puts on (708К. КБ11–14: marking tube without the printer
    flag ⇒ no print/label operations, пакет ЭТК 04.12, item 4c) — said in the document, never silently dropped."""
    if config.get("mode") != "coax":
        return ""
    marks = [mark for mark in _list(_coax(config).get("marks"))
             if isinstance(mark, Mapping) and str(mark.get("text") or "").strip()]
    if not marks:
        return ""
    carried = any(_list(op.get("marks")) or _printer_mark(op) or op.get("opKey") in _MARK_OPERATION_KEYS
                  or code.strip().upper().startswith(("PRINT_MARK", "INS_MARK"))
                  for op, code in zip(operations, codes))
    if carried:
        return ""
    return (f"Метки заданы во входе генератора ({_count_text(len(marks), 'метка', 'метки', 'меток')}), но ни одна операция "
            "их не печатает и не наклеивает — выберите материал меток в генераторе и пересохраните вход.")


# The generator screen's own warnings (L07, 21.12.2026): what only the form can check — a wire outside its contact's
# range, an operation the form leaves out for want of a card — sent with the config under this key and written into
# `document.warnings` as they are, so «Выпустить ЭТК» of the sheet and `/issue` demand the same decisions as the
# generator's «Проверка». The key lives in the stored generator input (`inputs`), so an automatic rebuild
# (`etk_derive`) gives the same list; `build_config` does not keep it. A config without the key (every card built
# before) builds exactly as before.
FORM_WARNINGS_KEY = "formWarnings"
# The wording edition of the sheet a config was built with (L07, 21.12.2026): the generator host (`GeneratorPane`) sends it with
# every build from now on, the stored input keeps it, so the automatic rebuild says the same. 1 — a trunk tube offset typed as 0
# reads «вплотную к разъёмам» (before: «расстояние нет в карте»); «нет карточки …» is not accepted «как есть». A config without the key (every card built before) keeps the
# old words; `build_config` does not keep the key.
WORDING_KEY = "etkWording"
_EDITION: ContextVar[int] = ContextVar("etk_wording_edition", default=0)
# Edition 1 (L07): an operation the ETK holds without its card («нет карточки …») is not accepted «как есть» — the fitter
# would get an operation without steps; the server says so itself, whatever the browser sent.
CARD_MISSING_EDITION = 1
FORM_WARNINGS_LIMIT = 200
FORM_WARNING_CHARS = 1000


def _form_warnings(config: Mapping[str, Any]) -> list[str]:
    raw = config.get(FORM_WARNINGS_KEY)
    if not isinstance(raw, list):
        return []
    found: list[str] = []
    for item in raw[:FORM_WARNINGS_LIMIT]:
        text = str(item).strip()[:FORM_WARNING_CHARS] if isinstance(item, str) else ""
        if text and text not in found:
            found.append(text)
    return found


def build_etk(
    config: Mapping[str, Any], cards: Sequence[OperationCardTemplate], *,
    operation_library_commit: str = "",
    technology_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return an immutable document snapshot suitable for ProjectTechcard.rebuild. `operation_library_commit` — only a
    provenance label in `source` (documents built from the SUPPLYMAP library carry its commit); empty — none. The
    generator screen's warnings (`FORM_WARNINGS_KEY`) are appended to `warnings` after the builder's own. A config with
    `endLetters: "АБ"` (`END_LETTERS_KEY`) is built with the letters А/Б (`_with_end_letters`)."""
    letters = end_letters_of(config)
    if FORM_WARNINGS_KEY not in config and WORDING_KEY not in config and not letters:
        return _build_etk(config, cards, operation_library_commit=operation_library_commit,
                          technology_source=technology_source)
    form = _form_warnings(config)
    wording = config.get(WORDING_KEY)
    token = _EDITION.set(wording if isinstance(wording, int) and not isinstance(wording, bool) and wording > 0 else 0)
    try:
        with end_letters(letters):
            document = _build_etk({key: value for key, value in config.items() if key not in (FORM_WARNINGS_KEY, WORDING_KEY)}, cards,
                                  operation_library_commit=operation_library_commit, technology_source=technology_source)
    finally:
        _EDITION.reset(token)
    own = [str(item) for item in document.get("warnings") or []]
    if letters:
        _with_end_letters(document, letters, own)
        with end_letters(letters):
            own.extend(_end_name_collisions(config))
    document["warnings"] = [*own, *(text for text in form if text not in own)]
    return document


# «Сохранить также в шаблон» asks which line of the template every filled line came from (`etk_live.fresh_card`): while
# `traced_lines` is on, a step and a tooling line carry their place in the template under this key. A line without it the
# builder wrote itself. Never in a built document.
TEMPLATE_LINE = "template_line"
PICKED_LINE = -1  # the machine chosen for this card, standing in place of the template's machines
_TRACED: ContextVar[bool] = ContextVar("etk_traced_lines", default=False)


@contextmanager
def traced_lines() -> Iterator[None]:
    token = _TRACED.set(True)
    try:
        yield
    finally:
        _TRACED.reset(token)


def _origin(place: int) -> dict[str, int]:
    return {TEMPLATE_LINE: place} if _TRACED.get() else {}


_END_OPERATION = re.compile(r"^[a-z][A-Za-z]*?([AB])(\d+)$")


def _end_name_collisions(config: Mapping[str, Any]) -> list[str]:
    """A drawing designation spelled like the fallback name of another end («Б1» typed for one, «Б1» for the end В1 that has
    none): two different ends read the same. The ends — the connector operations (`epKey`, else `opKey`) and the pin table."""
    names: dict[str, str] = {}

    def end(key: object, label: object) -> None:
        if END_KEY.match(str(key or "").strip()):
            key = str(key).strip()
            names[key] = names.get(key) or str(label or "").strip()

    for op in _list(config.get("ops")):
        if not isinstance(op, Mapping) or not isinstance(op.get("ep"), Mapping) or len(_list(op.get("epIds"))) > 1:
            continue
        found = _END_OPERATION.match(str(op.get("opKey") or "")) if op.get("type") in _END_OPERATION_TYPES else None
        end(op.get("epKey") or (f"{_SIDE_RU[found.group(1)]}{found.group(2)}" if found else ""), op["ep"].get("label"))
    for row in _list(config.get("connections")):
        for side in ("from", "to"):
            if isinstance(row, Mapping) and isinstance(row.get(side), Mapping):
                end(row[side].get("end"), row[side].get("label"))
    unnamed = {end_name(key): key for key, label in names.items() if not label}
    return [f"Обозначение «{label}» совпадает с именем другого конца без обозначения — задайте обозначение второму"
            for label in dict.fromkeys(label for key, label in names.items() if unnamed.get(label, key) != key)]


# The operations of one connector end: the end's number is in the opKey («insTermB1»), its designation in `ep.label`.
_END_OPERATION_TYPES = frozenset({"prsTerm", "insTerm", "solderConn", "insHousing"})


def end_letter_warning(code: str) -> str:
    """A template text naming an end in words the closed list of `etk_wording.end_phrases` does not cover."""
    return f"В тексте шаблона {code or 'без кода'} осталась буква конца «В»"


def _with_end_letters(document: dict[str, Any], letters: str, warnings: list[str]) -> None:
    """A card built with the letters А/Б: the key goes into every operation (the sheets get only an operation), and a
    template text that may still name the end «В» — in the title, the steps, tolerances, name, safety, defects or tooling
    (`etk_wording.card_texts`) — is said once per template (`end_letter_warning`), never rewritten."""
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    # The generator's own captions become an operation's title and card name: its words (lane T2), not a template's.
    labels = {str(op.get("label") or "").strip() for op in _list(config.get("ops")) if isinstance(op, Mapping)} - {""}
    for operation in document.get("operations") or []:
        if not isinstance(operation, dict):
            continue
        operation[END_LETTERS_KEY] = letters
        texts = [text for text in (*card_texts(operation.get("card")), str(operation.get("title") or ""))
                 if text.strip() not in labels]
        if operation.get("template_id") and any(left_end_letter(text) for text in texts):
            warning = end_letter_warning(str(operation.get("code") or "").strip())
            if warning not in warnings:
                warnings.append(warning)


def _build_etk(
    config: Mapping[str, Any], cards: Sequence[OperationCardTemplate], *,
    operation_library_commit: str = "",
    technology_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    config = _coax_finishing_config(_coax_quantity_config(config))
    if _coax(config).get("lengthBasis") == "finished":
        coax = dict(_coax(config))
        values = []
        for key in ("finishedLength", "lPlusA", "lPlusB"):
            raw = coax.get(key)
            try:
                value = Decimal(str(raw).strip().replace(",", "."))
            except (InvalidOperation, ValueError):
                raise ValueError(f"Для длины готового изделия задайте L и припуски L+ сторон А и {_end_b()}") from None
            if not value.is_finite() or value < 0 or (key == "finishedLength" and value == 0):
                raise ValueError("Длина L должна быть положительной, припуски L+ — неотрицательными")
            values.append(value)
        coax["cableLength"] = float(sum(values))
        config = {**config, "coax": coax}
    if config.get("mode") == "rework":
        config = _rework_config(config, cards)
    if config.get("mode") == MANUAL_MODE:
        return _build_manual(config, cards, operation_library_commit=operation_library_commit,
                             technology_source=technology_source)
    config = _sleeve_wording(config)
    if config.get("topologyVersion") == 1:
        config = _ordered_physical_config(config)
    raw_operations = config.get("ops")
    if not isinstance(raw_operations, list):
        raise ValueError("Нет операций для сборки")
    if (vswr_control(_coax(config).get("vswrControl")) or {}).get("mode") == "none":
        # «Контроль КСВН: не проверять» (генератор, владелец 22.10) — операции контроля в ЭТК нет.
        raw_operations = [item for item in raw_operations if not (isinstance(item, Mapping) and item.get("type") == "coaxVswr")]
        config = {**config, "ops": raw_operations}
    find_card = CardFinder(cards)
    cards_by_code: dict[str, OperationCardTemplate] = {}
    for item in cards:
        cards_by_code.setdefault(item.code, item)
    operations = [deepcopy(item) for item in raw_operations if isinstance(item, Mapping)]
    warnings: list[str] = []
    built: list[dict[str, Any]] = []
    found = [find_card(op) for op in operations]
    codes = [card.code if card else str(op.get("opNum") or "") for op, card in zip(operations, found)]
    for index, (op, card, code, link) in enumerate(zip(operations, found, codes, _generator_chain(operations, config, codes)), start=1):
        if card is None:
            warnings.append(_card_warning(op, index, code))
        built.append(_typed_operation(
            op, config, position=index, code=code, card=card, cards_by_code=cards_by_code,
            previous=link.previous, result=link.result, single=link.single, is_last=link.is_last,
            semis=link.semis, connector=_physical_connector(op) if config.get("topologyVersion") == 1 else _typed_connector(op, index),
            warnings=warnings, result_rows=link.rows, output=link.output,
        ))
    _distinct_typed_keys(built)
    _tubes_on_numbers(built)
    if unprinted := _unprinted_marks_warning(config, operations, codes):
        warnings.append(unprinted)
    if skipped := _kit_not_in_operations(config):
        warnings.append(f"{KIT_NOT_IN_OPERATIONS_WARNING}: {'; '.join(skipped)}")
    warnings.extend(_cable_cut_card_warnings(config, operations, codes))
    warnings.extend(_wire_reference_warnings(config, operations))

    connections = _connections(config) + _case_rows(config)
    document = {
        "schema_version": ETK_VERSION,
        "output_version": ETK_OUTPUT_VERSION,
        "kit": {
            "project": str(config.get("projectNo") or ""), "item": str(config.get("itemId") or ""),
            "index": str(config.get("assemblyIndex") or ""), "name": str(config.get("assemblyName") or ""),
            "part_quantity": _format(_part_quantity(config)), "mode": str(config.get("mode") or "wire"),
        },
        "operations": built,
        "topology": _topology(config),
        **({"connections": connections} if connections else {}),
        "warnings": warnings,
        "build_config": deepcopy(dict(config)),
        "source": {
            **({"operation_library_commit": operation_library_commit} if operation_library_commit else {}),
            **({"technology_snapshot": deepcopy(dict(technology_source))} if technology_source else {}),
        },
    }
    _with_otk_control(document)
    vswr_norm = _coax(config).get("vswrNorm")
    if isinstance(vswr_norm, Mapping):
        document["coaxVswrNorm"] = deepcopy(dict(vswr_norm))  # норма КСВН сборки по комплектующим (владелец 22.10)
    document["route"] = _route(document, strict=True, warnings=warnings)
    return document


def _with_otk_control(document: dict[str, Any]) -> None:
    """«Контроль ОТК: выборочно 1 из 50 / 1 шт. на партию / без проверки» — the ETK says it (key `otk_control`
    {mode, every, text}); every item (default) — nothing, the document stays as before the setting."""
    control = otk_control(document)
    if control["mode"] != "all":
        document["otk_control"] = {**control, "text": f"Контроль ОТК: {otk_control_text(control)}"}


def document_route(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The block scheme of any stored ETK, for the read path: its own `route`, else the generator's hand-edited
    `build_config.route`, else derived from the operations (documents before version 3). A stored
    scheme that no longer fits the operations gives way to the next one; totals always come from the operations as
    they are now. None — the document has no operations."""
    return _route(document, strict=False) if isinstance(document, Mapping) else None


def attach_route(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A copy of the document with `route` from `document_route` — how the API returns a card."""
    if document is None:
        return None
    result = dict(document)
    route = document_route(document)
    if route is not None:
        result["route"] = route
    return result
