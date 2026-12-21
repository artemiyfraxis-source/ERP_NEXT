"""Контракт «у каждого события журнала есть русское название».

Системный журнал показывает событие по `EVENT_NAMES` в `frontend/src/auditLabels.ts`. Тест собирает из кода backend
все типы событий, которые он может записать, и требует название для каждого:

* строковая константа вида `модуль.событие` (любая, что целиком совпадает с шаблоном и стоит в коде приложения);
* любая константа, которую передают как `event_type=...`, даже с новым модулем;
* f-строки `f"модуль.префикс_{event}"`: значения берутся из вызовов той же функции (`_audit(uow, x, "created")`),
  из присваиваний `status = "created"` и из перечислений констант; то, что так не вычислить, перечислено в
  `UNRESOLVED_FAMILIES` ниже.

Упал тест — добавьте строку «тип события»: «Русское название» в `EVENT_NAMES` файла `frontend/src/auditLabels.ts`.
"""
from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
LABELS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "auditLabels.ts"

PREFIXES = (
    "request", "requests", "procurement", "receiving", "grn", "warehouse", "fulfillment", "production", "shipping",
    "techcards", "references", "identity", "purchasing", "operations", "notification", "arbiter", "equipment_setup",
)
SHAPE = re.compile(r"(?:%s)\.[a-z][a-z0-9_]*" % "|".join(PREFIXES))
ANY_SHAPE = re.compile(r"[a-z_]+\.[a-z][a-z0-9_]*")

# Семейства, значения которых из кода не вычислить (значение приходит из перечисления или из аргумента-выражения).
UNRESOLVED_FAMILIES: dict[str, tuple[str, ...]] = {
    "equipment_setup.": ("assigned", "start", "block", "resume", "ready", "cancel"),
    "identity.leave_": ("approved", "registered", "rejected"),
    "production.cutting_": ("start", "submit", "line", "downtime_start", "downtime_stop"),
}


# События, которые пишут скрипты сопровождения ВНЕ backend/app (кода приложения их не видно). Название такого события
# заводят в EVENT_NAMES файла frontend/src/auditLabels.ts, а тип добавляют сюда — тогда контракт следит и за ним.
EXTERNAL_EVENT_TYPES: tuple[str, ...] = (
    "references.tech_record_value_corrected",  # исправление значения справочника по документу изготовителя
)


def _known_names() -> set[str]:
    text = LABELS.read_text(encoding="utf-8").split("const DETAIL_LABELS")[0]
    return set(re.findall(r'^\s*"([a-z_]+\.[a-z0-9_]+)":', text, re.M))


def _consts(node: ast.AST) -> list[str] | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        left, right = _consts(node.body), _consts(node.orelse)
        return left + right if left is not None and right is not None else None
    return None


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _resolve(var: str, node: ast.AST, parents: dict, trees: dict[Path, ast.AST], path: Path, texts: dict[Path, str]) -> tuple[list[str], bool]:
    """(значения, полны ли они) подставляемого имени: параметр функции, локальное присваивание или переменная генератора."""
    ancestors = list(_ancestors(node, parents))
    scope = next((a for a in ancestors if isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    for comp in ancestors:
        if comp is scope:
            break
        for gen in getattr(comp, "generators", ()):
            if isinstance(gen.target, ast.Name) and gen.target.id == var and isinstance(gen.iter, (ast.Tuple, ast.List)):
                values = [_consts(item) for item in gen.iter.elts]
                if all(v is not None for v in values):
                    return [v[0] for v in values], True  # type: ignore[index]
    if scope is None:
        return [], False
    args = [a.arg for a in scope.args.posonlyargs + scope.args.args]
    found: list[str] = []
    partial = False
    if var in args:
        index = args.index(var)
        owner = path.stem
        for other, tree in trees.items():
            if other != path and not _imports(trees[other], owner, scope.name):
                continue
            for call in _calls(tree).get(scope.name, ()):
                arg = call.args[index] if index < len(call.args) else next((k.value for k in call.keywords if k.arg == var), None)
                values = _consts(arg) if arg is not None else None
                if values is None:
                    partial = True
                    continue
                found += values
        return found, not partial
    for assign in ast.walk(scope):
        if isinstance(assign, ast.Assign) and any(isinstance(t, ast.Name) and t.id == var for t in assign.targets):
            values = _consts(assign.value)
            if values is None:
                partial = True
                continue
            found += values
    return found, bool(found) and not partial


_CALLS: dict[int, dict[str, list[ast.Call]]] = {}


def _calls(tree: ast.AST) -> dict[str, list[ast.Call]]:
    """Вызовы файла по имени функции (строится один раз на файл)."""
    if id(tree) not in _CALLS:
        index: dict[str, list[ast.Call]] = {}
        for call in ast.walk(tree):
            if isinstance(call, ast.Call):
                name = call.func.id if isinstance(call.func, ast.Name) else call.func.attr if isinstance(call.func, ast.Attribute) else ""
                index.setdefault(name, []).append(call)
        _CALLS[id(tree)] = index
    return _CALLS[id(tree)]


_IMPORTS: dict[int, set[tuple[str, str]]] = {}


def _imports(tree: ast.AST, module: str, name: str) -> bool:
    """Файл берёт `name` из модуля `module` (`from .module import name`) — его вызовы считаются вызовами той функции."""
    if id(tree) not in _IMPORTS:
        _IMPORTS[id(tree)] = {((n.module or "").split(".")[-1], a.name) for n in ast.walk(tree)
                              if isinstance(n, ast.ImportFrom) for a in n.names}
    return (module, name) in _IMPORTS[id(tree)]


def _ancestors(node: ast.AST, parents: dict):
    while node in parents:
        node = parents[node]
        yield node


@lru_cache(maxsize=1)
def collect() -> tuple[set[str], list[str]]:
    """(все типы событий, которые код может записать; семейства f-строк, которые не удалось вычислить)."""
    files = [p for p in APP.rglob("*.py") if "tests" not in p.parts]
    texts = {p: p.read_text(encoding="utf-8") for p in files}
    trees = {p: ast.parse(texts[p]) for p in files}
    events: set[str] = set()
    unresolved: list[str] = []
    for path, tree in trees.items():
        parents = _parents(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and SHAPE.fullmatch(node.value) \
                    and not isinstance(parents.get(node), ast.JoinedStr):
                events.add(node.value)
            elif isinstance(node, ast.keyword) and node.arg == "event_type" and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str) and ANY_SHAPE.fullmatch(node.value.value):
                events.add(node.value.value)
            elif isinstance(node, ast.JoinedStr):
                parts = node.values
                head = parts[0].value if parts and isinstance(parts[0], ast.Constant) else ""
                holes = [p for p in parts if isinstance(p, ast.FormattedValue)]
                if not (isinstance(head, str) and re.match(r"(?:%s)\.[a-z_]*$" % "|".join(PREFIXES), head)) or len(holes) != 1 \
                        or len(parts) != 2 or not isinstance(holes[0].value, (ast.Name, ast.Attribute)):
                    continue
                values, complete = ([], False) if isinstance(holes[0].value, ast.Attribute) \
                    else _resolve(holes[0].value.id, node, parents, trees, path, texts)
                listed = UNRESOLVED_FAMILIES.get(head, ())
                if not complete and not listed:
                    unresolved.append(f"{path.relative_to(APP.parent)}: f\"{head}{{…}}\"")
                events.update(f"{head}{value}" for value in [*values, *listed])
    events.update(EXTERNAL_EVENT_TYPES)
    return events, sorted(set(unresolved))


def test_every_audit_event_has_a_russian_name() -> None:
    events, _ = collect()
    missing = sorted(events - _known_names())
    assert not missing, (
        "У событий журнала нет русского названия: " + ", ".join(missing)
        + ". Добавьте «тип события»: «Русское название» в EVENT_NAMES файла frontend/src/auditLabels.ts "
        "(для события чужого модуля — тоже туда, это общий словарь)."
    )


def test_event_families_are_resolvable() -> None:
    _, unresolved = collect()
    assert not unresolved, (
        "Не удалось вычислить значения f-строки типа события: " + "; ".join(unresolved)
        + ". Перечислите значения в UNRESOLVED_FAMILIES теста backend/tests/test_audit_event_names.py "
        "и добавьте названия в EVENT_NAMES файла frontend/src/auditLabels.ts."
    )


def test_collector_sees_the_events_it_must() -> None:
    events, _ = collect()
    # Страховка от тихо сломанного сборщика: известные литералы и вычисленные семейства.
    assert {"identity.api_token_created", "fulfillment.items_taken", "operations.project_task_reopened_by_rule",
            "purchasing.supplier_created", "production.marking_profile_saved"} <= events
    assert len(events) > 250
