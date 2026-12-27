"""The passport of a КБ prints what the file of its measurement holds: how many points were judged and which band they cover
(coordinator, 23.12.2026). It took both from the picture of the curve kept for the lists — at most 500 points of the whole sweep —
and said «306 точек, замер 28 МГц – 11,034 ГГц из полосы нормы 1,0 МГц – 11 ГГц» of a full sweep of the instrument grid."""

import base64
import math
import re
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.modules.production import vswr
from app.modules.production.infrastructure import SqlAlchemyVswrRepository
from app.modules.production.vswr import TRACE_LIMIT
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import batch_passport, coax_public_passport as public_api, coax_vswr_api
from app.workflows.coax_passport_pdf import (
    calibration_text, chart_panels, coax_passport_pdf, drawn_from_file, loss_series, peak, vswr_series,
)
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_pdf import TEST_SECRET, _accept, _anonymous, _text
from tests.production.test_qc_items import COAX, QUALITY, _caliper, _decide, _hand, _pass_manual_checks
from tests.workflows.test_coax_vswr_api import NORM, _as, _body, _card, _confirm_held, _hold, _instrument, _launch
from tests.workflows.test_otk_sample import _dispose, _item, _minor_defect, _task_card
from tests.workflows.test_qc_plan_api import _coax_card

GRID = [1e6 + (18e9 - 1e6) / 2000 * i for i in range(2001)]   # the shop's grid: … 10 998,389 and 11 007,388 МГц
BAND = {**NORM, "bandMhz": [1, 11000], "vswrMax": 1.5}


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def sweep(frequencies=GRID, port_2=(0.009, 0.05)) -> bytes:
    """КСВН and loss grow with the frequency: the worst point of the band is its last one, a point above it is worse still.
    `port_2` — |Γ| at the start and what is added to it by 18 ГГц."""
    start, more = port_2
    rows = [f"{f!r} {0.01 + 0.05 * f / 18e9!r} 0 {1 - 0.2 * f / 18e9!r} 0 {1 - 0.2 * f / 18e9!r} 0 {start + more * f / 18e9!r} 0"
            for f in frequencies]
    return "\n".join(["# HZ S RI R 50", *rows]).encode()


def measured(client, content, norm=BAND, name="кб.s2p"):
    _as({"quality": "edit", "production": "edit"})
    task, instrument = _launch(client, _card({"coaxVswrNorm": norm})), _instrument(client)
    taken = client.post("/api/production/vswr", json=_body(task, instrument, content, name=name))
    assert taken.status_code == 200, taken.text
    return task, taken.json()["measurement"]


def passport_of(client, task):
    answer = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport")
    assert answer.status_code == 200, answer.text
    return answer.json()


def said(passport) -> tuple[str, str]:
    """The line of the PDF and the band of the electronic passport."""
    line = calibration_text(passport["checks"][0], passport["norm"]["band_mhz"]).replace("\u00a0", " ")
    return line, public_api.public_item_passport(passport)["measured_band"]


@pytest.mark.parametrize("frequencies, line, band", [
    (GRID, "1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц"),                                      # goes on above the band
    ([f for f in GRID if f <= 9e9], "1000 точек, замер 1,0 МГц – 8,992 ГГц из полосы нормы 1,0 МГц – 11 ГГц.", "0,001 – 8,992 ГГц"),
    ([f for f in GRID if f <= 11e9], "1223 точки, 1,0 МГц – 10,998 ГГц.", "0,001 – 10,998 ГГц"),       # ends a step below the edge
    ([1e6 + 10999e6 / 400 * i for i in range(401)], "401 точка, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц"),  # the КБ's own grid, as before
], ids=["beyond", "short", "one step", "own"])
def test_the_passport_counts_the_points_of_the_file(production_api, frequencies, line, band):  # noqa: F811
    client, _ = production_api
    task, _record = measured(client, sweep(frequencies))
    passport = passport_of(client, task)
    assert said(passport) == (line, band)
    assert passport["checks"][0]["judged"]["points"] == int(line.split()[0])


def test_the_curves_are_the_points_judged_and_their_peaks_the_recorded_ones(production_api):  # noqa: F811
    """No point above the band, however close; the first and the last of the band are there, and the worst of each curve — the last
    one of port 1, the first one of port 2: the peak over a chart is the peak in the table."""
    client, _ = production_api
    task, record = measured(client, sweep(port_2=(0.03, -0.02)))
    passport = passport_of(client, task)
    curves = {one["name"]: one["trace"] for one in passport["checks"][0]["judged"]["traces"]}
    assert list(curves) == ["S11", "S12", "S21", "S22"]
    for curve in curves.values():
        mhz = [point["mhz"] for point in curve]
        assert mhz == sorted(set(mhz)) and (mhz[0], mhz[-1]) == (1.0, 10998.389) and len(mhz) <= TRACE_LIMIT
    s11, s22, s21, s12 = chart_panels(passport)
    assert max(s11.points, key=lambda point: point[1]) == (record["max_vswr_mhz"], record["max_vswr"])
    assert record["max_vswr_mhz"] == 10998.389 and max(s22.points, key=lambda point: point[1])[0] == 1.0
    assert max(s21.points, key=lambda point: point[1])[0] == 10998.389 == max(s12.points, key=lambda point: point[1])[0]
    # The record itself is what it was, with the picture the lists draw.
    assert passport["checks"][0]["measurement"] == record and max(point["mhz"] for point in record["trace"]) > 17900
    assert peak(loss_series(passport["checks"][0])) == (10998.389, pytest.approx(-20 * math.log10(1 - 0.2 * 10998.389e6 / 18e9), abs=1e-3))


@pytest.mark.parametrize("stored", [True, False], ids=["of its measurement", "before 0182"])
def test_a_decision_of_the_controller_is_printed_by_its_file(production_api, monkeypatch, stored):  # noqa: F811
    """The row of a decision keeps one curve and no points to count: they are those of the measurement it is about, and the file
    itself when that one is from before 0182 and has none either."""
    client, _ = production_api
    task, _record = measured(client, sweep())
    _hold(task)
    decided = _confirm_held(task)
    if not stored:
        monkeypatch.setattr(SqlAlchemyVswrRepository, "samples", lambda *_args: {})
    passport = passport_of(client, task)
    check, = passport["checks"]
    assert check["measurement"]["id"] == str(decided.id) and check["measurement"]["traces"] == []
    assert said(passport) == ("1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц")
    (label, points), = vswr_series(check)
    assert label == "КСВН" and (points[0][0], points[-1][0]) == (1.0, 10998.389)


def test_a_decision_over_two_files_says_what_the_measurement_said(production_api):  # noqa: F811
    """Each end in its own file, on its own points. The row of the decision keeps the file of the worse end, the measurement has
    both; one line before the decision and after it. The chart is the curve of the worse end, as the record of the decision has it."""
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task, instrument = _launch(client, _card({"coaxVswrNorm": BAND})), _instrument(client)

    def end(name: str, frequencies, start: float) -> dict:
        rows = [f"{f!r} {start + 0.05 * f / 18e9!r} 0" for f in frequencies]
        return {"end": name, "file_name": f"{name}.s1p", "file_base64": base64.b64encode("\n".join(["# HZ S RI R 50", *rows]).encode()).decode()}

    body = {key: value for key, value in _body(task, instrument, b"").items() if key not in ("file_name", "file_base64")}
    files = [end("A", GRID, 0.01), end("B", [1e6 + 10999e6 / 400 * i for i in range(401)], 0.02)]
    taken = client.post("/api/production/vswr", json={**body, "files": files})
    assert taken.status_code == 200, taken.text
    record = taken.json()["measurement"]
    before = said(passport_of(client, task))
    _hold(task)
    _confirm_held(task)
    check, = passport_of(client, task)["checks"]
    assert said(passport_of(client, task)) == before == ("1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц")
    (_label, points), = vswr_series(check)
    assert len(points) == 401 and max(points, key=lambda point: point[1]) == (record["max_vswr_mhz"], record["max_vswr"]) == (11000.0, points[-1][1])


@pytest.mark.parametrize("meta, asked", [
    ({}, 1), ({"decision_of": 2}, 2), ({"confirmation_of": 2}, 2),
    ({"decision_of": 2, "confirmation_of": 3}, 2)],      # 3, the decision on the border confirmed, has no points: they are those of 2
    ids=["a measurement", "on the border", "confirmed", "both"])
def test_the_points_of_a_decision_are_asked_of_the_measurement(meta, asked):
    found = []
    vswr_rows = SimpleNamespace(samples=lambda key: found.append(key.int) or {"S11": ((1e6, 1.1), (2e6, 1.2), (3e6, 1.3))})
    row = SimpleNamespace(id=UUID(int=1), file_meta={key: str(UUID(int=value)) for key, value in meta.items()}, traces=(), loss_peak_db=None,
                          band_from_mhz=1, band_to_mhz=2)
    assert coax_vswr_api._judged(SimpleNamespace(vswr=vswr_rows), row) == {
        "points": 2, "band_mhz": [1.0, 2.0], "trace": [{"mhz": 1.0, "vswr": 1.1}, {"mhz": 2.0, "vswr": 1.2}]}
    assert found == [asked]


def test_a_file_that_cannot_be_read_leaves_the_passport_as_it_was(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task, _record = measured(client, sweep())
    monkeypatch.setattr(SqlAlchemyVswrRepository, "samples", lambda *_args: {})
    monkeypatch.setattr(SqlAlchemyVswrRepository, "file", lambda *_args: ("кб.s2p", b"no measurement"))
    passport = passport_of(client, task)
    assert "judged" not in passport["checks"][0] and said(passport)[0].startswith("306 точек, замер ")


def words(content: bytes) -> str:
    return " ".join(_text(content).replace("\u00a0", " ").split())


def test_a_measurement_from_before_0226_keeps_the_loss_it_was_printed_with(production_api, monkeypatch):  # noqa: F811
    """It stored no loss: the number of its passport was read off the curve of the record, and nothing was decided by it. By the file
    it would be another one, so it is left alone, in the line and over the charts; the band and the points are the file's."""
    client, _ = production_api
    with monkeypatch.context() as before:
        before.setattr(vswr, "loss_result", lambda *_args: vswr.LossResult())
        task, record = measured(client, sweep())
    assert record["loss"] is None
    passport = passport_of(client, task)
    check, = passport["checks"]
    assert said(passport) == ("1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц")
    assert [one["name"] for one in check["judged"]["traces"]] == ["S11", "S22"]
    drawn = peak(loss_series({"measurement": record}))   # as the passport took it until now
    assert drawn[0] > 11000 and check["loss"] == dict(peak_db=round(drawn[1], 3), peak_mhz=drawn[0], norm_db=1.3, verdict=None)
    assert peak(loss_series(check)) == drawn and max(point[0] for panel in chart_panels(passport)[:2] for point in panel.points) == 10998.389
    assert "Затухание пик 1,14 дБ (на 11,04 ГГц), норма ≤ 1,3 дБ" in words(coax_passport_pdf(passport))


# How a passport is drawn — by the curve of the record (as until #1657) or by the file: the line of the sheet, the band measured and
# the points of the chart on the page, the points and the span of a chart of the sheet.
DRAWN = {
    "record": ("306 точек, замер 28 МГц – 11,034 ГГц из полосы нормы 1,0 МГц – 11 ГГц", ("0,028 – 11,034 ГГц", 306), (306, 27.9985, 11034.387)),
    "file": ("1223 точки, 1,0 МГц – 11 ГГц", ("0,001 – 11 ГГц", 499), (499, 1.0, 10998.389)),
}


@contextmanager
def drawing_by(monkeypatch, source: str):
    with monkeypatch.context() as patch:
        if source == "record":
            patch.setattr(coax_vswr_api, "_judged", lambda *_args: None)
        yield


def passport_url(task) -> str:
    return f"/api/production/vswr/tasks/{task['id']}/serials/1/passport"


def paper(client, task) -> bytes:
    answer = client.get(passport_url(task) + ".pdf")
    assert answer.status_code == 200, answer.text
    return answer.content


def issue_again(client, task) -> None:
    answer = client.post(passport_url(task) + "/reissue", json={"reason": "строка полосы по файлу"})
    assert answer.status_code == 200, answer.text


def page(client, task) -> str:
    address = item_passport_path(passport_of(client, task)["product"]["factory_number"], public_settings())
    _anonymous()
    answer = client.get(address)
    assert answer.status_code == 200, answer.text
    _as({"quality": "edit", "production": "edit"})
    return answer.text


def on_page(html: str) -> tuple[str, int]:
    """What was measured, next to the band of the norm, and how many points the chart draws."""
    return (re.search(r"<td>Диапазон частот</td><td>[^<]*</td><td>([^<]*)</td>", html)[1],
            len(re.search(r'<polyline points="([^"]+)"', html)[1].split()))


def used_as_is(client) -> dict:
    """A task whose item is measured, rejected for a mark on it and let through «как есть»: its passport is issued by that decision, and
    its row in the archive names no measurement — the sheet carries its line and charts all the same."""
    _as(QUALITY)
    config = {"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}}
    task = _launch(client, _coax_card(norm=BAND, config=config, index="КБ17"), key="file-points-as-is", quantity=1)
    _hand(task, 1)
    taken = client.post("/api/production/vswr", json=_body(task, _instrument(client), sweep(), name="кб.s2p"))
    assert taken.status_code == 200, taken.text
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    rejected = _decide(client, serial_id, _pass_manual_checks(client, serial_id, _caliper(client)), "reject",
                       defect_character="Трубка-маркер", defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    _minor_defect(serial_id)
    assert _dispose(client, serial_id, "Акт 1").status_code == 200
    return task


@pytest.mark.parametrize("source", ["record", "file"], ids=["issued before", "issued now"])
@pytest.mark.parametrize("as_is", [False, True], ids=["by the measurement", "by a decision"])
def test_the_electronic_passport_repeats_the_paper_one(production_api, monkeypatch, source, as_is):  # noqa: F811
    """A passport issued by the curve of the record stays that document, and its page says the same until it is issued again. The
    sheet itself tells how it was drawn; one issued from now on has the line of the file on both."""
    client, _ = production_api
    if as_is:
        task = used_as_is(client)
        assert passport_of(client, task)["acceptance"]["concession"]
    else:
        task, _record = measured(client, sweep())
        _accept(task)
    line, shown, _chart = DRAWN[source]
    with drawing_by(monkeypatch, source):
        assert on_page(page(client, task)) == shown      # not issued yet: as it would be printed
        issued, html = paper(client, task), page(client, task)
    assert line in words(issued) and on_page(html) == shown
    assert paper(client, task) == issued and page(client, task) == html   # the same document and page, whatever the code does now
    issue_again(client, task)
    assert DRAWN["file"][0] in words(paper(client, task)) and on_page(page(client, task)) == DRAWN["file"][1]


@pytest.mark.parametrize("sheets", [("record", "record", "file"), ("record", "file", "record")], ids="-".join)
def test_the_last_issue_of_a_passport_decides_its_page(production_api, monkeypatch, sheets):  # noqa: F811
    """Issued again twice: the page says what the newest sheet says, whatever the ones before it were drawn from."""
    client, _ = production_api
    task, _record = measured(client, sweep())
    _accept(task)
    for version, source in enumerate(sheets, 1):
        with drawing_by(monkeypatch, source):
            issue_again(client, task) if version > 1 else paper(client, task)
        assert DRAWN[source][0] in words(paper(client, task)), version
        assert on_page(page(client, task)) == DRAWN[source][1], version


@pytest.mark.parametrize("source", ["record", "file"], ids=["issued before", "issued now"])
def test_a_batch_passport_draws_its_samples_from_the_file(production_api, monkeypatch, source):  # noqa: F811
    """A passport for a batch has the charts of its samples. Issued by the curve of the record it stays that document; issued now, or
    again, it draws the points judged — none above the band."""
    client, _ = production_api
    _as(QUALITY)
    config = {"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}, "otkControl": {"mode": "sample", "every": 2}}
    task = _launch(client, _coax_card(norm=BAND, config=config, index="КБ9"), key="file-points-batch", quantity=2)
    _hand(task, 2)
    taken = client.post("/api/production/vswr", json=_body(task, _instrument(client), sweep(), name="кб.s2p"))
    assert taken.status_code == 200, taken.text
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    assert _decide(client, serial_id, _pass_manual_checks(client, serial_id, _caliper(client)), "accept").status_code == 200
    drawn, draw = [], batch_passport._panel

    def panel(pdf, one, *place):
        drawn.append((len(one.points), one.points[0][0], one.points[-1][0]))
        draw(pdf, one, *place)

    def charts() -> list:
        found = drawn[:]
        drawn.clear()
        return found

    monkeypatch.setattr(batch_passport, "_panel", panel)
    with drawing_by(monkeypatch, source):
        issued = paper(client, task)
    assert charts() == [DRAWN[source][2]] * 2      # порт 1 and порт 2 of the one sample
    assert paper(client, task) == issued and charts() == []      # from the archive, nothing is drawn
    issue_again(client, task)
    assert charts() == [DRAWN["file"][2]] * 2 and (paper(client, task) == issued) is (source == "file") and charts() == []


def test_an_archived_sheet_that_cannot_be_read_counts_as_an_old_one():
    """The page of its item is drawn as before and never fails because of it."""
    assert not any(drawn_from_file(content) for content in (b"", b"%PDF-1.4 broken", b"%PDF-1.4\n%%EOF"))


def test_a_band_with_one_point_of_the_sweep_says_so(production_api):  # noqa: F811
    client, _ = production_api
    task, record = measured(client, sweep(), {**BAND, "bandMhz": [1570, 1580]})
    passport = passport_of(client, task)
    assert record["complete"] and said(passport) == ("1 точка, 1,57 ГГц – 1,58 ГГц.", "1,57 – 1,58 ГГц")
    assert "1 точка, 1,57 ГГц – 1,58 ГГц." in words(coax_passport_pdf(passport))
