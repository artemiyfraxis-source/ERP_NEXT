"""The shared column set of a table (owner 22.10.2026): shown / hidden columns and their order, one for everyone."""

from datetime import datetime
from uuid import UUID

import pytest

from app.main import app
from app.modules.references.application import move_view_columns_first
from app.modules.references.domain import ReferenceValidationError
from app.modules.references import terminal_view
from app.modules.references.terminal_view import ACTOR, ARTICLES, VIEW, report
from app.shared.http_auth import Principal, authenticated_principal
from tests.factories import Actor
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_custom_columns import _events, _seed

VIEWS = "/api/references/column-views"
COLUMNS = [{"key": "Марка", "visible": True}, {"key": "Цвета", "visible": False}, {"key": "Полка", "visible": True}]


def test_a_saved_set_comes_back_in_order_and_replaces_the_previous_one(references_api):
    assert references_api.get(VIEWS).json() == {"views": {}, "can_edit": True}

    saved = references_api.put(f"{VIEWS}/prov:coax", json={"columns": COLUMNS})
    references_api.put(f"{VIEWS}/mat", json={"columns": [{"key": "Артикул", "visible": True}]})
    again = references_api.put(f"{VIEWS}/prov:coax", json={"columns": list(reversed(COLUMNS))})
    fetched = references_api.get(VIEWS).json()

    assert saved.status_code == 200 and saved.json()["columns"] == COLUMNS
    assert again.status_code == 200
    assert fetched["views"]["prov:coax"] == list(reversed(COLUMNS))
    assert fetched["views"]["mat"] == [{"key": "Артикул", "visible": True}]
    assert len(_events("references.column_view_saved")) == 3


def test_an_empty_list_drops_the_shared_set(references_api):
    references_api.put(f"{VIEWS}/prov:coax", json={"columns": COLUMNS})

    dropped = references_api.put(f"{VIEWS}/prov:coax", json={"columns": []})

    assert dropped.status_code == 200
    assert references_api.get(VIEWS).json()["views"] == {}


def test_a_set_needs_a_shown_column_no_repeats_and_a_plain_view_name(references_api):
    none_shown = references_api.put(f"{VIEWS}/mat", json={"columns": [{"key": "Марка", "visible": False}]})
    repeated = references_api.put(f"{VIEWS}/mat", json={"columns": [{"key": "Марка", "visible": True}, {"key": " марка ", "visible": True}]})
    bad_name = references_api.put(f"{VIEWS}/Ма рка", json={"columns": COLUMNS})

    assert none_shown.status_code == 422 and "хотя бы один" in none_shown.json()["detail"]
    assert repeated.status_code == 422 and "дважды" in repeated.json()["detail"]
    assert bad_name.status_code in (404, 422)
    assert references_api.get(VIEWS).json()["views"] == {}


def test_only_those_who_edit_the_section_change_the_set_everyone_may_read_it(references_api):
    references_api.put(f"{VIEWS}/mat", json={"columns": COLUMNS})
    actor = Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Кладовщик", department="ERP")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="viewer@example.test", roles=frozenset({"receiver"}), permissions={"erpref": "view"})

    read = references_api.get(VIEWS)
    write = references_api.put(f"{VIEWS}/mat", json={"columns": []})

    assert read.status_code == 200 and read.json()["can_edit"] is False and "mat" in read.json()["views"]
    assert write.status_code == 403
    assert "mat" in references_api.get(VIEWS).json()["views"]


def test_hiding_a_column_leaves_the_data_and_the_maps_save_keeps_the_set(references_api):
    records = _seed(references_api)

    references_api.put(f"{VIEWS}/prov:wire", json={"columns": [{"key": "Марка", "visible": True}, {"key": "Цвета", "visible": False}]})
    references_api.put("/api/references/maps", json={"suppliers": [], "countries": [], "gost_awg": []})
    after = references_api.get("/api/references/tech-operations", params={"tab": "prov"}).json()["records"]

    assert [r["fields"] for r in after] == [r["fields"] for r in records]
    assert "prov:wire" in references_api.get(VIEWS).json()["views"]


# --- «Терминалы»: the article first in the shared set too (owner 28.12.2026) ---

REEL, BAG = "Артикул контакта (REEL)", "Артикул контакта (BAG)"
# the set production had on 28.12.2026: a person's own, «До AWG» before «От AWG»; «-» — hidden
SAVED = [{"key": key.removeprefix("-"), "visible": not key.startswith("-")} for key in (
    "-Тип разъема", "Производитель", "-Product Name", "-Series", "Шаг разьема", "Тип контакта", REEL, BAG, "До AWG", "От AWG",
    "От мм2", "До мм2", "Диаметр изоляции от, мм", "Диаметр изоляции до, мм", "Длина зачистки, мм", "Аппликатор", "__crimp", "-__awg",
    "-Пневма Автомат", "-ОТР", "-С зачисткой", "L+", "L-", "-Высота обжима проводника , мм", "-Высота обжима изоляции, мм",
    "-Усилие обрыва контакта, N", "Материал контакта", "Максисмальная сила тока, А", "Ссылка на DATASHEET на сайте производителя",
    "-Источник высоты обжима", "-Источник L-", "-__source")]
MOVED = [*SAVED[6:8], *SAVED[:6], *SAVED[8:]]


def _article_first(dry_run=False, view=VIEW):
    return move_view_columns_first(view, ARTICLES, ACTOR, datetime(2026, 12, 28, 10, 0), app.state.references_uow_factory(), dry_run=dry_run)


def test_the_articles_go_first_and_the_rest_of_the_shared_set_stays(references_api):
    references_api.put(f"{VIEWS}/ter", json={"columns": SAVED})
    others = {"lug:article-v2": COLUMNS, "coax": COLUMNS}
    for view, columns in others.items():
        references_api.put(f"{VIEWS}/{view}", json={"columns": columns})
    saves = len(_events("references.column_view_saved"))

    assert _article_first(dry_run=True) == (SAVED, MOVED)
    assert references_api.get(VIEWS).json()["views"] == {"ter": SAVED, **others}  # a dry run writes nothing
    assert len(_events("references.column_view_saved")) == saves

    assert _article_first() == (SAVED, MOVED)
    assert references_api.get(VIEWS).json()["views"] == {"ter": MOVED, **others}
    assert [item["key"] for item in MOVED if item["visible"]][:4] == [REEL, BAG, "Производитель", "Шаг разьема"]
    assert len(_events("references.column_view_saved")) == saves + 1

    assert _article_first() == (MOVED, MOVED)  # a repeat changes nothing, not even the journal
    assert len(_events("references.column_view_saved")) == saves + 1


def test_a_set_by_the_schema_keys_and_without_the_bag_article_is_moved_too(references_api):
    references_api.put(f"{VIEWS}/ter", json={"columns": [{"key": "terManufacturer", "visible": True}, {"key": "terArticle", "visible": True}]})
    _before, after = _article_first()
    assert [item["key"] for item in after] == ["terArticle", "terManufacturer"]
    assert references_api.get(VIEWS).json()["views"]["ter"] == after


def test_no_shared_set_writes_nothing_and_a_set_without_the_article_is_refused(references_api):
    references_api.put(f"{VIEWS}/mat", json={"columns": COLUMNS})
    saves = len(_events("references.column_view_saved"))
    assert _article_first() == ([], [])
    with pytest.raises(ReferenceValidationError, match="нет столбца"):
        _article_first(view="mat")
    assert references_api.get(VIEWS).json()["views"] == {"mat": COLUMNS}
    assert len(_events("references.column_view_saved")) == saves


def test_the_command_says_what_was_and_what_will_be():
    dry = report(SAVED, MOVED, applied=False)
    assert dry.index("Было:") < dry.index("Станет:") and "   1. показан  Артикул контакта (REEL)" in dry and "скрыт    Series" in dry
    assert dry.endswith("Пробный запуск, ничего не записано. Записать — с ключом --apply.")
    assert report(SAVED, MOVED, applied=True).endswith("Записано.")
    assert report(MOVED, MOVED, applied=True).startswith("Артикул уже стоит первым, ничего не записано.")
    assert "нет общего вида" in report([], [], applied=True)


def test_the_command_writes_only_with_its_key(references_api, monkeypatch, capsys):
    references_api.put(f"{VIEWS}/ter", json={"columns": SAVED})
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    monkeypatch.setattr(terminal_view, "build_references_uow_factory", lambda _engine: app.state.references_uow_factory)
    terminal_view.main([])
    assert "Пробный запуск" in capsys.readouterr().out and references_api.get(VIEWS).json()["views"]["ter"] == SAVED
    terminal_view.main(["--apply"])
    assert "Записано." in capsys.readouterr().out and references_api.get(VIEWS).json()["views"]["ter"] == MOVED
