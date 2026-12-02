"""Stored VNA bench screens (S5b): a definition holds line SOURCES; the six presets draw exactly what the code drew."""

import pytest
from pydantic import ValidationError

from app.modules.production.domain import ProductionValidationError
from app.modules.production.vna_bench_protocol import ApplyScreenArgs, screen_hash
from app.modules.production.vna_screens import SCREENS, ItemLimits, Line, ScreenDef, definition, presets, screen

ITEM = ItemLimits(swr=(Line("upper", 5e8, 18e9, 1.0525, 1.14), Line("upper", 1e7, 18e9, 1.3, 1.3)),
                  loss=(Line("lower", 5e8, 18e9, -0.0212, -0.1273),), title="СИ.035 · КСВН ≤ 1,05 + 0,005·F")
# screen_hash of every preset as the code drew it BEFORE the screens moved to the database (computed on 2c6061da):
# (the assembly goldens were re-drawn on 02.12.2026 for the four-graph screen; the rest are unchanged)
# (with the item lines, an ETK band 1–6000 МГц and norm 1,32) and (bare, the same band).
GOLDEN = {
    "adapter": ("6ba4ed289fbe158761f57859be7ec0c96222919c6fbec89a064289522b420ea5",
                "78df508edd35b2ca33fd94b43190417321dbc08de17d2bf9ff1c8a1efc46976c"),
    "assembly": ("c06c9bf974d93acb729ff014466ed3701d545d51fe4325b512302c189263d44e",
                 "3b9b9aa8c3097b4039a3bc877401181b092ca319a1188db87a069ea7e226b003"),
    "one_port": ("b3f5e661fd2b24cb51ba78e5428c519a8bf8459438623c782dd53c406da2011d",
                 "5659b2588ef04e16868357d622bd1bf5a0fafc86b890399e22f38ddf512c073a"),
    "load_check": ("2f60a446c0d9a4b35cc5b85060e33a555bed3fc84b115617f01e2982422153c3",
                   "2f60a446c0d9a4b35cc5b85060e33a555bed3fc84b115617f01e2982422153c3"),
    "flex": ("1e1cafe66354ed6c6b92f6e82c924dd31421c9958f826de19dab694e23e22359",
             "1e1cafe66354ed6c6b92f6e82c924dd31421c9958f826de19dab694e23e22359"),
    "engineer": ("5aa7d0ccc5cf1dfac55aeb3a186ad1184e1d5ea8ba991082ab3adeb67e34e813",
                 "c889359ab72a6c75f4697759f1326206c64d97e4b1728d3ac16e10858bc4004c"),
}


def drawn(spec, key):
    """The two golden contexts of a preset key, drawn from `spec` (a stored definition or the key itself)."""
    etk = SCREENS[key].full_band is False
    band = (1e6, 6e9) if etk else None
    return (screen_hash(screen(spec, item=ITEM, band_hz=band, assembly_vswr=1.32 if etk else None)),
            screen_hash(screen(spec, band_hz=band)))


@pytest.mark.parametrize("key", list(SCREENS))
def test_stored_presets_draw_exactly_the_screens_of_the_code(key):
    assert drawn(key, key) == GOLDEN[key]
    stored = ScreenDef.model_validate(definition(key).model_dump(mode="json"))   # through JSON, as the table holds it
    assert drawn(stored, key) == GOLDEN[key]


def test_presets_are_one_per_purpose_with_line_sources():
    by_purpose = presets()
    assert list(by_purpose) == ["adapter", "assembly", "one_port", "load", "flex", "engineer"]
    assert [t.limit for t in by_purpose["adapter"].traces] == ["norm"] * 4
    assert [t.scale for t in by_purpose["adapter"].traces][0] == "norm"
    assert [(t.param, t.format, t.limit) for t in by_purpose["assembly"].traces] == [
        ("S11", "SWR", "etk"), ("S21", "MLOG", "etk"), ("S12", "MLOG", "etk"), ("S22", "SWR", "etk")]
    assert [(t.param, t.format) for t in by_purpose["assembly"].traces] == [
        (t.param, t.format) for t in by_purpose["adapter"].traces]
    assert by_purpose["assembly"].split == by_purpose["adapter"].split
    load = by_purpose["load"].traces[0]
    assert load.limit == "fixed" and (load.fixed.kind, load.fixed.value) == ("upper", 1.06)


def edited(**trace):
    data = definition("adapter").model_dump(mode="json")
    data["traces"][0] = {**data["traces"][0], **trace}
    return data


@pytest.mark.parametrize("trace,message", [
    (dict(format="MLOG", scale="norm"), "по норме"),
    (dict(format="PHAS", scale={"pdiv": 36.0, "rlev": 0.0, "rpos": 5}, limit="norm"), "нормы СИ"),
    (dict(format="PHAS", scale={"pdiv": 36.0, "rlev": 0.0, "rpos": 5}, limit="etk"), "ЭТК"),
    (dict(limit="fixed"), "Своё число"),
    (dict(limit="none", fixed={"kind": "upper", "value": 1.2}), "Своё число"),
    (dict(format="SMIT", scale={"pdiv": 1.0, "rlev": None, "rpos": None}, limit="fixed",
          fixed={"kind": "upper", "value": 1.2}), "Вольперта-Смита"),
    (dict(format="SMIT", scale={"pdiv": 1.0, "rlev": 1.0, "rpos": 0}, limit="none"), "Вольперта-Смита"),
    (dict(scale={"pdiv": 0.0, "rlev": 1.0, "rpos": 0}), "greater than 0"),
    (dict(scale={"pdiv": 0.05, "rlev": 1.0, "rpos": 11}), "less than or equal to 10"),
    (dict(param="S33"), "S11"),
])
def test_a_definition_out_of_the_v2_contract_is_refused(trace, message):
    with pytest.raises(ValidationError, match=message):
        ScreenDef.model_validate(edited(**trace))


def test_screen_level_bounds():
    base = definition("adapter").model_dump(mode="json")
    for change in (dict(split=17), dict(split=0), dict(traces=[]), dict(traces=base["traces"] * 5),
                   dict(markers_hz=[3e9, 1e9]), dict(markers_hz=[1e9] * 2), dict(name="  "), dict(purpose="other"),
                   dict(markers_hz=[float(i + 1) * 1e9 for i in range(16)])):
        with pytest.raises(ValidationError):
            ScreenDef.model_validate({**base, **change})


def test_own_number_line_title_and_the_norm_scale():
    data = definition("engineer").model_dump(mode="json")
    data["traces"][9] = {**data["traces"][9], "limit": "fixed", "fixed": {"kind": "lower", "value": -20}}
    data["traces"][0] = {**data["traces"][0], "scale": {"pdiv": 0.02, "rlev": 1.0, "rpos": 0}}
    spec = ScreenDef.model_validate(data)
    built = screen(spec, item=ITEM)
    assert [(s.kind, s.start_hz, s.stop_hz, s.start_value) for s in built.traces[9].limits] == [("lower", 1e6, 18e9, -20)]
    assert built.traces[0].scale.pdiv == 0.02 and built.title == ITEM.title
    # No norm source on any graph — no item title; own lines only.
    for trace in data["traces"]:
        if trace["limit"] == "norm":
            trace["limit"] = "none"
    assert screen(ScreenDef.model_validate(data), item=ITEM).title == ""
    ApplyScreenArgs.model_validate({"screen": built.model_dump(mode="json"), "screen_hash": screen_hash(built)})


def test_etk_purpose_needs_a_band_and_markers_follow_the_definition():
    data = definition("assembly").model_dump(mode="json")
    data["markers_hz"] = [2e9, 4e9]
    spec = ScreenDef.model_validate(data)
    with pytest.raises(ProductionValidationError, match="полоса по ЭТК"):
        screen(spec)
    assert screen(spec, band_hz=(1e6, 3e9)).markers_hz == [2e9]


def test_flex_screen_keeps_a_memory_graph():
    data = definition("flex").model_dump(mode="json")
    for trace in data["traces"]:
        trace["memory"] = False
    with pytest.raises(ValidationError, match="Память"):
        ScreenDef.model_validate(data)
    data["purpose"] = "engineer"   # another purpose may show no memory at all
    ScreenDef.model_validate(data)


def test_graphs_with_the_hidden_captured_ones_fit_sixteen():
    data = definition("engineer").model_dump(mode="json")
    s11 = {**data["traces"][0], "limit": "none", "scale": "auto"}
    # 16 × S11: the bench would add S21, S12 and S22 hidden — 19 graphs, S2VNA takes 16.
    with pytest.raises(ValidationError, match="S12, S21, S22"):
        ScreenDef.model_validate({**data, "traces": [s11] * 16})
    with pytest.raises(ValidationError, match="S12, S21, S22"):
        ScreenDef.model_validate({**data, "traces": [s11] * 14})
    ScreenDef.model_validate({**data, "traces": [s11] * 13})
    ScreenDef.model_validate({**data, "traces": [{**s11, "param": p} for p in ("S11", "S21", "S12", "S22")] * 4})


def test_markers_stay_inside_the_vna_band():
    data = definition("adapter").model_dump(mode="json")
    with pytest.raises(ValidationError, match="Маркер вне диапазона"):
        ScreenDef.model_validate({**data, "markers_hz": [1e9, 19e9]})
    with pytest.raises(ValidationError, match="Маркер вне диапазона"):
        ScreenDef.model_validate({**data, "markers_hz": [5e4]})


def test_assembly_screen_draws_vswr_and_loss_norm_lines_with_their_scales():
    drawn_ = screen("assembly", band_hz=(1e6, 6e9), assembly_vswr=1.32, assembly_loss_db=2.4)
    assert [(t.param, t.format) for t in drawn_.traces] == [("S11", "SWR"), ("S21", "MLOG"), ("S12", "MLOG"), ("S22", "SWR")]
    s11, s21, s12, s22 = drawn_.traces
    for trace in (s11, s22):
        assert [(x.kind, x.start_value, x.stop_value) for x in trace.limits] == [("upper", 1.32, 1.32)]
        assert trace.scale.pdiv == 0.065                                    # 1,00…1,65: norm + 0,30 up to 0,05
    for trace in (s21, s12):
        assert [(x.kind, x.start_hz, x.stop_hz, x.start_value, x.stop_value) for x in trace.limits] == [
            ("lower", 1e6, 6e9, -2.4, -2.4)]
        assert (trace.scale.pdiv, trace.scale.rlev, trace.scale.rpos) == (0.34, 0.0, 10)   # 0…−3,4 дБ
    assert "КСВН сборки ≤ 1,32" in drawn_.title and "затухание ≤ 2,4 дБ" in drawn_.title


def test_assembly_screen_without_a_loss_norm_has_no_loss_line_and_keeps_the_stored_scale():
    drawn_ = screen("assembly", band_hz=(1e6, 6e9), assembly_vswr=1.32)
    assert [t.limits for t in drawn_.traces if t.format == "MLOG"] == [[], []]
    assert all(t.scale.pdiv == 0.3 for t in drawn_.traces if t.format == "MLOG")
    with pytest.raises(ProductionValidationError, match="затухания"):
        screen("assembly", band_hz=(1e6, 6e9), assembly_vswr=1.32, assembly_loss_db=0)


def test_default_assembly_row_with_the_old_three_graphs_is_upgraded_once_and_an_edited_one_is_kept():
    from datetime import datetime, timezone
    from uuid import uuid4

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.modules.production.vna_screen_infrastructure import VnaScreenRepository, VnaScreenRow, stored
    from app.modules.production.vna_screens import TraceDef, legacy_assembly_traces

    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    engine = create_engine("sqlite://")
    VnaScreenRow.__table__.create(engine)
    old = definition("assembly").model_dump(mode="json")
    old.update(split=5, traces=legacy_assembly_traces())
    with Session(engine) as session:
        row = VnaScreenRow(id=uuid4(), is_default=True, active=True, version=1, updated_by=None, updated_by_name="",
                           updated_at=now, **stored(ScreenDef.model_validate(old)))
        session.add(row)
        session.flush()
        repository = VnaScreenRepository(session)
        assert [t.format for t in repository.default("assembly").traces] == ["SWR", "MLOG", "MLOG", "SWR"]
        assert (row.split, row.version) == (8, 2)
        assert repository.upgrade_assembly_default(row, now) is False and row.version == 2   # idempotent

        edited = definition("assembly").model_dump(mode="json")
        edited.update(split=5, traces=legacy_assembly_traces(), name="Моя сборка")
        edited["traces"][1] = {**edited["traces"][1], "limit": "fixed", "fixed": {"kind": "lower", "value": -1.5}}
    engine2 = create_engine("sqlite://")
    VnaScreenRow.__table__.create(engine2)
    with Session(engine2) as session:
        repository = VnaScreenRepository(session)
        other = VnaScreenRow(id=uuid4(), is_default=True, active=True, version=1, updated_by=None, updated_by_name="",
                             updated_at=now, **stored(ScreenDef.model_validate(edited)))
        session.add(other)
        session.flush()
        assert repository.default("assembly") is not None
        assert repository.upgrade_assembly_default(other, now) is False and other.version == 1
        assert [TraceDef.model_validate(t).limit for t in other.traces] == ["etk", "fixed", "etk"]
