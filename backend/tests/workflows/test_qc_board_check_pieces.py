"""Деталь проверки ВАЦ (мера, перемычка, контрольный переход) — не изделие: сколько бы её ни мерили на стенде, на доске ОТК, в
«Браке и доработке» и в счёте дня её нет. Отказ мерить изделие, пока деталь на кабелях, — `vna_bench_checks.refuse_a_piece`."""

from tests.workflows.test_vna_bench_api import capture, env, production_api, tokens_api  # noqa: F401
from tests.workflows.test_vna_bench_checks import begin, check_of, measuring, press, repeat  # noqa: F401


def _otk(env):  # noqa: F811
    client = env["admin"]
    board = client.get("/api/production/qc/board")
    rejections = client.get("/api/production/qc/rejections")
    assert board.status_code == 200 and rejections.status_code == 200, (board.text, rejections.text)
    return {key: board.json()[key] for key in ("groups", "projects", "today", "batch_history", "workshop_defects")}, rejections.json()


def test_a_piece_of_a_check_never_becomes_an_item_of_the_otk_board(measuring):  # noqa: F811
    before = _otk(measuring)
    begin(measuring)
    press(measuring, wrong={"thru"})
    assert check_of(measuring)["status"] == "failed"
    assert _otk(measuring) == before        # негодная деталь — не брак изделия
    repeat(measuring, "thru")
    press(measuring)
    assert check_of(measuring)["status"] == "passed"
    assert _otk(measuring) == before
