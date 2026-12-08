"""The Godex driver prints the label width less 51 dots (36 left, compensated by the agent, 15 right): a text zone beyond it is
refused when the profile is saved or a label is previewed, not label by label at the printer (prod 08.12.2026, 100×20)."""
from dataclasses import replace
from uuid import UUID

import pytest

from app.main import app
from app.modules.warehouse.marking_profiles import MarkingProfileRow
from app.modules.warehouse.marking_render import Geometry, Rect, presets
from app.shared.http_auth import authenticated_principal
from app.workflows.marking_labels import check_printable_area, printable_area_problem, printable_width_mm
from app.modules.warehouse.devices import PrinterRow
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_marking_labels import BASE, marking  # noqa: F401


def label(*, second_x: float, width: float = 34, rotation: int = 0, feed: str = "height") -> Geometry:
    """The 100×20 flag of the prod failure: zone 2 starts at 64,7 mm."""
    return Geometry(width_mm=100, height_mm=20, rotation=rotation, feed_direction=feed,
                    zones=[Rect(x=12.7, y=1, width=width, height=18), Rect(x=second_x, y=1, width=width, height=18)],
                    peel=True)


def test_a_zone_to_98_7_mm_on_a_100_mm_label_is_refused_with_both_limits_named():
    problem = printable_area_problem(label(second_x=64.7))
    assert problem == ("Текстовая зона «Текст 2» выходит за правый край печати: до 98,7 мм, принтер печатает до 95,7 мм — "
                       "уменьшите ширину или сдвиньте")
    with pytest.raises(ValueError, match="Текст 2"):
        check_printable_area(label(second_x=64.7))


def test_a_zone_to_94_7_mm_is_accepted_and_the_limit_itself_is_printable():
    assert printable_area_problem(label(second_x=60.7, width=30)) is None
    assert round(printable_width_mm(label(second_x=60.7, width=30)), 2) == 95.68
    # 95,7 mm is 1130 dots: exactly the last printable dot; 95,8 mm is one dot beyond.
    assert printable_area_problem(label(second_x=65.7, width=30)) is None
    assert printable_area_problem(label(second_x=65.8, width=30)) is not None


def test_the_first_zone_is_named_when_it_is_the_one_beyond_the_edge():
    geometry = Geometry(width_mm=60, height_mm=15, zones=[Rect(x=30, y=1, width=29, height=12)])
    assert "«Текст 1»" in printable_area_problem(geometry)


def test_a_turned_raster_is_not_judged_on_the_label_axes():
    assert printable_area_problem(label(second_x=64.7, rotation=90)) is None
    assert printable_area_problem(label(second_x=64.7, feed="width")) is None


def test_the_flag_preset_is_printable():
    assert printable_area_problem(presets()[-1][2]) is None


def edit_rights():
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})


def test_saving_a_profile_with_an_unprintable_zone_is_a_422_and_a_printable_one_is_saved(marking):
    client, factory, payload, *_ = marking
    edit_rights()
    path = BASE + "/profiles/" + payload["profile_id"]
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": label(second_x=64.7).model_dump()})
    assert response.status_code == 422, response.text
    assert "выходит за правый край печати: до 98,7 мм, принтер печатает до 95,7 мм" in response.json()["detail"]
    with factory() as uow:
        assert uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).version == 1
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": label(second_x=60.7, width=30).model_dump()})
    assert response.status_code == 200, response.text


def test_a_preview_of_a_stored_unprintable_profile_is_refused_before_anything_is_queued(marking):
    client, factory, payload, *_ = marking
    with factory() as uow:
        uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).geometry = label(second_x=64.7).model_dump()
        uow.commit()
    response = client.post(BASE + "/preview", json=payload)
    assert response.status_code == 422, response.text
    assert "«Текст 2» выходит за правый край печати" in response.json()["detail"]


def test_creating_a_profile_with_an_unprintable_zone_is_refused(marking):
    client, _factory, _payload, _task, _card, equipment_id, _ = marking
    edit_rights()
    response = client.post(f"{BASE}/machines/{equipment_id}/profiles", json={"name": "100×20", "geometry": label(second_x=64.7).model_dump()})
    assert response.status_code == 422 and "правый край печати" in response.json()["detail"]
    ok = client.post(f"{BASE}/machines/{equipment_id}/profiles", json={"name": "100×20", "geometry": label(second_x=60.7, width=30).model_dump()})
    assert ok.status_code == 200, ok.text


def test_a_queue_with_another_driver_is_not_judged_by_the_godex_margins(marking):
    client, factory, payload, *_ = marking
    edit_rights()
    with factory() as uow:
        uow.session.get(PrinterRow, ("godex-pc", "Godex EZ2350i")).driver = "TSC TTP-244"
        uow.commit()
    response = client.put(BASE + "/profiles/" + payload["profile_id"], json={"version": 1, "calibrated": True, "geometry": label(second_x=64.7).model_dump()})
    assert response.status_code == 200, response.text
