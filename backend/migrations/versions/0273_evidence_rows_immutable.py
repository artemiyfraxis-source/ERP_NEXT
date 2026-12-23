"""Журнал действий и записи, на которых стоят паспорта, неизменны в самой базе, а не только в коде (23.12.2026).

Раньше эти строки «только дополнялись», потому что так написан код. Теперь изменение и удаление отклоняет триггер — кто бы их ни
послал: код ERP, команда, следующая миграция или psql.

Построчный триггер TRUNCATE не видит, поэтому в PostgreSQL у каждой из этих таблиц есть ещё один, на всю команду, с тем же отказом,
что и на удаление. Он срабатывает и на пустой таблице, и когда до неё доходит CASCADE от родителя. В SQLite TRUNCATE нет, а DELETE
без WHERE при триггере идёт по строкам.

Строка не меняется и не удаляется, исключений нет:
- `audit_events`; `production_vswr_measurements`, `production_vswr_files`, `production_vswr_traces`; `production_qc_inspections`;
  `production_vna_artifacts`; `identity_document_acks`; `identity_leave_signatures`;
- `production_plan_baselines`, `production_passport_documents`, `production_batch_passport_documents`: изменение запрещали уже 0118,
  0226 и 0236, здесь добавлен запрет удаления.

Доказательство — не вся строка:
- `production_qc_decisions`: не меняются `id` и `inspection_id`, удалить нельзя. Решение, кто, когда и акт меняют «Исправить решение»
  и «Списать остаток доработки» — прежнее остаётся в журнале действий;
- `warehouse_scan_agent_installs`: использованную запись не удалить и не сделать снова неиспользованной; её `id` меняет привязка
  ключа к ПК.

История, которая уходит вместе с проектом, заданием или тестом: `production_plan_events`, `production_work_time_log`,
`production_plan_baseline_lines` (изменение запрещают 0101, 0105 и 0118). Удалить можно только в транзакции, где названа причина:
`SET LOCAL erp.allow_purge = '<причина>'`; с концом транзакции исключение кончается, изменение оно не открывает. В коде ERP причину
называет одна функция — `app.shared.persistence.purge_allowed`. В SQLite настроек сессии нет, там причину отдаёт функция соединения
`erp_allow_purge()`; соединение без неё удалить не может. Сам триггер ничего не записывает: кто и что убрал, пишет в журнал команда.

Чего триггеры не держат: команд, меняющих саму таблицу (DROP TABLE, DROP COLUMN, смена типа), и суперпользователя. Он выключает все
эти триггеры одной командой `SET session_replication_role = replica`, без ALTER TABLE, а API и worker подключаются именно им
(deploy/docker-compose.yml). Поэтому это защита от ошибки — в коде, в команде, в psql, — а не от кода, который работает с правами API;
отдельная роль без прав суперпользователя — следующий шаг.

Миграция, которой нужно дописать колонку в эти строки, снимает триггер и возвращает тем же текстом (образец — 0271). Пересборка
таблицы в SQLite (batch_alter_table) её триггеры теряет: такая миграция создаёт их заново. Тексты триггеров — только здесь;
`tests/evidence_guards.py` ставит их же на схемы, построенные из моделей. Другое правило — новая миграция, не правка этой.

DESTRUCTIVE = False: добавляются только триггеры, строки не меняются. Откат снимает ровно их и функцию отказа; прежние запреты
изменения (0101, 0105, 0118, 0226, 0236) остаются.
"""

from __future__ import annotations

from collections.abc import Iterator

from alembic import op

revision = "0273_evidence_rows_immutable"
down_revision = "0271_issued_local_stamps"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

REFUSE = "evidence_row_refuse"
KEPT = "не меняется и не удаляется (0273)"

# Изменение и удаление — отказ всегда. «Удаление» здесь и ниже — DELETE и TRUNCATE.
FROZEN = {
    "audit_events": f"Журнал действий только дополняется: запись {KEPT}",
    "production_vswr_measurements": f"Замер КСВН {KEPT}: новый замер — новая попытка изделия",
    "production_vswr_files": f"Файл замера КСВН {KEPT}",
    "production_vswr_traces": f"Кривая замера КСВН {KEPT}",
    "production_qc_inspections": f"Приёмка коробки ОТК {KEPT}",
    "production_vna_artifacts": f"Файл сеанса ВАЦ {KEPT}",
    "identity_document_acks": f"Подпись «Ознакомлен» {KEPT}",
    "identity_leave_signatures": f"Подпись на заявлении {KEPT}",
}
# Удаление — отказ всегда (изменение запрещено раньше).
NOT_DELETED = {
    "production_plan_baselines": "Базовый план не удаляется (0273)",
    "production_passport_documents": "Выданный паспорт качества не удаляется (0273)",
    "production_batch_passport_documents": "Выданный паспорт на партию не удаляется (0273)",
}
# Удаление — отказ, пока транзакция не назвала причину (изменение запрещено раньше).
PURGED = {
    "production_plan_events": "Журнал проекта удаляет только команда ERP: с проектом или откатом (0273)",
    "production_work_time_log": "Журнал рабочего времени удаляет только команда ERP: откатом теста (0273)",
    "production_plan_baseline_lines": "Строки базового плана уходят только вместе с заданием, командой ERP (0273)",
}
DECISIONS, INSTALLS = "production_qc_decisions", "warehouse_scan_agent_installs"


def _row_guards(dialect: str) -> Iterator[tuple[str, str, str | None, str]]:
    """(таблица, событие, когда отказ — None: всегда, текст отказа)."""
    postgres = dialect == "postgresql"
    differs = "IS DISTINCT FROM" if postgres else "IS NOT"
    reason = "current_setting('erp.allow_purge', true)" if postgres else "erp_allow_purge()"
    for table, message in FROZEN.items():
        yield table, "UPDATE", None, message
        yield table, "DELETE", None, message
    for table, message in NOT_DELETED.items():
        yield table, "DELETE", None, message
    for table, message in PURGED.items():
        yield table, "DELETE", f"trim(COALESCE({reason}, '')) = ''", message
    yield (DECISIONS, "UPDATE", f"NEW.id {differs} OLD.id OR NEW.inspection_id {differs} OLD.inspection_id",
           "Решение по браку ОТК остаётся у своей приёмки (0273)")
    yield DECISIONS, "DELETE", None, "Решение по браку ОТК не удаляется: его исправляют (0273)"
    yield (INSTALLS, "UPDATE", f"OLD.used_at IS NOT NULL AND (NEW.used_at {differs} OLD.used_at "
                               f"OR NEW.used_by_machine {differs} OLD.used_by_machine)",
           "Использованная установка агента не становится неиспользованной (0273)")
    yield INSTALLS, "DELETE", "OLD.used_at IS NOT NULL", "Использованная установка агента не удаляется (0273)"


def _guards(dialect: str) -> Iterator[tuple[str, str, str | None, str]]:
    """Построчные отказы и — в PostgreSQL — отказ в TRUNCATE рядом с каждым отказом в DELETE."""
    for table, event, condition, message in _row_guards(dialect):
        yield table, event, condition, message
        if event == "DELETE" and dialect == "postgresql":
            # Строк команда не показывает: условие остаётся только там, где оно — названная причина.
            yield table, "TRUNCATE", condition if table in PURGED else None, message


def _name(table: str, event: str) -> str:
    return f"{table}_no_{event.lower()}"


def _text(dialect: str, table: str, event: str, condition: str | None, message: str) -> str:
    head = f"CREATE TRIGGER {_name(table, event)} BEFORE {event} ON {table}"
    when = f" WHEN ({condition})" if condition else ""
    if dialect == "postgresql":
        level = "STATEMENT" if event == "TRUNCATE" else "ROW"
        return f"{head} FOR EACH {level}{when} EXECUTE FUNCTION {REFUSE}('{message}')"
    return f"{head}{when} BEGIN SELECT RAISE(ABORT, '{message}'); END"


# PostgreSQL: одна функция на все триггеры, текст отказа — её аргумент.
FUNCTION = (f"CREATE OR REPLACE FUNCTION {REFUSE}() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RAISE EXCEPTION USING MESSAGE = TG_ARGV[0]; END; $$")


def statements(dialect: str, table: str | None = None) -> list[str]:
    """Тексты защиты для этой базы: всех таблиц или одной (`table`); у незащищённой таблицы — пусто."""
    texts = [_text(dialect, *guard) for guard in _guards(dialect) if table in (None, guard[0])]
    return [FUNCTION, *texts] if texts and dialect == "postgresql" else texts


def removals(dialect: str, table: str | None = None) -> list[str]:
    """Тексты, снимающие ту же защиту: со всех таблиц или с одной."""
    return [f"DROP TRIGGER IF EXISTS {_name(guarded, event)}" + (f" ON {guarded}" if dialect == "postgresql" else "")
            for guarded, event, *_ in _guards(dialect) if table in (None, guarded)]


def upgrade() -> None:
    bind = op.get_bind()
    for statement in statements(bind.dialect.name):
        bind.exec_driver_sql(statement)


def downgrade() -> None:
    bind = op.get_bind()
    for statement in removals(bind.dialect.name):
        bind.exec_driver_sql(statement)
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql(f"DROP FUNCTION IF EXISTS {REFUSE}()")
