"""Папка КД по номеру проекта на Диске: структура «!Кабели» → заказчик → проект, свёртка «718К.» ≡ «718К.1»."""

from datetime import datetime
from uuid import UUID

from app.main import app
from app.modules.requests.google_drive import DriveEntry
from app.workflows import kd_folder_search as search
from tests.factories import Actor
from tests.techcards.test_kitset_api import _load, kitset_api  # noqa: F401 — fixture

DIR = search.FOLDER_MIME_TYPE
NOW = datetime(2026, 12, 4, 10, 0)
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000009"), name="папки по номеру проекта", department="")

TREE = {
    "root": [("c394", "394К. АО \"ДИАКОН-ДС\""), ("c683", "683К. АО \"НПО \"Обуховский завод\""), ("t787", "787К. ООО \"ПТИЦ\""),
             ("c35", "35К. АО \"ВНИИР-Прогресс\""), ("c718", "718К. Заказчик"), ("a900", "900К. Один"), ("b900", "900К. Два"),
             ("x853", "853К."), ("c999", "999К. Другая база")],
    "c394": [("p394_10", "394К.10"), ("p394_1", "394К.1")],
    "c683": [("p683_3", "683К.3")],
    "t787": [("kd787", "КД")],
    "c35": [("s35m", "35К.М")],
    "s35m": [("p35m34", "35К.М.34")],
    "c718": [("p718", "718К.1")],
    "a900": [("d900", "900К.5")], "b900": [("e900", "900К.5")],
}


class FakeReader:
    def __init__(self, tree=TREE):
        self.tree, self.asked = tree, []

    def list_folder(self, folder_id):
        self.asked.append(folder_id)
        return [DriveEntry(i, n, DIR, "") for i, n in self.tree.get(folder_id, [])] + [DriveEntry("f" + folder_id, "ТЗ.pdf", "application/pdf", "")]


def find(number, reader=None):
    return search.find_project_folder(reader or FakeReader(), number, "root")


def test_project_inside_customer_folder():
    result = find("394К.10")
    assert result.folder.id == "p394_10" and result.folder.path == "394К. АО \"ДИАКОН-ДС\"/394К.10"
    assert result.folder.url == "https://drive.google.com/drive/folders/p394_10"


def test_one_version_project_is_the_top_folder_and_other_bases_are_not_listed():
    reader = FakeReader()
    assert find("787К.1", reader).folder.id == "t787" and find("787К", reader).folder.id == "t787"
    assert "c394" not in reader.asked and "c999" not in reader.asked


def test_depth_three_subseries():
    assert find("35К.М.34").folder.path.endswith("35К.М/35К.М.34")


def test_fold_718_dot_equals_718_1_and_inner_project_beats_its_customer_container():
    assert find("718К.").folder.id == "p718"
    assert find("394К.1").folder.id == "p394_1"


def test_ambiguity_and_not_found_never_guess():
    many = find("900К.5")
    assert many.folder is None and many.reason.startswith("несколько папок")
    gone = find("394К.77")
    assert gone.folder is None and gone.reason == "не найдена"
    assert find("не номер").folder is None


def test_depth_is_limited_to_three_levels():
    tree = {"root": [("a", "50К.")], "a": [("b", "50К.А")], "b": [("c", "50К.А.Б")], "c": [("d", "50К.А.Б.В")]}
    assert find("50К.А.Б", FakeReader(tree)).folder.id == "c"
    assert find("50К.А.Б.В", FakeReader(tree)).folder is None


def test_empty_root_means_off():
    reader = FakeReader()
    result = search.find_project_folder(reader, "394К.10", "")
    assert result.folder is None and result.reason == search.OFF and reader.asked == []


def _folder():
    with app.state.techcards_uow_factory() as uow:
        return uow.kitsets.get("708К.4").folder_url


def _run(reader, **options):
    return search.run(app.state.techcards_uow_factory, app.state.production_uow_factory, lambda: reader, ACTOR, NOW,
                      options.pop("root", "root"), **options)


TREE_708 = {"root": [("c708", "708К. Сенит")], "c708": [("p708", "708К.4")]}


def test_cli_dry_run_writes_nothing_then_fill_writes_only_empty(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    text, code = _run(FakeReader(TREE_708), fill=False)
    assert code == 0 and "708К.4 → 708К. Сенит/708К.4" in text and "ничего не записано" in text and not _folder()
    text, _code = _run(FakeReader(TREE_708), fill=True, projects=["708К.4"])
    assert "Записано папок: 1" in text and _folder() == "https://drive.google.com/drive/folders/p708"
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    reader = FakeReader({"root": [("c708", "708К. Сенит")], "c708": [("other", "708К.4")]})
    text, _code = _run(reader, fill=True)
    assert "Проектов без папки: 0" in text and reader.asked == []
    assert _folder().endswith("p708") and client.get("/api/techcards/kitsets/708К.4").json()["version"] == version


def test_fill_keeps_a_hand_set_folder_even_if_it_appears_between_read_and_write(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    client.put("/api/techcards/kitsets/708К.4/folder", json={"url": "http://server/projects/708"})
    from app.workflows.folders_from_calc import save_folder

    save_folder(app.state.techcards_uow_factory, app.state.production_uow_factory, "708К.4", "https://x/y", ACTOR, NOW,
                only_if_empty=True)
    assert _folder() == "http://server/projects/708"


def test_cli_with_empty_root_is_off(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    text, code = _run(FakeReader(TREE_708), fill=True, root="")
    assert code == 0 and "выключен" in text and not _folder()
