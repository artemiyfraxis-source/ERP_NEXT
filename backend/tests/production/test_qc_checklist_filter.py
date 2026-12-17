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


def test_a_dimension_step_found_in_the_visual_plan_is_not_lost():
    step = _item("ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: измерить диаметр опрессовки")
    rows, _ = _rows(checks=[{"kind": "visual", "tools": ["Лупа 10×"], "items": [step, _item(CRIMP)]}])
    assert rows["dimensions"].criterion == step["text"]
    assert rows["visual"].criterion == CRIMP


def test_a_dimensions_plan_whose_steps_all_moved_to_visual_makes_no_row_without_a_norm():
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": ["Линейка"], "items": [_item(WELD)]}])
    assert "dimensions" not in rows
    assert rows["visual"].criterion == WELD


def test_otk_own_electrical_and_acceptance_checks_are_never_executor_control():
    checks = [
        {"kind": "continuity", "tools": [], "items": [_item("Прозвонка выборочно 1 из 10 силами ОТК"),
                                                      _item("Измерить сопротивление изоляции периодически, по СТО"),
                                                      _item("Прозвонка в процессе изготовления партии")]},
        {"kind": "visual", "tools": [], "items": [_item("ВИЗУАЛЬНЫЙ КОНТРОЛЬ: выборочный контроль ОТК на приёмке в партии")]},
    ]
    rows, points = _rows(checks=checks)
    assert points.executor == []
    assert "силами ОТК" in rows["continuity"].criterion and "периодически" in rows["insulation"].criterion
    assert "на приёмке" in rows["visual"].criterion


def test_pull_test_goes_to_the_executor_only_for_samples_or_setup():
    on_item = "КОНТРОЛЬ МЕХАНИЧЕСКОЙ ПРОЧНОСТИ: Pull-test готового изделия на разрыв."
    setup = "КОНТРОЛЬ МЕХАНИЧЕСКОЙ ПРОЧНОСТИ: при наладке выполнить Pull-test пробного соединения."
    rows, points = _rows(checks=[{"kind": "visual", "tools": [], "items": [_item(on_item), _item(setup), _item(PULL)]}])
    assert rows["visual"].criterion == on_item
    assert points.executor == [setup, PULL]


def test_a_long_text_before_the_colon_is_not_a_control_label():
    text = "Измерить штангенциркулем и осмотреть визуально: высота 1,2 мм"
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": ["Штангенциркуль"], "items": [_item(text, "1,2 мм")]}])
    assert rows["dimensions"].criterion == text
    assert "visual" not in rows


def test_open_attempt_does_not_repeat_stored_points_in_executor_control():
    facts = ChecklistFacts(checks=[{"kind": "visual", "tools": [], "items": [_item(PULL)]}])
    assert checklist_points(facts).executor == [PULL]
    assert checklist_points(facts, stored=[f"{CRIMP}; {PULL}"]).executor == []


def test_instruments_in_every_row_are_cleaned_and_magnifiers_recognised():
    assert instruments(["Лупа 10х", "Лупа 4×", "Лупа 10× (ЛИ-3)", "Визуально"]) == ["Лупа 10х"]
    assert instruments(["Лупа", "Визуально"]) == ["Лупа"]
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": ["Визуально", "Линейка", "Линейка"],
                             "items": [_item(HEIGHT, "1,14 - 1,24 мм")]}])
    assert rows["dimensions"].tools == "Линейка"


def test_a_dimensions_plan_with_no_steps_at_all_still_says_no_norm():
    rows, _ = _rows(checks=[{"kind": "dimensions", "tools": ["Линейка"], "items": []}])
    assert rows["dimensions"].criterion == "норма не установлена"


def test_setup_alone_does_not_send_a_finished_item_measurement_to_the_executor():
    step = "ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить высоту обжима после наладки пресса."
    sample = "После наладки пресса измерить высоту обжима пробного образца."
    rows, points = _rows(checks=[{"kind": "dimensions", "tools": [],
                                  "items": [_item(step, "1,14 - 1,24 мм"), _item(sample, "1,14 - 1,24 мм")]}])
    assert rows["dimensions"].criterion == f"{step} 1,14 - 1,24 мм"
    assert points.executor == [f"{sample} 1,14 - 1,24 мм"]


def test_only_the_word_otk_counts_as_naming_otk():
    own = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: выборочный контроль в партии, отклонение не допускается"
    rows, points = _rows(checks=[{"kind": "visual", "tools": [], "items": [_item(own)]}])
    assert points.executor == [own] and "visual" in rows
    with_otk = "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: выборочный контроль в партии силами ОТК"
    rows, points = _rows(checks=[{"kind": "visual", "tools": [], "items": [_item(with_otk)]}])
    assert points.executor == [] and rows["visual"].criterion == with_otk
