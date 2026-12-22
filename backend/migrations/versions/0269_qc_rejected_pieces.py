"""ОТК: журнал забракованных при приёмке коробки изделий и проверка решения по браку (план «ОТК: возврат доработки по
коробке», шаг T1, 22.12.2026).

Брак коробки до сих пор жил одним числом (`production_qc_inspections.rejected`) и решением на всю проверку: какие
изделия забракованы, было видно только по статусу «Брак» и коробке изделия, а «Доработка» на доске считалась
списанием. Теперь у каждого забракованного изделия своя строка в `production_qc_rejected_pieces`
(`app/modules/production/qc_pieces.py`):
- первичный ключ (inspection_id, serial_id), обе ссылки RESTRICT; `rework_box_id` — коробка повторной сдачи (шаг T2);
- `outcome` пуст (строка открыта) или одно из scrapped / accepted / conceded / rejected_again;
- закрыта ⇔ есть `closed_at`; закрыта — `closed_by` не пустой; accepted / rejected_again — только с коробкой R;
  коробка R — только после `released_at`;
- открытая строка у изделия одна (частичный UNIQUE по serial_id WHERE outcome IS NULL).

И `ck_production_qc_decision_disposition`: решение по браку коробки — одно из трёх слов (`DefectDisposition`). Строки,
которые ему не отвечают, миграция считает до изменения и отказывает с их списком, ничего не меняя.

Перенос (только строки журнала — статус ни одного изделия, коробки или задания не меняется): на каждую проверку с
`rejected > 0` — строки изделий, которые в коробке этой проверки стоят «Брак»; решение «Списание» → `scrapped`
(закрыта решением: его время и автор), остальные открыты. Печатает сверку: проверок с браком, строк создано, по
исходам. Число изделий «Брак» в коробке ≠ `rejected` — невозможное состояние: миграция печатает такие проверки и
отказывает, а не угадывает. «Брак» в коробке без проверки с браком в журнал не попадает — печатается числом.
На 22.12.2026 у production 0 проверок с браком: перенос там пустой.

DESTRUCTIVE = False. Откат снимает проверку и таблицу; отказывает, если в журнале есть то, чего перенос не
восстановит (закрытая строка не под решением «Списание», коробка R или `released_at`).
"""

import logging

from alembic import op
import sqlalchemy as sa

revision = "0269_qc_rejected_pieces"
down_revision = "0268_request_checks"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "production_qc_rejected_pieces"
DISPOSITIONS = ("Доработка", "Списание", "Использовать как есть")
OUTCOMES = ("scrapped", "accepted", "conceded", "rejected_again")
DEFECT = "Брак"
SCRAP = "Списание"
DECISION_CHECK = "ck_production_qc_decision_disposition"
CHECKS = {
    "ck_production_qc_rejected_piece_outcome": "outcome IS NULL OR outcome IN ({})".format(
        ", ".join(f"'{value}'" for value in OUTCOMES)),
    "ck_production_qc_rejected_piece_closed": "(outcome IS NULL) = (closed_at IS NULL)",
    "ck_production_qc_rejected_piece_closed_by": (
        "(outcome IS NULL AND closed_by IS NULL) OR "
        "(outcome IS NOT NULL AND closed_by IS NOT NULL AND length(trim(closed_by)) > 0)"),
    "ck_production_qc_rejected_piece_rework_box": (
        "outcome IS NULL OR outcome NOT IN ('accepted', 'rejected_again') OR rework_box_id IS NOT NULL"),
    "ck_production_qc_rejected_piece_released": "rework_box_id IS NULL OR released_at IS NOT NULL",
}


def _scalar(bind, sql: str, **params) -> int:
    return int(bind.execute(sa.text(sql), params).scalar() or 0)


def _decision_check(bind) -> None:
    allowed = ", ".join(f"'{value}'" for value in DISPOSITIONS)
    bad = bind.execute(sa.text(
        f"SELECT disposition, count(*) FROM production_qc_decisions WHERE disposition NOT IN ({allowed}) "
        "GROUP BY disposition ORDER BY disposition")).all()
    if bad:
        listed = ", ".join(f"«{value}»: {count}" for value, count in bad)
        raise RuntimeError(f"0269: решения по браку ОТК с недопустимым словом ({listed}) — допустимы "
                           f"{', '.join(DISPOSITIONS)}; ничего не изменено, исправьте строки и повторите")
    with op.batch_alter_table("production_qc_decisions") as batch:
        batch.create_check_constraint(DECISION_CHECK, f"disposition IN ({allowed})")


def _reconcile(bind) -> tuple[int, int]:
    """Проверки с браком и изделия «Брак» в их коробках; несходящееся — отказ до любых записей."""
    rows = bind.execute(sa.text(
        "SELECT i.id, i.defect_number, i.rejected, "
        f"(SELECT count(*) FROM production_serials s WHERE s.current_box_id = i.box_id AND s.status = '{DEFECT}') "
        "FROM production_qc_inspections i WHERE i.rejected > 0 ORDER BY i.inspected_at, i.id")).all()
    mismatches = [(number or str(inspection_id), rejected, found)
                  for inspection_id, number, rejected, found in rows if int(found) != int(rejected)]
    expected = sum(int(rejected) for _id, _number, rejected, _found in rows)
    orphans = _scalar(bind, (
        f"SELECT count(*) FROM production_serials s WHERE s.status = '{DEFECT}' AND s.current_box_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM production_qc_inspections i WHERE i.box_id = s.current_box_id "
        "AND i.rejected > 0)"))
    logger.info("0269 сверка: проверок с браком %s, штук брака по проверкам %s, несходится %s; «Брак» в коробке без "
                "проверки с браком (в журнал не идёт) %s", len(rows), expected, len(mismatches), orphans)
    for number, rejected, found in mismatches:
        logger.info("0269 несходится: %s — брак %s шт, изделий «Брак» в коробке %s", number, rejected, found)
    anonymous = _scalar(bind, (
        "SELECT count(*) FROM production_qc_decisions d JOIN production_qc_inspections i ON i.id = d.inspection_id "
        f"WHERE i.rejected > 0 AND d.disposition = '{SCRAP}' AND length(trim(d.decided_by)) = 0"))
    if anonymous:
        raise RuntimeError(f"0269: {anonymous} решений «Списание» по браку коробки без автора — строке журнала нужен "
                           "тот, кто списал; ничего не изменено")
    if mismatches:
        raise RuntimeError(
            f"0269: у {len(mismatches)} проверок ОТК число изделий «Брак» в коробке не равно браку проверки "
            f"({', '.join(f'{number}: {rejected} ≠ {found}' for number, rejected, found in mismatches[:20])}) — "
            "миграция не угадывает, какие изделия забракованы; ничего не изменено")
    return len(rows), expected


def upgrade() -> None:
    bind = op.get_bind()
    serials_before = _scalar(bind, "SELECT count(*) FROM production_serials")
    inspections, expected = _reconcile(bind)
    _decision_check(bind)
    op.create_table(
        TABLE,
        sa.Column("inspection_id", sa.Uuid(), sa.ForeignKey("production_qc_inspections.id", ondelete="RESTRICT"),
                  primary_key=True),
        sa.Column("serial_id", sa.Uuid(), sa.ForeignKey("production_serials.id", ondelete="RESTRICT"),
                  primary_key=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rework_box_id", sa.Uuid(), sa.ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", sa.String(255), nullable=True),
        *(sa.CheckConstraint(rule, name=name) for name, rule in CHECKS.items()),
    )
    op.create_index("ux_production_qc_rejected_piece_open", TABLE, ["serial_id"], unique=True,
                    sqlite_where=sa.text("outcome IS NULL"), postgresql_where=sa.text("outcome IS NULL"))
    op.create_index("ix_production_qc_rejected_piece_serial", TABLE, ["serial_id"])
    op.create_index("ix_production_qc_rejected_pieces_rework_box_id", TABLE, ["rework_box_id"])
    bind.execute(sa.text(
        f"INSERT INTO {TABLE} (inspection_id, serial_id, outcome, closed_at, closed_by) "
        f"SELECT i.id, s.id, CASE WHEN d.disposition = '{SCRAP}' THEN 'scrapped' END, "
        f"CASE WHEN d.disposition = '{SCRAP}' THEN d.decided_at END, "
        f"CASE WHEN d.disposition = '{SCRAP}' THEN d.decided_by END "
        "FROM production_qc_inspections i "
        f"JOIN production_serials s ON s.current_box_id = i.box_id AND s.status = '{DEFECT}' "
        "LEFT JOIN production_qc_decisions d ON d.inspection_id = i.id "
        "WHERE i.rejected > 0"))
    created = _scalar(bind, f"SELECT count(*) FROM {TABLE}")
    by_outcome = bind.execute(sa.text(
        f"SELECT coalesce(outcome, 'открыта'), count(*) FROM {TABLE} GROUP BY outcome ORDER BY 1")).all()
    serials_after = _scalar(bind, "SELECT count(*) FROM production_serials")
    logger.info("0269 %s: проверок с браком %s, строк создано %s (ожидалось %s): %s; изделий до %s, после %s",
                TABLE, inspections, created, expected,
                ", ".join(f"{outcome} {count}" for outcome, count in by_outcome) or "—", serials_before, serials_after)
    if created != expected or serials_before != serials_after:
        raise RuntimeError(f"0269: строк журнала {created} при браке {expected}, изделий {serials_before} → "
                           f"{serials_after}")


def downgrade() -> None:
    bind = op.get_bind()
    kept = _scalar(bind, (
        f"SELECT count(*) FROM {TABLE} p LEFT JOIN production_qc_decisions d ON d.inspection_id = p.inspection_id "
        "WHERE p.rework_box_id IS NOT NULL OR p.released_at IS NOT NULL OR "
        f"(p.outcome IS NOT NULL AND (p.outcome <> 'scrapped' OR d.disposition IS NULL OR d.disposition <> '{SCRAP}'))"))
    if kept:
        raise RuntimeError(f"0269 откат: {kept} строк журнала брака коробки несут то, чего перенос не восстановит "
                           "(списанный остаток доработки, повторная сдача) — откат отменён")
    op.drop_index("ix_production_qc_rejected_pieces_rework_box_id", table_name=TABLE)
    op.drop_index("ix_production_qc_rejected_piece_serial", table_name=TABLE)
    op.drop_index("ux_production_qc_rejected_piece_open", table_name=TABLE)
    op.drop_table(TABLE)
    with op.batch_alter_table("production_qc_decisions") as batch:
        batch.drop_constraint(DECISION_CHECK, type_="check")
