"""Lossless SUPPLYMAP operation-card templates with parsed execution semantics."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
import re
from typing import Container, Mapping, Sequence


SPECIAL_CODES = {
    "PRS_CAP | Опрессовка крышки коакс": "PRS_CAP_COAX",
    "INS_MARK | Монтаж маркировки": "INS_MARK_HARNESS",
}
# Плейсхолдер ревизии из шаблона («‹рев.›») — не значение (SUPPLYMAP TcRecord.gs tcRecordNormalize_,
# TcRecordDb.gs tcRecordDbRows_): пишем пусто вместо него.
REVISION_PLACEHOLDER_PATTERN = re.compile(r"^‹.*›$")
TOOL_COLUMNS = {
    "Инструмент": {"number": 1, "name": 2, "inventory_number": 6},
    "Матрицы": {"number": 1, "name": 2, "inventory_number": 6},
    "Оснастка": {"number": 1, "name": 2, "inventory_number": 6},
    "Оборудование": {"number": 1, "name": 2, "inventory_number": 5, "program": 6},
    "Расходники": {"number": 1, "name": 2, "parameters": 3, "norm": 4, "unit": 6},
}


# Migration 0192 merged each (A)/(B) template pair into one template per code; the merged id is the side's id without
# its suffix («-a»/«-b» — the slug of «(A)»/«(B)», Latin or Cyrillic). Saved history may still name a side's id.
FORMER_SIDE_ID = re.compile(r"^(.+)-[abав]$")
# The codes whose templates were (A)/(B) pairs in the library: their ETK title keeps the side mark («(А)»/«(В)»).
FORMER_PAIR_CODES = frozenset({
    "INS_housing_COAX", "INS_housing_COAX_clamp", "INS_terminal_1.00", "INS_terminal_1.25", "INS_terminal_1.5",
    "INS_terminal_2", "INS_terminal_2,54-6,3", "PRS_TERMINAL_auto", "SDR_COAX_pin", "SDR_COAX_pin_R/A",
    "SDR_COAX_housing", "STRIP_COAX_auto",
})


def resolve_template_id(
    template_id: object, op_num: object, known_ids: Container[str],
    ids_by_code: Mapping[str, Sequence[str]] | None = None,
) -> str | None:
    """The library template an operation names: its own id; for a former side's id (0192) — the merged template (the
    id without the side suffix), else the one template of the operation's code. Any other unknown id — None (the
    card is gone from the library: the ETK keeps «нет карточки»)."""
    clean = str(template_id or "").strip()
    if not clean:
        return None
    if clean in known_ids:
        return clean
    former = FORMER_SIDE_ID.match(clean)
    if former is None:
        return None
    if former.group(1) in known_ids:
        return former.group(1)
    found = (ids_by_code or {}).get(str(op_num or "").strip(), ())
    return found[0] if len(found) == 1 else None


def takes_template(op: Mapping[str, object], template_id: str, code: str) -> bool:
    """Does an ETK operation take this template: by its id, a former (A)/(B) side's id (0192) or the operation code —
    as `etk_live.template_for` and a rebuild pick it («Где используется», удаление шаблона-листа)."""
    own = str(op.get("template_id") or "").strip()
    former = FORMER_SIDE_ID.match(own)
    wanted = code.strip().casefold()
    return own == template_id or bool(former and former.group(1) == template_id) or bool(
        wanted and str(op.get("code") or "").strip().casefold() == wanted)


def _cell(rows: Sequence[Sequence[object]], row: int, column: int) -> str:
    if row >= len(rows) or column >= len(rows[row]):
        return ""
    value = rows[row][column]
    return "" if value is None else str(value).strip()


@dataclass(frozen=True)
class OperationCardStep:
    number: str
    kind: str
    text: str
    tolerance: str


@dataclass(frozen=True)
class OperationCardTool:
    section: str
    number: str
    name: str
    inventory_number: str = ""
    program: str = ""
    parameters: str = ""
    norm: str = ""
    unit: str = ""


@dataclass(frozen=True)
class OperationCardImage:
    """A picture anchored over the template grid (SUPPLYMAP TcTemplates.gs tcLibraryBlocks_).

    SUPPLYMAP keeps the actual file in a Google Drive cache; ERP has no such storage yet, so only
    the placement/reference metadata is carried through (решено агентом — проверить: revisit once
    ERP has its own file storage for template images)."""

    row: int
    col: int
    drive_file_id: str
    width: float | int | None = None
    height: float | int | None = None


@dataclass(frozen=True)
class OperationCardTemplate:
    source_id: str
    code: str
    title: str
    name: str
    category: str
    designation: str
    revision: str
    safety: str
    defects: str
    steps: tuple[OperationCardStep, ...]
    tooling: tuple[OperationCardTool, ...]
    raw_rows: tuple[tuple[str, ...], ...]
    images: tuple[OperationCardImage, ...] = ()
    # След правки в ERP (SUPPLYMAP БД.ОП-ТК «ИЗМЕНЕНО» / «КЕМ»): пусто — запись как в снимке библиотеки.
    changed_at: datetime | None = None
    changed_by: str = ""

    def with_edit(self, edit: OperationRecordEdit, *, changed_at: datetime, changed_by: str) -> OperationCardTemplate:
        """The template with a portal edit laid over its snapshot content (SUPPLYMAP tcRecordSave_ writes the
        record's name, safety, defects, revision, steps and tooling as a whole)."""
        return replace(
            self, name=edit.name, safety=edit.safety, defects=edit.defects, revision=edit.revision,
            steps=edit.steps, tooling=edit.tooling, changed_at=changed_at, changed_by=changed_by,
        )

    def document(self) -> dict:
        return {
            "code": self.code,
            "title": self.title,
            "name": self.name,
            "category": self.category,
            "designation": self.designation,
            "revision": self.revision,
            "safety": self.safety,
            "defects": self.defects,
            "steps": [step.__dict__ for step in self.steps],
            "tooling": [tool.__dict__ for tool in self.tooling],
            "images": [image.__dict__ for image in self.images],
        }


def _parse_images(images: object) -> tuple[OperationCardImage, ...]:
    if not isinstance(images, Sequence) or isinstance(images, (str, bytes)):
        return ()
    result = []
    for item in images:
        if not isinstance(item, Mapping):
            continue
        result.append(OperationCardImage(
            row=int(item.get("row") or 0),
            col=int(item.get("col") or 0),
            drive_file_id=str(item.get("driveFileId") or "").strip(),
            width=item.get("width"),
            height=item.get("height"),
        ))
    return tuple(result)


def parse_operation_template(
    *, source_id: str, title: str, category: str, rows: Sequence[Sequence[object]],
    images: object = None,
) -> OperationCardTemplate:
    clean_id = str(source_id or "").strip()
    clean_title = str(title or _cell(rows, 0, 0)).strip()
    if not clean_id or not clean_title or not rows:
        raise ValueError("У шаблона техкарты нет id, заголовка или строк")
    code = SPECIAL_CODES.get(clean_title, clean_title.split(" | ", 1)[0].strip())
    name = clean_title.split(" | ", 1)[1].strip() if " | " in clean_title else ""
    if not code:
        raise ValueError("В заголовке шаблона нет кода операции")

    safety = ""
    defects = ""
    steps = []
    tooling = []
    for row_index, row in enumerate(rows):
        for column in range(len(row)):
            value = _cell(rows, row_index, column)
            if not safety and re.match(r"^ВАЖНО!\s*ТРЕБОВАНИЕ БЕЗОПАСНОСТИ", value, re.IGNORECASE):
                safety = value
            if not defects and re.match(r"^ТИПОВЫЕ ДЕФЕКТЫ", value, re.IGNORECASE):
                defects = value
        section = _cell(rows, row_index, 0)
        if section in {"Операция", "Контроль"}:
            text = _cell(rows, row_index, 2)
            if text:
                steps.append(OperationCardStep(
                    number=_cell(rows, row_index, 1),
                    kind=section,
                    text=text,
                    tolerance=_cell(rows, row_index, 6),
                ))
        columns = TOOL_COLUMNS.get(section)
        if columns:
            values = {key: _cell(rows, row_index, column) for key, column in columns.items()}
            if values.get("name"):
                tooling.append(OperationCardTool(section=section, **values))
    if not steps:
        raise ValueError(f"В шаблоне {clean_title} нет шагов операции")

    raw_rows = tuple(tuple("" if cell is None else str(cell) for cell in row) for row in rows)
    return OperationCardTemplate(
        source_id=clean_id,
        code=code,
        title=clean_title,
        name=name,
        category=str(category or "").strip(),
        designation=_cell(rows, 2, 2),
        revision="" if REVISION_PLACEHOLDER_PATTERN.match(_cell(rows, 2, 5)) else _cell(rows, 2, 5),
        safety=safety,
        defects=defects,
        steps=tuple(steps),
        tooling=tuple(tooling),
        raw_rows=raw_rows,
        images=_parse_images(images),
    )


def parse_operation_library(items: Sequence[Mapping[str, object]]) -> tuple[OperationCardTemplate, ...]:
    """The bundled library: one template per id and one per operation code."""
    ids = [str(item.get("id") or "").strip() for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("В библиотеке есть повторяющийся id шаблона")
    cards = []
    for item in items:
        rows = item.get("rows")
        if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
            raise ValueError("Строки шаблона должны быть матрицей")
        cards.append(parse_operation_template(
            source_id=str(item.get("id") or ""),
            title=str(item.get("title") or ""),
            category=str(item.get("category") or ""),
            images=item.get("images"),
            rows=rows,
        ))
    codes = Counter(card.code.casefold() for card in cards)
    repeated = sorted({card.code for card in cards if codes[card.code.casefold()] > 1})
    if repeated:
        raise ValueError(f"В библиотеке у кода операции больше одного шаблона: {', '.join(repeated)}")
    return tuple(cards)


# ── Правка записи в ERP (SUPPLYMAP TcRecord.gs «Правка записи в портале», этап 3) ──
RECORD_STEP_KINDS = ("Операция", "Контроль")
RECORD_TOOL_SECTIONS = ("Инструмент", "Матрицы", "Оснастка", "Оборудование", "Расходники")
RECORD_SAFETY_HEAD = "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:"


@dataclass(frozen=True)
class OperationRecordEdit:
    name: str
    safety: str
    defects: str
    revision: str
    steps: tuple[OperationCardStep, ...]
    tooling: tuple[OperationCardTool, ...]

    def as_json(self) -> dict:
        return {
            "name": self.name, "safety": self.safety, "defects": self.defects, "revision": self.revision,
            "steps": [step.__dict__ for step in self.steps],
            "tooling": [tool.__dict__ for tool in self.tooling],
        }

    @classmethod
    def from_json(cls, value: Mapping[str, object]) -> OperationRecordEdit:
        steps = value.get("steps") or []
        tooling = value.get("tooling") or []
        return cls(
            name=str(value.get("name") or ""), safety=str(value.get("safety") or ""),
            defects=str(value.get("defects") or ""), revision=str(value.get("revision") or ""),
            steps=tuple(OperationCardStep(**item) for item in steps if isinstance(item, Mapping)),
            tooling=tuple(OperationCardTool(**item) for item in tooling if isinstance(item, Mapping)),
        )


def _text(value: object) -> str:
    return re.sub(r"\r\n?", "\n", "" if value is None else str(value)).strip()


def normalize_record_edit(value: Mapping[str, object]) -> OperationRecordEdit:
    """SUPPLYMAP TcRecord.gs tcRecordNormalize_: empty steps and tooling rows are dropped; steps are numbered
    through, tooling inside its own section; an empty tolerance is «-»; safety is stored with the form's heading;
    the revision placeholder «‹рев.›» is not a revision. Raises ValueError with the GAS message."""
    name = _text(value.get("name"))
    if not name:
        raise ValueError("Название операции не может быть пустым")
    steps = []
    for item in value.get("steps") or []:
        if not isinstance(item, Mapping) or not _text(item.get("text")):
            continue
        kind = _text(item.get("kind"))
        if kind not in RECORD_STEP_KINDS:
            raise ValueError(f"Шаг {len(steps) + 1}: тип «{kind}» — нужен «Операция» или «Контроль»")
        steps.append(OperationCardStep(
            number=str(len(steps) + 1), kind=kind, text=_text(item.get("text")),
            tolerance=_text(item.get("tolerance")) or "-",
        ))
    if not steps:
        raise ValueError("В операции должен остаться хотя бы один шаг")
    per_section: dict[str, int] = {}
    tooling = []
    for item in value.get("tooling") or []:
        if not isinstance(item, Mapping) or not _text(item.get("name")):
            continue
        section = _text(item.get("section"))
        if section not in RECORD_TOOL_SECTIONS:
            raise ValueError(f"Оснастка «{_text(item.get('name'))}»: раздел «{section}» неизвестен")
        per_section[section] = per_section.get(section, 0) + 1
        tooling.append(OperationCardTool(
            section=section, number=str(per_section[section]), name=_text(item.get("name")),
            inventory_number=_text(item.get("inventory_number")), program=_text(item.get("program")),
            parameters=_text(item.get("parameters")), norm=_text(item.get("norm")), unit=_text(item.get("unit")),
        ))
    safety = _text(value.get("safety"))
    if safety and not safety.startswith(RECORD_SAFETY_HEAD):
        safety = f"{RECORD_SAFETY_HEAD}\n{safety}"
    revision = _text(value.get("revision"))
    return OperationRecordEdit(
        name=name, safety=safety, defects=_text(value.get("defects")),
        revision="" if REVISION_PLACEHOLDER_PATTERN.match(revision) else revision,
        steps=tuple(steps), tooling=tuple(tooling),
    )
