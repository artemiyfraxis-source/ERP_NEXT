"""План ОТК: только проверки готового изделия, каждая под своим видом, приборы без «Визуально» (REG-1217-05)."""

from app.modules.production.qc_checklist import ChecklistFacts, build_checklist, checklist_points, instruments

PULL = ("КОНТРОЛЬ МЕХАНИЧЕСКОЙ ПРОЧНОСТИ: Провести испытание тестового образца на разрыв (Pull-test) на разрывной "
        "машине. Зафиксировать значение разрушающего усилия.")
PERIODIC = ("В процессе выполнения партии производить периодический межоперационный контроль геометрии обжатия "
            "(каждые 50–100 шт.). IPC/WHMA-A-620F (Раздел 5)")
SAMPLE = "Провести выборочный контроль длины и качества реза в партии. IPC/WHMA-A-620F (Раздел 3)"
SAMPLE_BATCH = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: выборочный контроль внешнего вида в процессе изготовления партии."
TEST_LENGTH = "ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить длину тестовых образцов металлической линейкой."
CRIMP = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ (IPC/WHMA-A-620F): Оценить качество обжатия под увеличением. IPC/WHMA-A-620F (Раздел 5)"
LATCH = "КОНТРОЛЬ ФИКСАЦИИ (защёлкнул — потяни): Произвести легкое потягивание за провод. Терминал не должен извлекаться."
HEIGHT = "ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ ГЕОМЕТРИИ: Измерить микрометром высоту опрессовки по жиле."
WELD = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: сварная точка монолитная, без расслоений и трещин; проволочки не выступают."
TWIST = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: осмотреть скрутку, жилы не торчат; размер 3 мм не превышен."
TAPE = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: лента закрывает участок на 5 мм."


def _item(text, tolerance="", operation="1. Операция"):
    return {"operation": operation, "text": text, "tolerance": tolerance}


def _rows(**kwargs):
    facts = ChecklistFacts(**kwargs)
    return {row.kind: row for row in build_checklist(facts)}, checklist_points(facts)


def test_executor_in_process_and_sample_tests_do_not_reach_the_otk_plan():
    checks = [
        {"kind": "visual", "tools": ["Лупа 4×", "Визуально", "Лупа 10×", "Лупа"],
         "items": [_item(CRIMP), _item(PULL, "68,5 Н"), _item(PERIODIC), _item(SAMPLE_BATCH), _item(LATCH)]},
        {"kind": "dimensions", "tools": ["Линейка"],
         "items": [_item(TEST_LENGTH), _item(SAMPLE), _item(HEIGHT, "1,14 - 1,24 мм")]},
    ]
    rows, points = _rows(checks=checks)
    assert rows["visual"].criterion == "; ".join([CRIMP, LATCH])
    assert rows["dimensions"].criterion == f"{HEIGHT} 1,14 - 1,24 мм"
    assert points.executor == [PULL + " 68,5 Н", PERIODIC, SAMPLE_BATCH, TEST_LENGTH, SAMPLE]


def test_tools_are_instruments_only_with_the_strongest_magnifier():
    assert instruments(["Лупа 4×", "Визуально", "Лупа 10×", "Лупа", "Лупа 10×"]) == ["Лупа 10×"]
    assert instruments(["Визуально"]) == []
    assert instruments(["Лупа", "Штангенциркуль"]) == ["Лупа", "Штангенциркуль"]
    rows, _ = _rows(checks=[{"kind": "visual", "tools": ["Лупа 4×", "Визуально", "Лупа 10×", "Лупа"],
                             "items": [_item(CRIMP)]}])
    assert rows["visual"].tools == "Лупа 10×"
    rows, _ = _rows(checks=[{"kind": "visual", "tools": ["Визуально"], "items": [_item(CRIMP)]}])
    assert rows["visual"].tools == "—"


def test_visual_steps_are_filed_by_their_control_label_not_by_a_dimension_word():
    checks = [
        {"kind": "visual", "tools": ["Лупа 10×"], "items": [_item(CRIMP)]},
        {"kind": "dimensions", "tools": ["Линейка"],
         "items": [_item(WELD, "до 2 мм"), _item(TWIST), _item(TAPE, "5 мм"), _item(HEIGHT, "1,14 - 1,24 мм")]},
    ]
    rows, _ = _rows(checks=checks)
    assert rows["visual"].criterion.count("ВИЗУАЛЬНЫЙ КОНТРОЛЬ") == 4
    assert rows["dimensions"].criterion == f"{HEIGHT} 1,14 - 1,24 мм"


def test_visual_steps_without_a_visual_plan_still_get_a_visual_row():
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": ["Линейка"], "items": [_item(WELD, "до 2 мм")]}],
                    length_mm=250)
    assert rows["visual"].criterion.startswith("ВИЗУАЛЬНЫЙ КОНТРОЛЬ: сварная точка")
    assert rows["dimensions"].criterion == "длина 250 мм, допуск по КД"


def test_steps_without_a_label_stay_where_the_plan_put_them():
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": [], "items": [_item("Длина жгута", "±5 мм")]}])
    assert rows["dimensions"].criterion == "Длина жгута ±5 мм"


def test_marking_criterion_names_the_inscription():
    rows, _ = _rows(marks=({"operation": "5.", "text": "I3"},))
    assert rows["marking"].criterion == "надпись «I3» по ЭТК, читается"
    assert rows["marking"].tools == "—"
