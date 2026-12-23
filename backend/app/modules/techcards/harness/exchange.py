"""`.techmap-project.zip` of one harness (pure): `project/snapshot.json` as TECHMAP-GRAPHER writes it (snapshotFormat
4, harness design schemaVersion 1; SqliteProjectExportService.cs of e63befb, © Василий, SaveOurSouls, used with the
author's permission). One-way: after an import the ERP copy is the truth, nothing is synced back.

Library components placed on the drawing: the export writes the placements of this harness and the library revisions
they pin at the project level (`components.placement_graph`); the import puts them inside the design it returns, and
the save moves those revisions into the ERP library (`components.split_embedded`)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from io import BytesIO
import json
from typing import Any, Mapping
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
import zlib

from .schema import COMPONENT_GRAPH_KEYS, COMPONENT_PLACEMENTS, COMPONENT_SNAPSHOTS, HarnessError, plain
from .snapshot import SCHEMA_VERSION

SNAPSHOT_PATH = "project/snapshot.json"
SNAPSHOT_FORMAT = 4
_MB = 1024 * 1024
MAX_EXPORT_BYTES = 30 * _MB
# The archive is measured by its own headers before anything in it is unpacked. The snapshot — as much as the same
# snapshot.json uploaded without an archive; the other entries (attachments, never read here) — ten full uploads.
MAX_SNAPSHOT_BYTES = 30 * _MB
MAX_UNPACKED_BYTES = 300 * _MB
MAX_ENTRIES = 5_000
_ENTRY_HEADER = b"PK\x01\x02"  # one per file in the archive's directory
UNREADABLE = "Не удалось разобрать экспорт TECHMAP-GRAPHER"


class ExportRefused(ValueError):
    """The export is too large or not an archive ERP can read (the reason in Russian)."""


def _megabytes(size: int) -> str:
    """«30» / «30,1»: rounded up, so a file over the limit never reads as the limit itself."""
    tenths = -(-size * 10 // _MB)
    return f"{tenths // 10},{tenths % 10}" if tenths % 10 else str(tenths // 10)


def snapshot_bytes(content: bytes, file_name: str) -> bytes | None:
    """`project/snapshot.json` of an export (or the .json itself); None — the archive has none. ExportRefused — over a
    limit (checked before unpacking) or unreadable. An archive inside the archive is never opened."""
    if not content:
        raise ExportRefused("Файл пустой")
    if len(content) > MAX_EXPORT_BYTES:
        raise ExportRefused(f"Файл {_megabytes(len(content))} МБ — больше {_megabytes(MAX_EXPORT_BYTES)} МБ")
    if file_name.lower().endswith(".json"):
        return content
    entries = content.count(_ENTRY_HEADER)  # before ZipFile lists them; an uncompressed inner archive counts too
    if entries > MAX_ENTRIES:
        raise ExportRefused(f"В архиве {entries} файлов — больше {MAX_ENTRIES}")
    try:
        with ZipFile(BytesIO(content)) as archive:
            unpacked = sum(entry.file_size for entry in archive.infolist())
            try:
                entry = archive.getinfo(SNAPSHOT_PATH)
            except KeyError:
                entry = None
            if entry is not None and entry.file_size > MAX_SNAPSHOT_BYTES:
                raise ExportRefused(f"{SNAPSHOT_PATH} в архиве — {_megabytes(entry.file_size)} МБ после распаковки, "
                                    f"больше {_megabytes(MAX_SNAPSHOT_BYTES)} МБ")
            if unpacked > MAX_UNPACKED_BYTES:
                raise ExportRefused(f"Архив распаковывается в {_megabytes(unpacked)} МБ — больше "
                                    f"{_megabytes(MAX_UNPACKED_BYTES)} МБ")
            if entry is None:
                return None
            if entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):  # the only ones read in bounded portions
                raise ExportRefused(UNREADABLE)
            with archive.open(entry) as stream:
                # A read with a size stops there whatever the header declares; the second one checks the sum (CRC).
                payload = stream.read(entry.file_size + 1)
                stream.read(1)
            return payload
    except ExportRefused:
        raise
    except (BadZipFile, RuntimeError, ValueError, OSError, EOFError, zlib.error) as error:
        raise ExportRefused(UNREADABLE) from error


def parse_snapshot(payload: bytes) -> Any:
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ExportRefused(UNREADABLE) from error


def _rows(value: object) -> list[dict[str, Any]]:
    return [dict(item) for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _utc(value: datetime) -> str:
    return value.isoformat()


def export_zip(design: Mapping[str, Any], *, project: str, index: str, product: str, name: str, quantity: object,
               harness_id: str, created: datetime, updated: datetime,
               components: Mapping[str, Any] | None = None) -> bytes:
    """The archive of one harness: the ERP project number is the project designation, the position index is the
    harness designation (`product` — the full product id, the project name when the position has none), ids are
    stable per project / КД row. `components` — the placement graph of the drawing (placements and snapshots)."""
    run = plain(quantity) if isinstance(quantity, Decimal) else quantity
    content = {key: value for key, value in design.items() if key not in COMPONENT_GRAPH_KEYS}
    graph = components or {}
    project_id = str(uuid5(NAMESPACE_URL, f"fraxis-erp:project:{project}"))
    placements = [{**row, "harnessId": harness_id} for row in _rows(graph.get("placements"))]
    snapshots = [{**row, "projectId": project_id} for row in _rows(graph.get("snapshots"))]
    snapshot = {
        "snapshotFormat": SNAPSHOT_FORMAT,
        "project": {
            "projectId": project_id, "designation": project,
            "increment": 1, "name": name or product, "batchQuantity": run, "status": "active",
            "revision": 1, "createdUtc": _utc(created), "updatedUtc": _utc(updated),
        },
        "harnesses": [{
            "harnessId": harness_id, "designation": index, "quantity": run, "sortOrder": 0,
            "createdUtc": _utc(created), "updatedUtc": _utc(updated), "documents": [],
            "design": {"schemaVersion": SCHEMA_VERSION, "content": content},
        }],
        "attachments": [], "pinnedCharacteristics": [],
        COMPONENT_SNAPSHOTS: snapshots, COMPONENT_PLACEMENTS: placements,
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr(SNAPSHOT_PATH, json.dumps(snapshot, ensure_ascii=False, indent=2))
    return buffer.getvalue()


def design_from_export(content: bytes, file_name: str, *, index: str, product: str) -> dict[str, Any]:
    """The design document of this position from a TECHMAP-GRAPHER export (`.techmap-project.zip`, or its
    snapshot.json): the harness designated as the position (index or full product id), else the only one."""
    try:
        payload = snapshot_bytes(content, file_name)
        if payload is None:
            raise HarnessError(f"В архиве нет {SNAPSHOT_PATH} — это не экспорт TECHMAP-GRAPHER")
        snapshot = parse_snapshot(payload)
    except ExportRefused as error:
        raise HarnessError(str(error)) from error
    if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("harnesses"), list):
        raise HarnessError("Это не экспорт TECHMAP-GRAPHER: нет списка жгутов")
    harnesses = [item for item in snapshot["harnesses"] if isinstance(item, Mapping)]
    if not harnesses:
        raise HarnessError("В экспорте нет ни одного жгута")
    wanted = {index.strip().upper(), product.upper()}
    named = [item for item in harnesses if str(item.get("designation") or "").strip().upper() in wanted]
    if len(named) == 1:
        harness = named[0]
    elif len(harnesses) == 1:
        harness = harnesses[0]
    else:
        listed = ", ".join(str(item.get("designation") or "без обозначения") for item in harnesses)
        raise HarnessError(f"В экспорте {len(harnesses)} жгута(ов) ({listed}), жгута «{index}» среди них нет")
    design = harness.get("design")
    if not isinstance(design, Mapping):
        raise HarnessError(f"У жгута «{harness.get('designation') or index}» в экспорте нет чертежа")
    if design.get("schemaVersion") is not None and design.get("schemaVersion") != SCHEMA_VERSION:
        raise HarnessError(f"Поддерживается только схема чертежа {SCHEMA_VERSION}, в экспорте — {design.get('schemaVersion')}")
    inner = design.get("content")
    result = dict(inner) if isinstance(inner, Mapping) else dict(design)
    # The library placements of this harness and the snapshots they pin (project-level in the export) go inside.
    if not any(key in result for key in COMPONENT_GRAPH_KEYS):
        harness_id = str(harness.get("harnessId") or "")
        placements = [row for row in _rows(snapshot.get(COMPONENT_PLACEMENTS))
                      if harness_id and str(row.get("harnessId") or "") == harness_id]
        used = {str(row.get("snapshotId") or "") for row in placements}
        if placements:
            result[COMPONENT_PLACEMENTS] = placements
            result[COMPONENT_SNAPSHOTS] = [row for row in _rows(snapshot.get(COMPONENT_SNAPSHOTS))
                                           if str(row.get("snapshotId") or "") in used]
    return result
