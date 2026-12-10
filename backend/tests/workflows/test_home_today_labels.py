from pathlib import Path

import app.workflows.home_today_api as home_today_api


def test_every_deed_button_is_a_verb_not_a_bare_open():
    """«Мои дела»: у каждой строки своя кнопка по делу, без одинакового «Открыть» (10.12)."""
    assert '"Открыть"' not in Path(home_today_api.__file__).read_text(encoding="utf-8")
