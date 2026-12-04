"""T6 W5: a «по делению пары» measurement shows its method line in the passport and the public download."""
from dataclasses import replace
from uuid import uuid4

from app.modules.production.instrument_characterization import characterization
from app.modules.production.instrument_public import conclusion, public_measurement_download, public_passport
from app.modules.production.vna_dsp import TwoPort
from app.modules.production.vna_pair_split import split_info, split_mark, split_pair, split_widening
from tests.production.test_instrument_passport import instrument, measured_file, rf

HEADER = "! S2VNA Planar S50180 №123 2026-11-16T12:30:00\n! Калибровка: АКМ №456\n! Температура ВАЦ: 27 C; АКМ: 25 C\n"


def _split():
    freqs = (1e6, 1e9, 2e9)
    pair = TwoPort(freqs, (0.02 + 0j,) * 3, (0.97 + 0j,) * 3, (0.97 + 0j,) * 3, (0.03 + 0j,) * 3)
    return split_pair(pair)


def _marked():
    lines = split_mark("СИ.051", uuid4(), None, _split())
    header = HEADER + "".join(f"! {line}\n" for line in lines)
    return measured_file(header=header, name="Замер ВАЦ S50180, 16.11.2026, СИ.034, деление пары с СИ.051.s2p"), lines


def _passport(file):
    return public_passport(instrument(), rf(), characterization(file))


def _method(passport):
    return dict(conclusion(passport).lines).get("Способ", "")


def test_marked_file_shows_the_method_line_with_widened_u():
    file, _ = _marked()
    passport = _passport(file)
    info = split_info(characterization(file))
    wide = split_widening(info, passport.norm_check.limit)
    expected_vswr = f"{passport.norm_check.uncertainty + float(wide.vswr):.4f}".replace(".", ",")
    line = _method(passport)
    assert line.startswith("по делению пары с СИ.051 (оценка), U ±" + expected_vswr + " / ±")
    assert line.endswith(" дБ")
    assert float(wide.vswr) > 0 and float(wide.loss_db) > 0


def test_a_partner_of_any_category_is_named_in_the_method_line_and_the_download():
    """Renumbering 04.12.2026: the pair partner may be «ВО.051» or «ИО.002» — the method line and the downloaded
    file keep it as they kept «СИ.051»."""
    for partner in ("ВО.051", "ИО.002"):
        lines = split_mark(partner, uuid4(), None, _split())
        header = HEADER + "".join(f"! {line}\n" for line in lines)
        file = measured_file(header=header, name=f"Замер ВАЦ S50180, 16.11.2026, ВО.034, деление пары с {partner}.s2p")
        passport = _passport(file)
        assert _method(passport).startswith(f"по делению пары с {partner} (оценка)")
        assert passport.measurement.method == lines[1]
        assert f"! Способ: {lines[1]}" in public_measurement_download(file.content, passport.measurement).decode()


def test_unmarked_file_has_no_method_line_and_identical_output():
    plain = measured_file()
    passport = _passport(plain)
    assert "Способ" not in dict(conclusion(passport).lines)
    assert passport.measurement.split is None and passport.measurement.method == ""
    # a later unmarked file supersedes: the passport built from it carries no mark, whatever the earlier file said
    marked, _ = _marked()
    assert _method(_passport(marked)) and not _method(_passport(plain))
    download = public_measurement_download(plain.content, passport.measurement)
    assert b"\xd0\xa1\xd0\xbf\xd0\xbe\xd1\x81\xd0\xbe\xd0\xb1" not in download  # no «Способ» header


def test_download_keeps_only_the_russian_method_line():
    file, lines = _marked()
    passport = _passport(file)
    text = public_measurement_download(file.content, passport.measurement).decode()
    assert f"! Способ: {lines[1]}" in text
    assert "SplitPair:" not in text and "partner=" not in text
    forged = replace(passport.measurement, method="")
    assert "Способ" not in public_measurement_download(file.content, forged).decode()
