from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import uuid4

import pytest

import app.main  # noqa: F401 — every module's tables: a test may be the first of its worker to import a part of them
from app.modules.production.domain import ProductionValidationError
from app.modules.production.quality import InspectBoxCommand, RegisterInstrumentCommand, inspect_box, register_instrument
from app.modules.production.traceability import InstrumentStatus, ProductionBox, SerialStatus, format_box_number
from app.modules.production.vswr import (
    TRACE_LIMIT,
    decide_by_rule,
    vna_uncertainty,
    RecordVswrCommand,
    VswrVerdict,
    downsample,
    latest_vswr,
    list_vswr_for_serial,
    list_vswr_for_task,
    record_vswr,
    vswr_file,
)
from tests.production.test_materials_finished_goods import stage_three_setup

# These legacy-path tests explicitly require one end; two-end acceptance is in test_vswr_traces.
NORM = {"status": "ok", "reason": "", "vswrMax": 1.35, "bandMhz": [1000, 3000], "source": "ЭТК 591K.3.КБ1", "requiredEnds": ["A"]}
UNDEFINED = {"status": "undefined", "reason": "Паспортной нормы для этого класса нет", "vswrMax": None, "requiredEnds": ["A"]}


def _csv(points: list[tuple[float, float]]) -> bytes:
    """Выгрузка ВАЦ: частота, МГц; КСВ с десятичной запятой."""
    lines = ["Частота, МГц;КСВН"] + [f"{mhz:g};{vswr:.4f}".replace(".", ",") for mhz, vswr in points]
    return "\n".join(lines).encode("utf-8")


@pytest.fixture
def setup(monkeypatch):
    # Схема этих тестов — без ВЧ-карточек СИ: роль «не задана», ВАЦ узнаётся по программе ВАЦ (`vswr.is_vna`).
    monkeypatch.setattr("app.modules.production.vswr.rf_role", lambda _uow, _instrument_id: "unknown")
    engine, _sessions, factory, master, operator, task, _line_id, now = stage_three_setup(fulfillment=False)
    instrument = register_instrument(RegisterInstrumentCommand(
        # ВАЦ — по программе ВАЦ (`vswr.is_vna`: роль ВЧ-карточки не задана), не по названию.
        inventory_number="ВАЦ-01", name="Arinst VNA-DL", instrument_type="ВАЦ", vna_app="Arinst VL",
        verification_number="ПВ-2026-17", verified_at=now - timedelta(days=30),
        verification_due=now + timedelta(days=335), actor=master, now=now,
    ), factory())
    yield factory, master, operator, task, instrument, now
    engine.dispose()


def _record(setup, position: int, points, *, norm=NORM, **extra):
    factory, master, _operator, task, instrument, now = setup
    values = dict(
        task_id=task.id, position=position, instrument_id=instrument.id, file_name=f"sn{position}.csv",
        content=_csv(points), norm=norm, actor=master, now=now,
        remeasure_reason="контролёр: момент затяжки не соответствует",   # 0258: a re-measure needs the reason (СТО ФРАК-002 п. 12.4.1)
    )
    values.update(extra)
    return record_vswr(RecordVswrCommand(**values), factory())


def test_verdict_is_automatic_against_the_etk_norm_within_its_band(setup):
    factory, master, _operator, task, instrument, now = setup
    good = _record(setup, 1, [(900, 2.5), (1000, 1.10), (2400, 1.30), (3000, 1.20), (4000, 3.0)])
    bad = _record(setup, 2, [(1000, 1.10), (1800, 1.42), (3000, 1.20)])

    assert good.verdict is VswrVerdict.PASS and not good.verdict_manual
    assert (good.band_from_mhz, good.band_to_mhz) == (Decimal("1000.000"), Decimal("3000.000"))
    # Пики 2,5 и 3,0 вне полосы 1000–3000 МГц не считаются.
    assert good.max_vswr == Decimal("1.3000") and good.max_vswr_mhz == Decimal("2400.000")
    assert good.norm_vswr_max == Decimal("1.3500") and good.norm == NORM
    assert good.serial_number == f"{task.number}-0001" and good.attempt == 1
    assert good.points == 5 and good.instrument_id == instrument.id
    assert bad.verdict is VswrVerdict.FAIL and bad.max_vswr == Decimal("1.4200")

    assert latest_vswr(good.serial_id, factory()) == good
    assert [item.serial_number for item in list_vswr_for_task(task.id, factory())] == [
        f"{task.number}-0001", f"{task.number}-0002",
    ]
    assert vswr_file(good.id, factory()) == ("sn1.csv", _csv([(900, 2.5), (1000, 1.10), (2400, 1.30), (3000, 1.20), (4000, 3.0)]))


def test_explicit_band_is_used_without_a_norm_band_and_empty_band_is_refused(setup):
    norm = {k: v for k, v in NORM.items() if k != "bandMhz"}
    measured = _record(setup, 1, [(1000, 1.1), (5000, 1.6), (6000, 1.2)], norm=norm, band_from_mhz=Decimal("4000"), band_to_mhz=Decimal("6000"))
    assert measured.max_vswr_mhz == Decimal("5000.000") and measured.verdict is VswrVerdict.FAIL
    with pytest.raises(ProductionValidationError, match="нет точек в полосе 7000–8000 МГц"):
        _record(setup, 1, [(1000, 1.1), (5000, 1.6)], norm=norm, band_from_mhz=Decimal("7000"), band_to_mhz=Decimal("8000"))
    with pytest.raises(ProductionValidationError, match="меньше конца"):
        _record(setup, 1, [(1000, 1.1), (5000, 1.6)], norm=norm, band_from_mhz=Decimal("3000"), band_to_mhz=Decimal("1000"))
    with pytest.raises(ProductionValidationError, match="полосу"):
        _record(setup, 1, [(1000, 1.1), (5000, 1.6)], norm={"status": "ok", "vswrMax": 1.3})


def test_partial_capture_keeps_the_required_band_and_cannot_pass(setup):
    norm = {**NORM, "source": "customer"}
    points = [(1500, 1.1), (2500, 1.2)]
    uploaded = _record(setup, 2, points, norm=norm)
    assert uploaded.verdict is VswrVerdict.FAIL and not uploaded.complete
    measured = _record(setup, 1, points, norm=norm, capture_settings={"s_parameter": "S11"}, capture_verified=True)
    assert measured.verdict is VswrVerdict.FAIL and not measured.complete
    assert (measured.band_from_mhz, measured.band_to_mhz) == (Decimal("1000"), Decimal("3000"))
    assert measured.norm["bandMhz"] == [1000, 3000]
    assert "не покрывает" in measured.file_meta["capture_warnings"][0]
    assert latest_vswr(measured.serial_id, setup[0]()).file_meta == measured.file_meta
    with pytest.raises(ProductionValidationError):
        _record(setup, 2, [(4000, 1.1), (5000, 1.2)], norm=norm,
                capture_settings={"s_parameter": "S11"}, capture_verified=True)


# The grid of the bench, МГц: 1 … 10 998,389, 11 007,388 … 18 000 — it has no point at 11 ГГц, where a TNC adapter ends.
SWEEP = [1 + 17999 / 2000 * i for i in range(2001)]
BAND_11 = {**NORM, "bandMhz": [1, 11000]}


def _inside(values):
    return [mhz for mhz in values if mhz <= 11000]


def _said(file_mhz, swept_mhz, *, cut=True, verified=True):
    """The settings the bench records: the sweep and — with a file kept to the band of the item (`vswr.ITEM_BAND`) — the file."""
    held = dict(band_mhz=[1.0, 11000.0], points=len(file_mhz), from_hz=file_mhz[0] * 1e6, to_hz=file_mhz[-1] * 1e6)
    return dict(capture_verified=verified, capture_settings=dict(
        start_hz=swept_mhz[0] * 1e6, stop_hz=swept_mhz[-1] * 1e6, points=len(swept_mhz), **({"item_band": held} if cut else {})))


@pytest.mark.parametrize("file_mhz, said, covered", [
    (_inside(SWEEP), _said(_inside(SWEEP), SWEEP), True),                                # every point of the sweep in the band
    ([mhz + 9e-7 for mhz in _inside(SWEEP)], _said(_inside(SWEEP), SWEEP), True),        # as S2VNA may write them: 0,9 Гц off
    (SWEEP, {}, True), (SWEEP, _said(SWEEP, SWEEP, cut=False), True),                    # the whole sweep, as before
    (_inside(SWEEP), {}, False), (_inside(SWEEP), _said(_inside(SWEEP), SWEEP, cut=False), False),   # it does not say so: as before
    (_inside(SWEEP), _said(_inside(SWEEP), SWEEP, verified=False), False),               # the settings of a client prove nothing
    ([mhz for mhz in _inside(SWEEP) if not 5000 < mhz < 5010], _said(_inside(SWEEP), SWEEP), False),   # a point inside is missing
    (_inside(SWEEP)[1:], _said(_inside(SWEEP), SWEEP), False),                           # the first one
    (_inside(SWEEP)[:-1], _said(_inside(SWEEP), SWEEP), False),                          # the last one: ends two steps lower
    (_inside(SWEEP)[:-1], _said(_inside(SWEEP)[:-1], _inside(SWEEP)[:-1]), False),       # the sweep itself ends below the band
    ([*_inside(SWEEP)[:-1], _inside(SWEEP)[-1] + 0.001], _said(_inside(SWEEP), SWEEP), False),         # not a point of the sweep
], ids=["inside", "rounded", "upload", "whole", "short upload", "unsaid", "unverified", "hole", "late", "short", "short sweep", "moved"])
def test_a_corrected_file_covers_the_band_when_no_swept_point_of_it_is_missing(setup, file_mhz, said, covered):
    done = _record(setup, 1, (), norm=BAND_11, content=_s1p(file_mhz), file_name="кб.s1p", **said)
    assert done.complete is covered and done.verdict is (VswrVerdict.PASS if covered else VswrVerdict.FAIL)
    assert covered or "файл не покрывает полосу нормы целиком" in done.verdict_reason
    # The judged band stays the norm's; the frequencies are those of the file, never rounded up to its edge.
    assert (done.band_from_mhz, done.band_to_mhz) == (Decimal("1.000"), Decimal("11000.000"))
    assert done.max_vswr_mhz == Decimal(str(max(_inside(file_mhz)))).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    assert not {"stand_top_mhz", "stand_note"} & set(done.file_meta)


def _s1p(frequencies_mhz) -> bytes:
    """A reflection that grows with frequency, in hertz with every digit: the worst point is the last one."""
    rows = [f"{mhz * 1e6!r} {0.01 + 0.03 * mhz / 18000!r} 0" for mhz in frequencies_mhz]
    return "\n".join(["# HZ S RI R 50", *rows]).encode()


def test_the_record_of_a_file_kept_to_the_band_is_judged_the_same_from_what_is_stored(setup):
    """Its own file and settings are enough. The same file by hand is that record, not another measurement; as the evidence of
    another item it is what it looks like — a sweep that ends below the band."""
    factory = setup[0]
    first = _record(setup, 1, (), norm=BAND_11, content=_s1p(_inside(SWEEP)), file_name="кб.s1p", evidence_id=uuid4(),
                    **_said(_inside(SWEEP), SWEEP))
    name, content = vswr_file(first.id, factory())
    kept = latest_vswr(first.serial_id, factory()).file_meta
    again = _record(setup, 2, (), norm=first.norm, content=content, file_name=name,
                    **{key: kept[key] for key in ("capture_settings", "capture_verified")})
    assert first.complete and first.verdict is VswrVerdict.PASS and again.id != first.id
    for field in ("max_vswr", "max_vswr_mhz", "verdict", "verdict_reason", "complete", "uncertainty", "band_from_mhz", "band_to_mhz",
                  "points", "trace", "end_results", "loss_verdict", "norm_vswr_max"):
        assert getattr(again, field) == getattr(first, field), field
    assert _record(setup, 1, (), norm=first.norm, content=content, file_name="другое имя.s1p").id == first.id
    assert [one.attempt for one in list_vswr_for_serial(first.serial_id, factory())] == [1]
    with pytest.raises(ProductionValidationError, match="уже сохранён с другой привязкой портов"):
        _record(setup, 1, (), norm=first.norm, content=content, file_name=name, port_mapping={"1": "B", "2": "A"})
    other = _record(setup, 3, (), norm=first.norm, content=content, file_name=name)
    assert not other.complete and other.verdict is VswrVerdict.FAIL
    new = _record(setup, 1, (), norm=first.norm, content=_s1p(SWEEP), file_name="ещё раз.s1p")   # another file is another attempt
    assert (new.attempt, new.complete, new.max_vswr) == (2, True, first.max_vswr)


def test_a_band_above_the_stand_top_is_judged_up_to_it_and_says_so(setup):
    """Owner 03.12.2026 (70К.26.20): the norm to 3000 МГц, the stand to 2500 — judged on 1000–2500, the record says the
    rest is not checked; the norm keeps its own band. Without the stand top the same sweep is incomplete."""
    points = [(1000, 1.1), (2000, 1.2), (2500, 1.25)]
    measured = _record(setup, 1, points, stand_top_mhz=Decimal("2500"))
    assert measured.verdict is VswrVerdict.PASS and measured.complete
    assert (measured.band_from_mhz, measured.band_to_mhz) == (Decimal("1000.000"), Decimal("2500.000"))
    assert measured.norm["bandMhz"] == [1000, 3000]
    assert "Выше 2,5 ГГц не проверяется — предел стенда" in measured.verdict_reason
    assert measured.file_meta["stand_top_mhz"] == 2500 and measured.file_meta["norm_band_to_mhz"] == 3000
    assert _record(setup, 2, points).verdict is VswrVerdict.FAIL   # no stand top: the norm band is not covered
    for top in ("1000", "3000", "3500"):
        with pytest.raises(ProductionValidationError, match="внутри полосы нормы"):
            _record(setup, 3, points, stand_top_mhz=Decimal(top))


def test_undefined_norm_needs_a_manual_verdict_with_reason(setup):
    points = [(1000, 1.1), (3000, 1.5)]
    band = dict(band_from_mhz=Decimal("1000"), band_to_mhz=Decimal("2000"))
    with pytest.raises(ProductionValidationError, match="вручную"):
        _record(setup, 1, points, norm=UNDEFINED, **band)
    with pytest.raises(ProductionValidationError, match="причин"):
        _record(setup, 1, points, norm=UNDEFINED, verdict=VswrVerdict.PASS, reason="  ", **band)

    manual = _record(setup, 1, points, norm=UNDEFINED, verdict=VswrVerdict.PASS, reason="Согласовано с заказчиком: ≤1,6", **band)
    assert manual.verdict is VswrVerdict.PASS and manual.verdict_manual
    assert manual.verdict_reason == "Согласовано с заказчиком: ≤1,6" and manual.norm_vswr_max is None
    assert manual.norm["reason"] == UNDEFINED["reason"]


def test_defined_norm_refuses_a_contradicting_manual_verdict(setup):
    with pytest.raises(ProductionValidationError, match="ставится по замеру"):
        _record(setup, 1, [(1000, 1.1), (3000, 1.5)], verdict=VswrVerdict.PASS, reason="хочу")
    same = _record(setup, 1, [(1000, 1.1), (3000, 1.5)], verdict=VswrVerdict.FAIL)
    assert same.verdict is VswrVerdict.FAIL and not same.verdict_manual


@pytest.mark.parametrize("pending", [False, True])
def test_expired_or_unverified_instrument_is_refused(setup, pending):
    factory, master, _operator, task, _instrument, now = setup
    with factory() as uow:
        serials_before = uow.serials.list_for_task(task.id)
    old = register_instrument(RegisterInstrumentCommand(
        inventory_number="ВАЦ-OLD", name="ВАЦ", instrument_type="ВАЦ", verification_number=None if pending else "ПВ-1",
        verified_at=None if pending else now - timedelta(days=400), verification_due=None if pending else now - timedelta(days=1), actor=master, now=now,
        status=InstrumentStatus.UNVERIFIED if pending else InstrumentStatus.ACTIVE,
    ), factory())
    with pytest.raises(ProductionValidationError, match="не подтверждена" if pending else "истекла"):
        _record(setup, 1, [(1000, 1.1), (3000, 1.2)], instrument_id=old.id)
    assert list_vswr_for_task(task.id, factory()) == []
    with factory() as uow:
        assert uow.serials.list_for_task(task.id) == serials_before


def test_bad_file_size_position_and_garbage_are_refused(setup):
    with pytest.raises(ProductionValidationError, match="6 МБ"):   # 0234: до 6 МиБ
        _record(setup, 1, [(1000, 1.1)], content=b"1;1\n" * 1_600_000)
    with pytest.raises(ProductionValidationError, match="с 1 по 10"):
        _record(setup, 11, [(1000, 1.1), (3000, 1.2)])
    with pytest.raises(ProductionValidationError, match="не похож на выгрузку ВАЦ"):
        _record(setup, 1, [], content="Просто текст".encode())


def test_every_measurement_is_kept_and_the_latest_counts(setup):
    factory, *_rest = setup
    first = _record(setup, 3, [(1000, 1.5), (3000, 1.2)])
    second = _record(setup, 3, [(1000, 1.2), (3000, 1.25)])
    assert (first.attempt, second.attempt) == (1, 2)
    assert [item.id for item in list_vswr_for_serial(first.serial_id, factory())] == [first.id, second.id]
    assert latest_vswr(first.serial_id, factory()).verdict is VswrVerdict.PASS


def _qc_box(setup, quantity: int, accepted: int, rejected: int, sequence: int = 1):
    factory, master, operator, task, _instrument, now = setup
    box = ProductionBox.create(
        task_id=task.id, operation_id=task.operations[0].id, item=task.item,
        operation_position=1, operator_id=operator.id, created_at=now,
    ).add_output(Decimal(quantity))
    box = box.close(format_box_number(sequence), operator.name, now).confirm(master.name, now)
    with factory() as uow:
        uow.boxes.save(box)
        uow.commit()
    return inspect_box(InspectBoxCommand(
        box_id=box.id, expected_version=box.version, accepted=accepted, rejected=rejected,
        defect_character="КСВН" if rejected else "", defect_description="КСВН выше нормы" if rejected else "",
        instrument_ids=(), actor=master, now=now,
    ), factory())


def test_serial_failed_on_vswr_lands_among_the_rejected(setup):
    factory, _master, _operator, task, _instrument, _now = setup
    _record(setup, 1, [(1000, 1.1), (3000, 1.2)])
    _record(setup, 7, [(1000, 1.1), (3000, 1.8)])  # не годно
    _record(setup, 8, [(1000, 1.1), (3000, 1.9)])  # не годно, потом перемерено — годно
    _record(setup, 8, [(1000, 1.1), (3000, 1.2)])

    _box, _inspection, serials = _qc_box(setup, quantity=5, accepted=4, rejected=1)

    # Брак — сначала «не годно» по КСВН (№7); годные — сначала прошедшие замер (№1, №8), затем не мерянные по порядку.
    by_status = {item.serial_number[-4:]: item.status for item in serials}
    assert by_status == {
        "0001": SerialStatus.QC_ACCEPTED, "0002": SerialStatus.QC_ACCEPTED, "0003": SerialStatus.QC_ACCEPTED,
        "0008": SerialStatus.QC_ACCEPTED, "0007": SerialStatus.DEFECT,
    }
    with factory() as uow:
        free = [item.position for item in uow.serials.list_for_task(task.id) if item.current_box_id is None]
    assert free == [4, 5, 6, 9, 10]
    with pytest.raises(ProductionValidationError, match="уже прошло ОТК"):
        _record(setup, 7, [(1000, 1.1), (3000, 1.2)])


def test_without_measurements_qc_keeps_the_old_serial_order(setup):
    _box, _inspection, serials = _qc_box(setup, quantity=3, accepted=2, rejected=1)
    assert [(item.position, item.status) for item in serials] == [
        (1, SerialStatus.QC_ACCEPTED), (2, SerialStatus.QC_ACCEPTED), (3, SerialStatus.DEFECT),
    ]


def test_failed_serials_are_never_accepted_as_good(setup):
    for position in range(1, 11):
        _record(setup, position, [(1000, 1.1), (3000, 1.2 if position <= 8 else 1.9)])
    with pytest.raises(ProductionValidationError, match="только в брак"):
        _qc_box(setup, quantity=10, accepted=9, rejected=1)
    _box, _inspection, serials = _qc_box(setup, quantity=10, accepted=8, rejected=2, sequence=2)
    assert [item.position for item in serials if item.status is SerialStatus.DEFECT] == [9, 10]


def test_downsample_keeps_the_maximum_and_the_limit():
    points = [(1e6 * index, 1.1 + (index % 7) / 1000) for index in range(5000)]
    points[3333] = (points[3333][0], 4.2)
    thinned = downsample(points)
    assert len(thinned) <= TRACE_LIMIT
    assert (points[3333][0], 4.2) in thinned
    assert thinned == sorted(thinned)
    assert downsample(points[:10]) == points[:10]
    # Обязательная точка (максимум в полосе) остаётся, даже если в её отрезке есть выше.
    kept = downsample(points, keep=(3334,))
    assert points[3334] in kept and len(kept) <= TRACE_LIMIT



def test_downsample_of_a_transmission_trace_keeps_the_worst_loss():
    """|S21| прореживается по наименьшему значению: пик затухания паспорта не теряется."""
    points = [(float(index), 1.0 - (0.5 if index == 777 else 0.0)) for index in range(2000)]
    assert (777.0, 0.5) in downsample(points, lowest=True) and (777.0, 0.5) not in downsample(points)

def test_real_arinst_export_is_recorded_with_sweep_parameters(setup):
    content = (Path(__file__).parent / "fixtures" / "arinst_vna_dl.s1p").read_bytes()
    measured = _record(
        setup, 1, [], content=content, file_name="arinst_1.s1p",
        norm={"status": "ok", "vswrMax": 1.8, "bandMhz": [1, 3000], "requiredEnds": ["A"]},
    )
    assert measured.points == 1000 and measured.verdict is VswrVerdict.PASS
    assert measured.max_vswr == Decimal("1.7466") and abs(measured.max_vswr_mhz - Decimal("2274")) < 4
    assert {key: value for key, value in measured.file_meta.items() if key != "evidence_signature"} == {
        "start_hz": 1e6, "stop_hz": 3e9, "points": 1000, "if_bandwidth_hz": 1000,
    }
    in_band = _record(setup, 2, [], content=content, file_name="arinst_1.s1p", norm=NORM)  # 1000–3000 МГц, норма 1,35
    assert in_band.verdict is VswrVerdict.FAIL
    factory, *_rest = setup
    assert latest_vswr(measured.serial_id, factory()).file_meta == measured.file_meta


def test_long_sweep_trace_is_thinned_but_keeps_the_in_band_peak(setup):
    sweep = [(1 + index * 0.5, 1.05 + (index % 5) / 100) for index in range(4000)]  # 1…2000,5 МГц
    sweep[1500] = (sweep[1500][0], 1.33)  # 751 МГц — пик в полосе 500–1000
    sweep[3000] = (sweep[3000][0], 2.0)  # 1501 МГц — вне полосы
    measured = _record(setup, 1, sweep, norm={**NORM, "bandMhz": [500, 1000]})
    assert measured.points == 4000 and len(measured.trace) <= TRACE_LIMIT
    assert measured.max_vswr == Decimal("1.3300") and measured.max_vswr_mhz == Decimal("751.000")
    assert (751.0, 1.33) in measured.trace and (1501.0, 2.0) in measured.trace
    factory, *_rest = setup
    assert latest_vswr(measured.serial_id, factory()).trace == measured.trace


def test_otk_and_passport_use_one_rounded_uncertainty_and_one_resolvability_rule():
    """СТО 13.3: U for the norm value, rounded half up to 0,0001 — the same number in the passport and the ОТК record;
    (норма − 1) < 2U — the norm alone decides. One measurement decides (owner 04.12.2026): ≤ norm + U — pass."""
    from types import SimpleNamespace

    from app.modules.production.instrument_norms import uncertainty_for

    planar = SimpleNamespace(name="Анализатор цепей Planar S50180", doc_designation="")
    # ред. 2, 4.1: U = 0,015·КСВН² to 10 GHz, 0,020·КСВН² above (РЭ ч. 1 табл. 24).
    assert vna_uncertainty(planar, Decimal("5000"), Decimal("1.05")) == Decimal("0.0165")   # 0,0165375 → 0,0165
    assert uncertainty_for("S50180").for_value(5, 1.05) == 0.0165
    assert vna_uncertainty(planar, Decimal("1800"), Decimal("1.35")) == Decimal("0.0273")   # 0,0273375 → 0,0273
    assert decide_by_rule(Decimal("1.3773"), Decimal("1800"), Decimal("1.35"), Decimal("0.0273"), [])[0] is VswrVerdict.PASS
    assert decide_by_rule(Decimal("1.3774"), Decimal("1800"), Decimal("1.35"), Decimal("0.0273"), [])[0] is VswrVerdict.FAIL
    # 1,02: not resolvable at any band — decided by the norm alone, never «на границе».
    for mhz in ("5000", "12000"):
        u = vna_uncertainty(planar, Decimal(mhz), Decimal("1.02"))
        verdict, reason, _, _ = decide_by_rule(Decimal("1.019"), Decimal(mhz), Decimal("1.02"), u, [])
        assert verdict is VswrVerdict.PASS and "ниже точности ВАЦ" in reason
        assert decide_by_rule(Decimal("1.021"), Decimal(mhz), Decimal("1.02"), u, [])[0] is VswrVerdict.FAIL
    # 1,05: judged with U in the whole band (СТО 13.3.4: U ±0,0165 / ±0,0221, 2U < 0,05) — 1,06 is within norm + U.
    assert decide_by_rule(Decimal("1.06"), Decimal("5000"), Decimal("1.05"), Decimal("0.0165"), [])[0] is VswrVerdict.PASS
    assert decide_by_rule(Decimal("1.0666"), Decimal("5000"), Decimal("1.05"), Decimal("0.0165"), [])[0] is VswrVerdict.FAIL
    u12 = vna_uncertainty(planar, Decimal("12000"), Decimal("1.05"))
    assert u12 == Decimal("0.0221") and decide_by_rule(Decimal("1.06"), Decimal("12000"), Decimal("1.05"), u12, [])[0] is VswrVerdict.PASS
    # Review #1082: U per point, each in its own band — norm 1,35: 1,32 at 8 ГГц and 1,319 at 12 ГГц (within U 0,0365 of
    # the norm) both conform: one measurement, ≤ norm + U.
    from app.modules.production.vswr import point_uncertainty
    u, mhz = point_uncertainty(planar, [(8e9, 1.32), (12e9, 1.319)], Decimal("1.32"), Decimal("8000"), Decimal("1.35"))
    assert (u, mhz) == (Decimal("0.0365"), Decimal("12000.000"))
    assert decide_by_rule(Decimal("1.32"), Decimal("8000"), Decimal("1.35"), u, [])[0] is VswrVerdict.PASS
    assert decide_by_rule(Decimal("1.32"), Decimal("8000"), Decimal("1.35"),
                          vna_uncertainty(planar, Decimal("8000"), Decimal("1.35")), [])[0] is VswrVerdict.PASS   # peak only
    # An adapter's widening never switches the U zone off (13.3.4 judges the VNA's own U): 1,06 with U 0,05 conforms.
    assert decide_by_rule(Decimal("1.06"), Decimal("5000"), Decimal("1.05"), Decimal("0.05"), [],
                          Decimal("0.0165"))[0] is VswrVerdict.PASS
    # 1,10: judged with U everywhere — 1,12 at 12 ГГц is within 1,10 + 0,0242.
    u12 = vna_uncertainty(planar, Decimal("12000"), Decimal("1.10"))
    assert decide_by_rule(Decimal("1.12"), Decimal("12000"), Decimal("1.10"), u12, [])[0] is VswrVerdict.PASS
    verdict, reason, repeat_of, _ = decide_by_rule(Decimal("1.13"), Decimal("12000"), Decimal("1.10"), u12, [])
    assert verdict is VswrVerdict.FAIL and repeat_of is None and "границ" not in reason



def test_each_point_is_judged_with_the_u_of_its_own_band(setup):
    """СТО ред. 3 п. 13.3.1: norm 1,32 — 1,349 at 5 ГГц is above 1,32 + U 0,0261 (formula (1)), while the peak 1,35 at
    15 ГГц is within its own U 0,0348 (formula (2)): the КБ is брак at once. The record keeps the peak and the U of the
    deciding point with its frequency. One measurement decides (owner 04.12.2026): no «на границе», no re-measure."""
    from types import SimpleNamespace

    from app.modules.production.vswr import point_uncertainty

    factory, master, _operator, _task, _instrument, now = setup
    planar = SimpleNamespace(name="Анализатор цепей Planar S50180", doc_designation="")
    assert point_uncertainty(planar, [(5e9, 1.349), (15e9, 1.35)], Decimal("1.35"), Decimal("15000"),
                             Decimal("1.32")) == (Decimal("0.0261"), Decimal("5000.000"))
    # Points are compared at the peak's precision (0,0001): 1,34610004 rounds to 1,3461 — exactly Норма + U at 5 ГГц,
    # not above it, so that point is «на границе», not брак (review #1116).
    assert point_uncertainty(planar, [(5e9, 1.34610004), (15e9, 1.30)], Decimal("1.3461"), Decimal("5000"),
                             Decimal("1.32")) == (Decimal("0.0261"), Decimal("5000.000"))
    assert point_uncertainty(planar, [(5e9, 1.34610004), (15e9, 1.3655)], Decimal("1.3655"), Decimal("15000"),
                             Decimal("1.32")) == (Decimal("0.0348"), Decimal("15000.000"))
    vna = register_instrument(RegisterInstrumentCommand(
        inventory_number="ВАЦ-02", name="Анализатор цепей Planar S50180", instrument_type="ВАЦ",
        verification_number="ПВ-2026-18", verified_at=now - timedelta(days=30),
        verification_due=now + timedelta(days=335), actor=master, now=now,
    ), factory())
    norm = {**NORM, "vswrMax": 1.32, "bandMhz": [1000, 15000]}
    failed = _record(setup, 1, [(1000, 1.10), (5000, 1.349), (15000, 1.35)], norm=norm, instrument_id=vna.id)
    assert failed.verdict is VswrVerdict.FAIL and failed.max_vswr == Decimal("1.3500"), failed.verdict_reason
    assert failed.uncertainty == Decimal("0.0261") and failed.file_meta["uncertainty_at_mhz"] == 5000.0
    # The same peak with every other point clear: above the norm, within norm + U of its own band — годно at once,
    # stored with repeat_of NULL (0243 lets a first measurement pass above the norm within its U).
    passed = _record(setup, 2, [(1000, 1.10), (5000, 1.30), (15000, 1.35)], norm=norm, instrument_id=vna.id)
    assert passed.verdict is VswrVerdict.PASS and passed.uncertainty == Decimal("0.0348") and passed.repeat_of is None
    assert "границ" not in passed.verdict_reason and "0,0348" in passed.verdict_reason
    again = _record(setup, 2, [(1000, 1.10), (1500, 1.11), (5000, 1.349), (15000, 1.35)], norm=norm,
                    instrument_id=vna.id, file_name="sn2-repeat.csv")
    assert again.repeat_of is None and again.verdict is VswrVerdict.FAIL, again.verdict_reason
    assert again.uncertainty == Decimal("0.0261")


def test_a_loss_above_its_norm_leaves_no_accept_to_the_controller():
    """Ревью #1081: перемер «на границе» по КСВН, но затухание выше нормы — изделие брак: «Принять» отказывается,
    контролёра не ждут; решение «Брак» несёт затухание перемера."""
    from dataclasses import replace
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.modules.production.traceability import SerialStatus
    from app.modules.production.vswr import (
        LossVerdict, VswrMeasurement, VswrVerdict, awaiting_controller, border_decision,
    )
    from app.shared.identity import Actor

    serial = SimpleNamespace(id=uuid4(), status=SerialStatus.IN_PROGRESS, serial_number="ПЗ-1-0001")
    latest = VswrMeasurement(
        id=uuid4(), serial_id=serial.id, attempt=2, instrument_id=uuid4(), band_from_mhz=Decimal(10),
        band_to_mhz=Decimal(6000), max_vswr=Decimal("1.45"), max_vswr_mhz=Decimal(3000), norm={}, norm_vswr_max=Decimal("1.45"),
        verdict=VswrVerdict.BORDER, verdict_manual=False, verdict_reason="", inspector_id=uuid4(), inspector_name="К",
        measured_at=datetime(2026, 12, 1, tzinfo=timezone.utc), file_name="a.s2p", points=2, repeat_of=uuid4(),
        uncertainty=Decimal("0.03"), loss_peak_db=Decimal("2.4"), loss_peak_mhz=Decimal(5990), loss_norm_db=Decimal("2.3"),
        loss_verdict=LossVerdict.FAIL)
    assert latest.outcome is VswrVerdict.FAIL and not awaiting_controller(latest)
    assert awaiting_controller(replace(latest, loss_verdict=LossVerdict.PASS))
    added = []
    vswr = SimpleNamespace(lock_task=lambda _task: None, latest_for_serial=lambda _id: latest,
                           file=lambda _id: ("a.s2p", b"x"), list_for_serial=lambda _id: [latest],
                           next_attempt=lambda _id: 3, add=lambda item, _content: added.append(item))
    uow = SimpleNamespace(vswr=vswr, serials=SimpleNamespace(by_position=lambda _task, _pos: serial),
                          audit=SimpleNamespace(add=lambda _event: None))
    actor = Actor(id=uuid4(), name="Контролёр", department="ОТК")
    with pytest.raises(ProductionValidationError, match="Затухание выше нормы"):
        border_decision(uuid4(), 1, True, actor, datetime(2026, 12, 1, tzinfo=timezone.utc), uow)
    decision = border_decision(uuid4(), 1, False, actor, datetime(2026, 12, 1, tzinfo=timezone.utc), uow)
    assert decision.verdict is VswrVerdict.FAIL and decision.loss_verdict is LossVerdict.FAIL
    assert (decision.loss_peak_db, decision.loss_norm_db) == (Decimal("2.4"), Decimal("2.3")) and added == [decision]


def test_a_pass_held_for_the_controller_is_not_ready_and_confirm_needs_a_reason():
    """СТО ФРАК-002 (#1151): «Годно» through an adapter without confirmed maker data is advisory — not ready for
    «Годен» (acceptance_problems), no outbox; `confirm_pass` refuses without a reason and writes a manual pass."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.modules.production.qc_items import acceptance_problems
    from app.modules.production.traceability import SerialStatus
    from app.modules.production.vswr import (
        CONFIRMATION_KEY, VswrMeasurement, VswrVerdict, awaits_confirmation, confirm_pass, publish_passed, verdict_name,
    )
    from app.shared.identity import Actor

    serial = SimpleNamespace(id=uuid4(), status=SerialStatus.IN_PROGRESS, serial_number="ПЗ-1-0001")
    held = VswrMeasurement(
        id=uuid4(), serial_id=serial.id, attempt=1, instrument_id=uuid4(), band_from_mhz=Decimal(1),
        band_to_mhz=Decimal(6000), max_vswr=Decimal("1.05"), max_vswr_mhz=Decimal(3000), norm={}, norm_vswr_max=Decimal("2"),
        verdict=VswrVerdict.PASS, verdict_manual=False, verdict_reason="", inspector_id=uuid4(), inspector_name="К",
        measured_at=datetime(2026, 12, 4, tzinfo=timezone.utc), file_name="a.s2p", points=2, complete=True,
        file_meta={CONFIRMATION_KEY: "замер через переход СИ.054 без подтверждённых данных производителя"})
    assert awaits_confirmation(held) and held.outcome is VswrVerdict.HELD
    assert verdict_name(held) == "Требует подтверждения контролёра"
    review = SimpleNamespace(checks=[SimpleNamespace(required=True, kind="vswr", result="ok", title="КСВН")])
    assert acceptance_problems(review, held) == [
        "КСВН годен через переход без подтверждённых данных — нужно подтверждение контролёра"]
    sent = []
    publish_passed(SimpleNamespace(outbox=SimpleNamespace(add=sent.append)), held, uuid4(), 1,
                   Actor(id=uuid4(), name="Оператор", department="ОТК"), datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert sent == []
    added, events = [], []
    vswr = SimpleNamespace(lock_task=lambda _task: None, latest_for_serial=lambda _id: held,
                           file=lambda _id: ("a.s2p", b"x"), next_attempt=lambda _id: 2,
                           add=lambda item, _content: added.append(item))
    uow = SimpleNamespace(vswr=vswr, serials=SimpleNamespace(by_position=lambda _task, _pos: serial),
                          audit=SimpleNamespace(add=events.append), outbox=SimpleNamespace(add=sent.append))
    actor = Actor(id=uuid4(), name="Контролёр", department="ОТК")
    with pytest.raises(ProductionValidationError, match="Укажите причину"):
        confirm_pass(uuid4(), 1, "  ", actor, datetime(2026, 12, 4, tzinfo=timezone.utc), uow)
    assert added == [] and events == []
    confirmed = confirm_pass(uuid4(), 1, "проверен по паспорту", actor, datetime(2026, 12, 4, tzinfo=timezone.utc), uow)
    assert confirmed.verdict is VswrVerdict.PASS and confirmed.verdict_manual and not awaits_confirmation(confirmed)
    assert confirmed.verdict_reason.startswith("Подтверждение контролёра: проверен по паспорту (замер через переход СИ.054")
    assert added == [confirmed] and events[0].event_type == "production.vswr_pass_confirmed"
    assert events[0].details["reason"] == "проверен по паспорту"
    assert acceptance_problems(review, confirmed) == []


def test_the_stand_limit_note_stays_in_the_controllers_decision_and_the_batch_passport_row():
    """Ревью #1261: «выше 18 ГГц не проверяется — предел стенда» — и в причине подтверждения контролёра, и в строке
    паспорта на партию (`batch_passport._vswr_rows`)."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.modules.production.traceability import SerialStatus
    from app.modules.production.vswr import CONFIRMATION_KEY, VswrMeasurement, confirm_pass
    from app.shared.identity import Actor
    from app.workflows.batch_passport import _vswr_rows

    serial = SimpleNamespace(id=uuid4(), status=SerialStatus.IN_PROGRESS, serial_number="ПЗ-1-0001")
    held = VswrMeasurement(
        id=uuid4(), serial_id=serial.id, attempt=1, instrument_id=uuid4(), band_from_mhz=Decimal(1),
        band_to_mhz=Decimal(18000), max_vswr=Decimal("1.31"), max_vswr_mhz=Decimal(17200), norm={}, norm_vswr_max=Decimal("1.45"),
        verdict=VswrVerdict.PASS, verdict_manual=False, verdict_reason="Выше 18 ГГц не проверяется — предел стенда",
        inspector_id=uuid4(), inspector_name="К", measured_at=datetime(2026, 12, 8, tzinfo=timezone.utc), file_name="a.s2p",
        points=2, complete=True, file_meta={CONFIRMATION_KEY: "замер через переход СИ.054", "stand_top_mhz": 18000.0,
                                            "stand_note": "Выше 18 ГГц не проверяется — предел стенда"})
    added = []
    vswr = SimpleNamespace(lock_task=lambda _task: None, latest_for_serial=lambda _id: held,
                           file=lambda _id: ("a.s2p", b"x"), next_attempt=lambda _id: 2,
                           add=lambda item, _content: added.append(item))
    uow = SimpleNamespace(vswr=vswr, serials=SimpleNamespace(by_position=lambda _task, _pos: serial),
                          audit=SimpleNamespace(add=lambda _event: None), outbox=SimpleNamespace(add=lambda _m: None))
    confirmed = confirm_pass(uuid4(), 1, "проверен по паспорту", Actor(id=uuid4(), name="Контролёр", department="ОТК"),
                             datetime(2026, 12, 8, tzinfo=timezone.utc), uow)
    assert confirmed.verdict_reason.endswith("; выше 18 ГГц не проверяется — предел стенда")
    from app.workflows.passport_sheet import short_norm

    [row] = [item for item in _vswr_rows("FRX.70К.26.20.1", confirmed, {}) if item["kind"] == "vswr"]
    assert row["criterion"].startswith("КСВН (выше 18 ГГц не проверяется — предел стенда): пик") and row["result"] == "pass"
    # Both renderers of the batch passport (PDF and the public page) shorten the criterion — the note survives it.
    assert "выше 18 ГГц не проверяется — предел стенда" in short_norm(row["criterion"])
    # ОТК (окно изделия и задания) читает замер через `_vswr_result` — оговорка идёт вместе с вердиктом.
    from app.workflows.qc_items_api import _vswr_result
    assert _vswr_result(confirmed, {})["stand_note"] == "выше 18 ГГц не проверяется — предел стенда"


def test_a_re_measure_needs_the_reason_and_keeps_it_with_the_record(setup):
    """0258, СТО ФРАК-002 п. 12.4.1: со второй попытки изделия — причина повторного измерения; первая попытка её не
    хранит; без причины — отказ (и ограничение базы)."""
    first = _record(setup, 1, [(1000, 1.1), (2000, 1.2), (3000, 1.2)], remeasure_reason="лишнее")
    assert first.attempt == 1 and first.remeasure_reason is None
    with pytest.raises(ProductionValidationError, match="12.4.1"):
        _record(setup, 1, [(1000, 1.1), (2000, 1.25), (3000, 1.2)], remeasure_reason=" ")
    again = _record(setup, 1, [(1000, 1.1), (2000, 1.25), (3000, 1.2)], remeasure_reason="не тот\nпереход")
    assert again.attempt == 2 and again.remeasure_reason == "не тот переход"
    assert latest_vswr(again.serial_id, setup[0]()).remeasure_reason == "не тот переход"
    with pytest.raises(ProductionValidationError, match="500"):   # another file: the same one is an idempotent replay
        _record(setup, 1, [(1000, 1.1), (2000, 1.26), (3000, 1.2)], remeasure_reason="х" * 501)


def test_a_hand_verdict_re_measure_needs_the_reason_too(setup):
    """Ревью #1273: изделие без нормы КСВН в ЭТК, вердикт рукой контролёра — повторный замер тоже только с причиной
    (12.4.1 не делает исключения для ручного вердикта)."""
    points = [(1000, 1.1), (2000, 1.2), (3000, 1.2)]
    band = dict(band_from_mhz=Decimal("1000"), band_to_mhz=Decimal("3000"))
    _record(setup, 1, points, norm=UNDEFINED, verdict=VswrVerdict.PASS, reason="по паспорту разъёмов", remeasure_reason="", **band)
    with pytest.raises(ProductionValidationError, match="12.4.1"):
        _record(setup, 1, [(1000, 1.1), (2000, 1.25), (3000, 1.2)], norm=UNDEFINED, verdict=VswrVerdict.PASS,
                reason="по паспорту разъёмов", remeasure_reason="", **band)
    again = _record(setup, 1, [(1000, 1.1), (2000, 1.25), (3000, 1.2)], norm=UNDEFINED, verdict=VswrVerdict.PASS,
                    reason="по паспорту разъёмов", remeasure_reason="момент затяжки не соответствует", **band)
    assert again.verdict_manual and again.remeasure_reason == "момент затяжки не соответствует"
