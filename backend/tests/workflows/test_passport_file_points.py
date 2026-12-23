"""The passport of a КБ prints what the file of its measurement holds: how many points were judged and which band they cover
(coordinator, 23.12.2026). It took both from the picture of the curve kept for the lists — at most 500 points of the whole sweep —
and said «306 точек, замер 28 МГц – 11,034 ГГц из полосы нормы 1,0 МГц – 11 ГГц» of a full sweep of the instrument grid."""

import math

import pytest

from app.modules.production.infrastructure import SqlAlchemyVswrRepository
from app.modules.production.vswr import TRACE_LIMIT
from app.workflows import coax_public_passport as public_api, coax_vswr_api
from app.workflows.coax_passport_pdf import calibration_text, chart_panels, loss_series, peak, vswr_series
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_pdf import TEST_SECRET, _accept, _text
from tests.workflows.test_coax_vswr_api import NORM, _as, _body, _card, _confirm_held, _hold, _instrument, _launch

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


def test_a_decision_of_the_controller_is_printed_by_its_file(production_api):  # noqa: F811
    """The row of a decision keeps the file and one curve, as a record from before 0182 does — no curves of its own to count."""
    client, _ = production_api
    task, _record = measured(client, sweep())
    _hold(task)
    decided = _confirm_held(task)
    passport = passport_of(client, task)
    check, = passport["checks"]
    assert check["measurement"]["id"] == str(decided.id) and check["measurement"]["traces"] == []
    assert said(passport) == ("1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц")
    (label, points), = vswr_series(check)
    assert label == "КСВН" and (points[0][0], points[-1][0]) == (1.0, 10998.389)


def test_a_file_that_cannot_be_read_leaves_the_passport_as_it_was(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task, _record = measured(client, sweep())
    monkeypatch.setattr(SqlAlchemyVswrRepository, "samples", lambda *_args: {})
    monkeypatch.setattr(SqlAlchemyVswrRepository, "file", lambda *_args: ("кб.s2p", b"no measurement"))
    passport = passport_of(client, task)
    assert "judged" not in passport["checks"][0] and said(passport)[0].startswith("306 точек, замер ")


def test_an_issued_passport_stays_the_document_it_was(production_api, monkeypatch):  # noqa: F811
    """Its PDF comes from the archive, byte for byte: the new line is for passports issued from now on."""
    client, _ = production_api
    task, _record = measured(client, sweep())
    _accept(task)
    url = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf"
    with monkeypatch.context() as before:
        before.setattr(coax_vswr_api, "_judged", lambda *_args: None)   # as it was issued until now
        issued = client.get(url)
    assert issued.status_code == 200, issued.text
    assert "306 точек, замер" in " ".join(_text(issued.content).replace("\u00a0", " ").split())
    assert client.get(url).content == issued.content
    assert said(passport_of(client, task))[0] == "1223 точки, 1,0 МГц – 11 ГГц."
