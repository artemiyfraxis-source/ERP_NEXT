"""СТО ФРАК-001-2026 в docs/quality — выгрузка backend/data/sto-frak-001-2026.json, без расхождений."""

from app.modules.techcards.td_sto import STO_003, sto, sto_row_codes
from app.modules.techcards.td_sto_markdown import DOC_FILE, DOC_FILE_003, sto_markdown


def test_docs_file_is_the_current_export_of_the_sto_data():
    assert DOC_FILE.read_bytes().decode("utf-8") == sto_markdown(), (
        "docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md отстал от JSON — "
        "выполните `python -m app.modules.techcards.td_sto_markdown` в backend")


def test_export_has_every_defect_row_once_and_the_change_sheet():
    text = sto_markdown()
    defects = text.split("## 4 Типовые дефекты", 1)[1].split("## 5 ", 1)[0]
    codes_001 = {code for code in sto_row_codes() if code.startswith("4.")}
    assert codes_001
    for code in codes_001:
        assert defects.count(f"| {code} |") == 1, code
    assert text.startswith(f"# {sto()['designation']}\n")
    assert "## Лист регистрации изменений" in text and "## Содержание изменений" in text
    assert "## 5 Порядок действий при выявлении дефекта" in text
    # Ред. 4 по ГОСТ Р 1.5: предисловие, сокращения, библиография; подразделы 4.4.x — без своей строки норм.
    for heading in ("## Предисловие", "### 3.1 Сокращения", "### 4.13 Электроконтроль", "## Приложение А (справочное) Библиография"):
        assert f"\n{heading}" in text, heading
    assert text.count("**Нормативные требования:**") == 13
    assert f"Редакция {sto()['revision']} от " in text


def test_003_docs_file_is_the_current_export_and_has_every_row_once():
    data = sto(STO_003)
    assert DOC_FILE_003.read_bytes().decode("utf-8") == sto_markdown(data), (
        "docs/quality/СТО-ФРАК-003-2026-коаксиальные-сборки.md отстал от JSON — "
        "выполните `python -m app.modules.techcards.td_sto_markdown` в backend")
    text = sto_markdown(data)
    assert text.startswith("# СТО ФРАК-003-2026\n") and f"Редакция {data['revision']}" in text and "## 5 Типовые дефекты" in text
    body = text.split("## 5 Типовые дефекты", 1)[1]
    for code in (code for code in sto_row_codes() if code.startswith("5.")):
        assert body.count(f"| {code} |") == 1, code
    assert "5.8 Электрические параметры" in text


def test_003_export_tolerates_the_full_shape_with_general_requirements_and_nonconformity():
    data = {**sto(STO_003), "date": "", "actions": [], "foreword": ["1 РАЗРАБОТАН."],
            "intro": {**sto(STO_003)["intro"], "classes": [], "general": ["4.1 Приоритет КД."], "nonconformity": ["6.1 Порядок — по СТО-001."],
                      "abbreviations": [{"abbr": "Оплётка", "meaning": "Внешний проводник"}]}}
    text = sto_markdown(data)
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings[:2] == ["## Предисловие", "## 1 Область применения"]
    assert "## 3 Термины и определения" in headings and "## 4 Общие требования" in headings
    assert headings.index("## 4 Общие требования") < next(i for i, h in enumerate(headings) if h.startswith("## 5 ")) < headings.index(
        "## 6 Порядок действий при выявлении несоответствия")
    assert "Редакция 1." in text


def test_decisions_of_08_12_critical_rows_attenuation_rule_and_change_1_of_003():
    """Решения 08.12.2026: 4.7.2 и 4.11.1 — «Критический» (как в ред. 4); правило «вся продукция после последнего
    положительного контроля» — и для затухания 5.8.2; изм. 1 к СТО-003 — в содержании изменений текущей редакции."""
    classes = {row["code"]: row["class"] for section in sto()["sections"] for row in section.get("rows") or []}
    assert (classes["4.7.2"], classes["4.11.1"]) == ("Критический", "Критический")
    rule_001 = next(item for item in sto()["actions"] if item.startswith("5.6 "))
    assert "5.8.1, 5.8.2" in rule_001 and "4.8.16" not in rule_001
    data = sto(STO_003)
    rule_003 = next(item for item in data["intro"]["nonconformity"] if item.startswith("6.2 "))
    assert "(5.8.1)" in rule_003 and "(5.8.2)" in rule_003
    text = sto_markdown(data)
    current = text.split("## Содержание изменений", 1)[1]
    assert "| Изм. 1 | 6.2 |" in current and "История изменений" not in text
