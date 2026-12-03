"""A card without «Контроль КСВН» (708К.: «не проверять», 228К.21: not set) keeps its assembly norm only at the
document level, where the ВАЦ bench and the passport read it: a refresh compares its acceptance part (limit, band,
loss limit) and issues a revision when it moves; reference-only fields never do (review #1124)."""

from copy import deepcopy

from app.modules.techcards.etk_derive import DOCUMENT_NORM_FIELD, document_diff, document_norm_line
from app.workflows.etk_refresh import norm_loss_db


def _norm(vswr=1.19, band=6000.0, **extra):
    return {"status": "ok", "reason": "", "vswrMax": vswr, "bandMhz": [1.0, band], "lengthM": 4.855,
            "cable": {"name": "RTK 031", "lossDbM": None}, "ends": [{"side": "A", "article": "59K13o-1M4A4", "maxGhz": 6.0}],
            **extra}


def _document(norm=None, operations=()):
    return {"operations": list(operations), **({"coaxVswrNorm": norm} if norm is not None else {})}


def _rows(old, new, **kwargs):
    return [item for item in document_diff(old, new, **kwargs) if item["field"] == DOCUMENT_NORM_FIELD]


def test_a_moved_limit_or_band_of_a_card_without_the_control_operation_is_a_change():
    rows = _rows(_document(_norm(1.19)), _document(_norm(1.6)))
    assert [(item["old"], item["new"]) for item in rows] == [("≤ 1,19 в 1…6000 МГц", "≤ 1,6 в 1…6000 МГц")] or \
        [(item["label"], item["operation_key"]) for item in rows] == [("Карта", "")]
    assert len(rows) == 1 and "1,19" in rows[0]["old"] and rows[0]["new"].startswith("≤ 1,6")
    band = _rows(_document(_norm(1.45, 3000.0)), _document(_norm(1.45, 6000.0)))
    assert len(band) == 1 and "3000" in band[0]["old"] and "6000" in band[0]["new"]
    undefined = _rows(_document(_norm(3.0, 15000.0)),
                      _document(_norm(None, 15000.0, status="undefined", reason="затухание кабеля …")))
    assert len(undefined) == 1 and undefined[0]["new"].startswith("не определена")


def test_reference_only_fields_never_make_a_change():
    old = _document(_norm(1.5))
    new = deepcopy(old)
    new["coaxVswrNorm"]["cable"].update(lossDbM=0.88, attenuationMax=[[800, 0.437], [3000, 0.881]])
    new["coaxVswrNorm"].update(s21Db=4.3)
    new["coaxVswrNorm"]["ends"][0].update(maxGhz=11.0, insertionLoss={"sqrt_k": 0.1, "to_ghz": 6})
    assert _rows(old, new) == []


def test_the_loss_limit_is_part_of_the_acceptance_data():
    old = _document(_norm(1.5))
    new = deepcopy(old)
    new["coaxVswrNorm"]["cable"]["attenuationMax"] = [[800, 0.437], [3000, 0.881]]
    rows = _rows(old, new, norm_loss=norm_loss_db)
    assert len(rows) == 1 and rows[0]["old"] == "≤ 1,50 в 1…6000 МГц" and "затухание ≤" in rows[0]["new"]
    assert document_norm_line(new, norm_loss_db).startswith("≤ 1,50 в 1…6000 МГц; затухание ≤ ")
    assert _rows(new, deepcopy(new), norm_loss=norm_loss_db) == []


def test_a_card_with_the_control_operation_keeps_the_operation_row_only():
    control = {"code": "coaxVswr", "title": "Контроль КСВН", "fields": {"coaxVswrNorm": _norm(1.7)}}
    old = _document(_norm(1.7), [control])
    new = deepcopy(old)
    new["coaxVswrNorm"]["vswrMax"] = 1.65
    new["operations"][0]["fields"]["coaxVswrNorm"]["vswrMax"] = 1.65
    changes = document_diff(old, new)
    assert _rows(old, new) == [] and any(item["field"] == "Норма КСВН" for item in changes)


def test_a_stored_card_without_the_key_is_not_revised_for_it():
    assert _rows(_document(None), _document(_norm(1.6))) == []
    assert _rows(_document({}), _document(_norm(1.6))) == []
