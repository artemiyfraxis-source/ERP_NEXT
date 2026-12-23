"""The one band rule of a stand adapter (`adapter_band`), shared by the VNA bench and the КБ measurement plan."""

import pytest

from app.modules.production.adapter_band import (adapter_band, band_points, band_text, correction_sweeps, correction_ways,
                                                 file_corrects, pooled_file_text)
from app.modules.production.instrument_norms import Norm, Segment, norm_by_id

MHZ, GHZ = 1e6, 1e9
BAND = (1 * MHZ, 6 * GHZ)


def norm(from_ghz, to_ghz, reference="Норма"):
    return Norm(reference, "тест", from_ghz, (Segment(to_ghz, 1.2),))


def test_a_file_or_a_norm_over_the_whole_band_covers_it():
    assert adapter_band(BAND, file_hz=(1 * MHZ, 18 * GHZ)).source == "файл"
    assert adapter_band(BAND, norm=norm(0, 18)).source == "норма"
    # together: the file below 1 ГГц, the norm above 0,5 ГГц
    both = adapter_band(BAND, file_hz=(1 * MHZ, 1 * GHZ), norm=norm(0.5, 18))
    assert both.covered and both.source == "файл и норма" and both.gap_hz is None
    assert adapter_band(BAND, corrected=True).source == "поправка"   # a corrected adapter is not asked further


def test_mil_55339_norm_from_half_a_gigahertz_leaves_the_low_end_uncovered():
    judged = adapter_band(BAND, norm=norm_by_id("mil-55339-55"))
    assert not judged.covered and judged.gap_hz == (1 * MHZ, 0.5 * GHZ - 1) and judged.first_gap_hz == 1 * MHZ
    assert judged.gap_text == "1 МГц–0,5 ГГц"
    assert judged.text == ("ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма "
                           "MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц — вклад перехода в КСВН не оценить, "
                           "охарактеризуйте переход (СТО п. 12.5.2)")
    # a file from 0,5 ГГц does not help either
    filed = adapter_band(BAND, file_hz=(0.5 * GHZ, 18 * GHZ), norm=norm_by_id("mil-55339-55"))
    assert not filed.covered and "файл замера — 0,5–18 ГГц" in filed.text and filed.gap_text == "1 МГц–0,5 ГГц"


def test_a_norm_that_stops_below_the_top_leaves_the_high_end_uncovered():
    judged = adapter_band((1 * MHZ, 26.5 * GHZ), norm=norm(0, 18, "ESCC"))
    assert not judged.covered and judged.gap_text == "18–26,5 ГГц" and judged.first_gap_hz == 18 * GHZ + 1
    assert "норма ESCC — 0–18 ГГц" in judged.text and "не покрыто 18–26,5 ГГц" in judged.text


def test_exact_edges_are_covered_and_one_hertz_more_is_not():
    assert adapter_band(BAND, norm=norm(0.001, 6)).covered
    assert adapter_band(BAND, file_hz=BAND).covered
    assert not adapter_band((1 * MHZ, 6 * GHZ + 3), file_hz=BAND).covered          # beyond the 1 Гц tolerance
    assert adapter_band((1 * MHZ, 6 * GHZ + 1), file_hz=BAND).covered              # within it
    # file and norm that just meet leave no hole
    assert adapter_band(BAND, file_hz=(1 * MHZ, 0.5 * GHZ), norm=norm(0.5, 18)).covered


def test_on_the_bench_grid_only_swept_points_count():
    points = tuple(1 * MHZ + i * (6 * GHZ - 1 * MHZ) / 100 for i in range(101))
    judged = adapter_band(BAND, norm=norm_by_id("mil-55339-55"), points=points)
    assert not judged.covered and judged.first_gap_hz == 1 * MHZ and judged.gap_text == "1 МГц–0,5 ГГц"
    assert judged.text == adapter_band(BAND, norm=norm_by_id("mil-55339-55")).text     # the plan says the same
    # a hole between two swept points is not seen by the bench
    hole = dict(file_hz=(1 * MHZ, 3.001 * GHZ), norm=norm(3.06, 18))          # swept: 3000,5 and 3060,49 МГц
    assert adapter_band(BAND, points=points, **hole).covered and not adapter_band(BAND, **hole).covered


def test_a_pooled_card_file_belongs_to_no_piece():
    pooled = adapter_band(BAND, file_hz=(1 * MHZ, 18 * GHZ), quantity=3)
    assert not pooled.covered and "файл карточки на 3 шт. не привязан к экземпляру, норма не назначена" in pooled.text
    assert adapter_band(BAND, file_hz=(1 * MHZ, 18 * GHZ), norm=norm(0, 18), quantity=3).source == "норма"
    assert not file_corrects((1 * MHZ, 18 * GHZ), BAND, quantity=3)
    assert pooled_file_text(3) == ("карточка на 3 шт.: файл характеристики не привязан к экземпляру — замер без "
                                   "поправки или привяжите файл к экземпляру (заведите экземпляр отдельной карточкой)")


def test_a_file_corrects_as_the_bench_resamples_it():
    assert file_corrects((1 * MHZ, 18 * GHZ), BAND)
    assert file_corrects((10 * MHZ, 18 * GHZ), BAND)            # the first point held down to 1 МГц
    assert not file_corrects((11 * MHZ, 18 * GHZ), BAND)
    assert not file_corrects((1 * MHZ, 5 * GHZ), BAND)          # never above the file's last point
    assert not file_corrects(None, BAND)


def test_a_file_corrects_the_whole_sweep_or_its_points_in_the_band():
    """The grid of the shop has no point at 11 ГГц: 10 998,389 and 11 007,388 МГц. The file of a TNC adapter ends at the former."""
    grid = tuple(1 * MHZ + i * (18 * GHZ - 1 * MHZ) / 2000 for i in range(2001))
    band = (1 * MHZ, 11 * GHZ)
    inside = band_points(grid, band)
    assert inside == grid[:1223] and inside[-1] == pytest.approx(10998.389 * MHZ)
    assert band_points((band[0] - 0.4, band[0] - 0.6, band[1] + 0.4, band[1] + 0.6), band) == (band[0] - 0.4, band[1] + 0.4)
    assert correction_sweeps((1 * MHZ, 18 * GHZ), grid, band) == [grid, inside]      # the better one first
    assert correction_sweeps((1 * MHZ, inside[-1]), grid, band) == [inside]
    assert correction_sweeps((10 * MHZ, inside[-1]), grid, band) == [inside]         # the first point held down to 1 МГц
    assert correction_sweeps((1 * MHZ, inside[-2]), grid, band) == []                # one point short: never continued
    assert correction_sweeps((11 * MHZ, 18 * GHZ), grid, band) == []                 # begins inside the band
    assert correction_sweeps((11 * MHZ, 18 * GHZ), grid, (100 * MHZ, 11 * GHZ)) == [band_points(grid, (100 * MHZ, 11 * GHZ))]
    assert correction_sweeps((1 * MHZ, 18 * GHZ), grid, band, quantity=3) == [] == correction_sweeps(None, grid, band)
    # One point of the grid in a customer's band is not a file: only the whole sweep is left. Two are.
    one, two = (1570 * MHZ, 1580 * MHZ), (1570 * MHZ, 1590 * MHZ)
    assert band_points(grid, one) == (pytest.approx(1575.9125 * MHZ),) and len(band_points(grid, two)) == 2
    assert correction_sweeps((1 * MHZ, inside[-1]), grid, one) == [] and correction_ways(grid, one) == [grid]
    assert correction_sweeps((1 * MHZ, 18 * GHZ), grid, one) == [grid]
    assert correction_sweeps((1 * MHZ, inside[-1]), grid, two) == [band_points(grid, two)]
    # A КБ in its own session is swept to the very ends of its band: that same file does not reach the upper one.
    assert correction_sweeps((1 * MHZ, 11 * GHZ), band, band) == [band] and correction_sweeps((1 * MHZ, inside[-1]), band, band) == []


def test_band_text_writes_one_unit_once():
    assert band_text(1 * MHZ, 0.5 * GHZ) == "1 МГц–0,5 ГГц"
    assert band_text(0.5 * GHZ, 18 * GHZ) == "0,5–18 ГГц"
    assert band_text(1 * MHZ, 10 * MHZ) == "1–10 МГц"
