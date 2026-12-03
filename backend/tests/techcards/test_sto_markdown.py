"""СТО ФРАК-001-2026 в docs/quality — выгрузка backend/data/sto-frak-001-2026.json, без расхождений."""

from app.modules.techcards.td_sto import sto, sto_row_codes
from app.modules.techcards.td_sto_markdown import DOC_FILE, sto_markdown


def test_docs_file_is_the_current_export_of_the_sto_data():
    assert DOC_FILE.read_bytes().decode("utf-8") == sto_markdown(), (
        "docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md отстал от JSON — "
        "выполните `python -m app.modules.techcards.td_sto_markdown` в backend")


def test_export_has_every_defect_row_once_and_the_change_sheet():
    text = sto_markdown()
    defects = text.split("## 4 Типовые дефекты", 1)[1].split("## 5 ", 1)[0]
    for code in sto_row_codes():
        assert defects.count(f"| {code} |") == 1, code
    assert text.startswith(f"# {sto()['designation']}\n")
    assert "## Лист регистрации изменений" in text and "## Содержание изменений" in text
    assert "## 5 Порядок действий при выявлении дефекта" in text
    # Ред. 4 по ГОСТ Р 1.5: предисловие, сокращения, библиография; подразделы 4.4.x — без своей строки норм.
    for heading in ("## Предисловие", "### 3.1 Сокращения", "### 4.13 Электроконтроль", "## Приложение А (справочное) Библиография"):
        assert f"\n{heading}" in text, heading
    assert text.count("**Нормативные требования:**") == 13
    assert f"Редакция {sto()['revision']} от " in text
