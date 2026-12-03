"""Рисунки стандартов идут за своими строками СТО: дефекты коаксиала — в СТО ФРАК-003-2026 (owner 03.12.2026).

Таблица `techcard_std_figures` (0148) хранит рисунки по коду строки СТО. Владелец 03.12.2026 вынес дефекты коаксиальных
кабельных сборок из СТО ФРАК-001-2026 (ред. 4) в новый СТО ФРАК-003-2026 с нумерацией 5.x.y. Чтобы карточка «Типовые
дефекты» ЭТК показывала прежние рисунки, их коды переписываются по карте (58 пар, позиции не меняются):
- 4.1.5–7 → 5.1.1–3; 4.2.28–36 → 5.2.1–9; 4.3.35–39 → 5.3.1–5; 4.3.47–53 → 5.4.1–7;
- 4.4.5.1–15 → 5.5.1–15; 4.8.1–15 → 5.6.1–15; 4.5.14–15 → 5.7.1–2; 4.8.16–17 → 5.8.1–2.
Карта — литерал здесь: миграция не читает данные приложения, которые потом поменяются. Коды 003 (5.x.y) с кодами 001
(4.x.y) не пересекаются; если в таблице уже есть код 5.x.y, миграция отказывает, а не сливает рисунки.

СТО-001 ред. 4 также слил строки: рисунки 4.4.2.9 уходят к 4.4.2.8, рисунки 4.5.13 — к 4.5.2, позиции дописываются
после последней позиции целевой строки в прежнем порядке. Если у целевой строки стало бы больше 6 рисунков (лимит
приложения MAX_FIGURES_PER_CODE), миграция отказывает с числами. Рисунки удалённой строки 4.6.9 остаются как есть.

DESTRUCTIVE = False: строки не удаляются, меняются только код и (у слитых) позиция. Откат возвращает коды 58 пар;
слияние из данных не обратимо (не видно, какой рисунок был у 4.4.2.9 / 4.5.13), поэтому слитые рисунки остаются
под целевым кодом.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0237_std_figures_sto003_codes"
down_revision: str | None = "0236_batch_passport_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESTRUCTIVE = False

TABLE = "techcard_std_figures"
MAX_FIGURES_PER_CODE = 6  # как в app/modules/techcards/std_figures.py на 03.12.2026

# (префикс старого кода, первый номер, префикс нового кода, сколько строк) — нумерация нового идёт с 1.
_RANGES = (
    ("4.1.", 5, "5.1.", 3),
    ("4.2.", 28, "5.2.", 9),
    ("4.3.", 35, "5.3.", 5),
    ("4.3.", 47, "5.4.", 7),
    ("4.4.5.", 1, "5.5.", 15),
    ("4.8.", 1, "5.6.", 15),
    ("4.5.", 14, "5.7.", 2),
    ("4.8.", 16, "5.8.", 2),
)
MOVES: dict[str, str] = {
    f"{old}{start + i}": f"{new}{i + 1}" for old, start, new, count in _RANGES for i in range(count)
}
MERGES = (("4.4.2.9", "4.4.2.8"), ("4.5.13", "4.5.2"))

assert len(MOVES) == 58 and len(set(MOVES.values())) == 58


def _count(bind, code: str) -> int:
    return bind.execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE sto_code = :c"), {"c": code}).scalar_one()


def upgrade() -> None:
    bind = op.get_bind()
    taken = bind.execute(sa.text(f"SELECT DISTINCT sto_code FROM {TABLE} WHERE sto_code LIKE '5.%' ORDER BY sto_code")).scalars().all()
    if taken:
        raise RuntimeError(f"0237: в {TABLE} уже есть рисунки с кодами СТО-003 ({', '.join(taken)}) — перенос не сливает, разберите вручную")
    for source, target in MERGES:
        moving, present = _count(bind, source), _count(bind, target)
        if moving and moving + present > MAX_FIGURES_PER_CODE:
            raise RuntimeError(
                f"0237: слияние {source} → {target} дало бы {moving + present} рисунков "
                f"({present} + {moving}) при лимите {MAX_FIGURES_PER_CODE}"
            )
    for old, new in MOVES.items():
        bind.execute(sa.text(f"UPDATE {TABLE} SET sto_code = :new WHERE sto_code = :old"), {"old": old, "new": new})
    for source, target in MERGES:
        top = bind.execute(sa.text(f"SELECT coalesce(max(position), 0) FROM {TABLE} WHERE sto_code = :c"), {"c": target}).scalar_one()
        rows = bind.execute(sa.text(f"SELECT id FROM {TABLE} WHERE sto_code = :c ORDER BY position"), {"c": source}).scalars().all()
        for offset, row_id in enumerate(rows, start=1):  # по строке: новые позиции > max цели, UNIQUE не задевается
            bind.execute(sa.text(f"UPDATE {TABLE} SET sto_code = :t, position = :p WHERE id = :id"),
                         {"t": target, "p": top + offset, "id": row_id})


def downgrade() -> None:
    bind = op.get_bind()
    clash = [old for old in MOVES if _count(bind, old)]
    if clash:
        raise RuntimeError(f"0237: у кодов СТО-001 {', '.join(clash)} уже есть рисунки — откат переноса их бы слил")
    for old, new in MOVES.items():
        bind.execute(sa.text(f"UPDATE {TABLE} SET sto_code = :old WHERE sto_code = :new"), {"old": old, "new": new})
