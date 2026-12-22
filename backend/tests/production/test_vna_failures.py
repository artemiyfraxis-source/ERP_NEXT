"""What a failed command of the VNA bench means (`vna_failures`): the real texts of agents and Windows of 11–12.2026."""

import pytest

from app.modules.production import vna_failures as failures

UNSENT = [
    "ВАЦ: The operation has timed out.", "ВАЦ: Время ожидания операции истекло", "ВАЦ: Время ожидания завершения операции истекло.",
    "ВАЦ: The underlying connection was closed: An unexpected error occurred on a send.",
    "ВАЦ: Базовое соединение закрыто: Непредвиденная ошибка при передаче.",
    "ВАЦ: The remote server returned an error: (502) Bad Gateway.",
    "ВАЦ: Удаленный сервер возвратил ошибку: (502) Недопустимый шлюз.", "ВАЦ: Unable to connect to the remote server",
    "ВАЦ: Невозможно разрешить удаленное имя: 'erp'", "ВАЦ: The request was aborted: Could not create SSL/TLS secure channel."]
UNKNOWN = [
    "", None, "Ответ ВАЦ потерян; требуется остановка и восстановление",
    "ВАЦ не ответил за 45 с на «apply_screen» (последний вызов COM: get DISPlay.WINDow(1).SPLit); результат неизвестен — нажмите «Повторить»",
    "ВАЦ: выполнение прервано; результат неизвестен, требуется восстановление", "ВАЦ: агент перезапущен; выполнение неизвестно",
    "ВАЦ: команда отменена сервером; прежний исполнитель остановлен"]
REFUSED = [
    "ВАЦ: The property 'STATe' cannot be found on this object. Verify that the property exists and can be set.",
    "ВАЦ: ВАЦ: проверка чтением не совпала: CALCulate(1).SELected.LIMit.DATA", "ВАЦ: ACM Auto-Orientation Error",
    "ВАЦ: АКМ не подключён к USB ПК ВАЦ — подключите АКМ и нажмите «Восстановить»", "ВАЦ: определение набора в ERP не соответствует манифесту станции",
    "ВАЦ: The remote server returned an error: (409) Conflict.", "ВАЦ: команда больше не владеет прибором или шагом сессии"]


def test_the_texts_of_the_last_month_are_read_right():
    assert [failures.outcome(e) for e in UNSENT] == [failures.UNSENT] * len(UNSENT)
    assert [failures.outcome(e) for e in UNKNOWN] == [failures.UNKNOWN] * len(UNKNOWN)
    assert [failures.outcome(e) for e in REFUSED] == [failures.REFUSED] * len(REFUSED)
    new = "ВАЦ: ERP не ответил агенту (попыток: 3 за 27 с) — команда на прибор не отправлялась\nThe operation has timed out."
    assert failures.outcome(new) == failures.UNSENT
    assert failures.outcome("ВАЦ: прежняя COM-операция могла продолжиться; перезапустите S2VNA и выполните восстановление сессии в ERP"
                            ) == failures.RESTART


@pytest.mark.parametrize("op", ["prepare", "apply_profile", "begin_calibration", "acm_calibrate", "save_calibration", "device_status",
                                "apply_screen", "capture", "store_memory", "read_kit", "release", "abort", "restore"])
def test_the_table_never_ends_a_session_over_a_command_the_instrument_did_not_get(op):
    assert failures.follow_up(op, UNSENT[0], reissued=0) == failures.REISSUE
    assert failures.follow_up(op, UNSENT[0], reissued=1) == failures.REISSUE
    after = failures.follow_up(op, UNSENT[0], reissued=failures.REISSUES)
    # A stop that did not get through is stopped again; anything else is repeated by the operator.
    assert after == (failures.STOP if op in ("abort", "restore") else failures.RETRY)


def test_the_table_of_answers():
    said, lost = REFUSED[3], UNKNOWN[3]
    for op in ("apply_screen", "capture", "device_status", "store_memory"):
        assert failures.follow_up(op, said) == failures.follow_up(op, lost) == failures.RETRY
    assert failures.follow_up("apply_screen", said, sweeps=True) == failures.PLAIN_SCREEN
    assert failures.follow_up("apply_screen", lost, sweeps=True) == failures.RETRY   # the simulator's state is unknown: no sweep
    for op in ("begin_calibration", "acm_calibrate", "save_calibration", "read_kit"):
        assert failures.follow_up(op, said) == failures.LEAVE and failures.follow_up(op, lost) == failures.STOP
    assert failures.follow_up("device_status", said, calibration=True) == failures.LEAVE
    assert failures.follow_up("device_status", lost, calibration=True) == failures.RETRY   # a finished ACM calibration is read again
    for op in ("prepare", "apply_profile", "release", "abort", "restore"):
        assert failures.follow_up(op, said) == failures.follow_up(op, lost) == failures.STOP
    # The profile written before a recalibration: refused — the session stays open; its outcome unknown — a stop.
    assert failures.follow_up("apply_profile", said, calibration=True) == failures.LEAVE
    assert failures.follow_up("apply_profile", lost, calibration=True) == failures.STOP
    assert failures.follow_up("apply_screen", "ВАЦ: прежняя COM-операция могла продолжиться") == failures.STOP


@pytest.mark.parametrize("error", [e for e in (*UNSENT, *UNKNOWN, *REFUSED) if e])
@pytest.mark.parametrize("op", ["apply_screen", "acm_calibrate"])
def test_no_raw_text_reaches_the_banner(op, error):
    text = failures.operator_text(op, error, "экран ERP на приборе", calibrated=True, retry=True)
    for word in ("timed out", "property", "SELected", "DISPlay", "Orientation", "«Восстановить»", "(502)", "HTTP", "ВАЦ: "):
        assert word not in text, text
    assert text.endswith(("«Повторить».", "она цела на приборе."))


def test_what_the_operator_reads():
    assert failures.operator_text("apply_screen", UNSENT[0], "экран ERP на приборе", calibrated=True, retry=True) == (
        "Команда не дошла до ВАЦ — ПК не получил ответ ERP. Прибор не тронут, калибровка действует. Нажмите «Повторить».")
    assert failures.operator_text("begin_calibration", UNSENT[0], "подготовка калибровки", retry=True).startswith(
        "Команда не дошла до ВАЦ — ПК не получил ответ ERP. Прибор не тронут. Нажмите")
    assert failures.reason(REFUSED[3]) == "АКМ не подключён к USB ПК ВАЦ — подключите АКМ"
    assert failures.reason(REFUSED[2]).startswith("АКМ не определил, какой порт к какому кабелю подключён")
    assert failures.reason(REFUSED[0]) == "прибор вернул ошибку"
    assert failures.operator_detail(REFUSED[0]).startswith("The property 'STATe'")
    assert failures.operator_detail("ВАЦ: определение набора в ERP не соответствует манифесту станции") is None   # the banner says it all
    assert failures.operator_detail("ВАЦ: профиль или сетка частот изменены после настройки из ERP (SENSe(1).SWEep.POINts)").endswith("POINts)")
    assert failures.operator_text("capture", "ВАЦ: профиль или сетка частот изменены после настройки из ERP (SENSe(1).SWEep.POINts)", "развёртка",
                                  retry=True) == "Шаг «развёртка» не выполнен: профиль или сетка частот изменены после настройки из ERP. Нажмите «Повторить»."
