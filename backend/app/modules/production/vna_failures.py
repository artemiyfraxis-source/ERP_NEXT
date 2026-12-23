"""A failed command of the VNA bench: did it reach the instrument, what happens next, what the operator is told.

СИ.002, 22.12.2026: five commands failed with «ВАЦ: The operation has timed out.». The words are a .NET web request's:
the agent asks ERP for the session before every command and got no answer within 10 s — the instrument was never called.
The session treated it like a lost answer of the instrument, and the button next to «Повторить» stopped the session and
erased a valid calibration. Almost every failed command of the 30 days before had ended in such a stop.

The rule since then: a slow or failed command never costs the calibration. `outcome` reads the agent's text, `follow_up`
is the one table of what the server does, `operator_text` the sentence on the screen. Pure: no session, no database.
"""

from __future__ import annotations

import re

# ---- what became of the command ------------------------------------------------------------------------------------------

UNSENT = "unsent"          # the agent never called the instrument
REFUSED = "refused"        # the agent or S2VNA answered with an error: its own clean-up ran, the outcome is known
UNKNOWN = "unknown"        # the agent was stopped inside S2VNA, or its answer never came
RESTART = "restart"        # S2VNA may still be busy with an earlier operation: only its restart helps

# Agent ≥ 2.16.0 says it in words (`Get-VnaCommandStatus` of agent.ps1), the raw text on the next line.
UNSENT_MARK = "команда на прибор не отправлялась"
# Agents before 2.16.0 pass the web request's own message on, in the language of the PC. Only the lease check makes a web
# request inside a command (a failed download of an adapter network is a note, never an error), so these texts mean the
# instrument was not called. HTTP 4xx is an answer of ERP, not a broken connection.
_WEB_ERROR = re.compile(
    r"the operation has timed out|unable to connect to the remote server|remote name could not be resolved"
    r"|underlying connection was closed|the request was aborted|connection was closed unexpectedly"
    r"|remote server returned an error: \(5\d\d\)"
    r"|время ожидания (?:завершения )?операции истекло|невозможно соединиться с удал[её]нным сервером"
    r"|невозможно разрешить удал[её]нное имя|базовое соединение закрыто|запрос был прерван"
    r"|соединение было неожиданно закрыто|удал[её]нный сервер возвратил ошибку: \(5\d\d\)", re.IGNORECASE)
_RESTART = re.compile(r"могла продолжиться", re.IGNORECASE)
_UNKNOWN = re.compile(r"неизвест|исполнитель остановлен|ответ ВАЦ потерян", re.IGNORECASE)


def outcome(error: str | None) -> str:
    text = error or ""
    if UNSENT_MARK in text or _WEB_ERROR.search(text):
        return UNSENT
    if _RESTART.search(text):
        return RESTART
    return UNKNOWN if not text or _UNKNOWN.search(text) else REFUSED


# ---- what the server does ------------------------------------------------------------------------------------------------

# An unsent command goes out again this many times in a row, then the operator decides. Its answer has just arrived, so the
# agent and ERP are talking again: an agent before 2.16.0 asked only once, a newer one may have sat out a restart of ERP.
REISSUES = 2

SCREEN = "apply_screen"
# Neither the calibration nor the channel settings change on these (owner 01.12.2026): a lost answer is asked again.
HARMLESS = (SCREEN, "capture", "device_status", "store_memory")
# The steps of an ACM calibration: refused with a known answer, the session stays open for another try.
CALIBRATING = ("begin_calibration", "acm_calibrate", "save_calibration")
# A stop is running: the interrupted step never comes back (`restore` may have loaded the calibration of before).
STOPPING = ("abort", "restore")
# «Повторить» offered, but any other action may leave the step behind; the rest (the profile, closing) is only repeated.
LEAVABLE = (*HARMLESS, *CALIBRATING, "read_kit")

REISSUE = "reissue"        # the same command again, unseen by the operator
PLAIN_SCREEN = "plain"     # S2VNA refused the item's screen: the sweep needs its traces only — a plain screen instead
LEAVE = "leave"            # the step is over, the session is ready again and shows why
RETRY = "retry"            # «Повторить»; any other action leaves the step behind
STOP = "stop"              # only stopping the session is left


def follow_up(op: str, error: str | None, *, reissued: int = 0, calibration: bool = False, sweeps: bool = False) -> str:
    """What the server does with a failed command. `reissued` — how often this one already went out again;
    `calibration` — the step belongs to an ACM calibration; `sweeps` — an item or a check is measured on this screen."""
    result = outcome(error)
    if result == UNSENT:
        if reissued < REISSUES:
            return REISSUE
        return STOP if op in STOPPING else RETRY
    if result == RESTART or op in STOPPING:
        return STOP
    if result == REFUSED:
        if op in CALIBRATING or op == "read_kit" or (op in ("device_status", "apply_profile") and calibration):
            return LEAVE
        if op == SCREEN and sweeps:
            return PLAIN_SCREEN
    return RETRY if op in HARMLESS else STOP


# ---- what the operator reads -----------------------------------------------------------------------------------------------

STOP_BUTTON = "«Прервать сеанс и вернуть прибор в состояние до сеанса»"
_COM_PATH = re.compile(r"\s*\(?\b[A-Za-z][A-Za-z0-9]*(?:\(\d(?:,\d)?\))?(?:\.[A-Za-z][A-Za-z0-9]*(?:\(\d+(?:,\d)?\))?)+\)?")
_ENGLISH = re.compile(r"[A-Za-z]{4,}\s+[A-Za-z]{2,}")
_KNOWN_ENGLISH = (
    (re.compile(r"auto-?orientation", re.IGNORECASE),
     "АКМ не определил, какой порт к какому кабелю подключён, — проверьте оба соединения и затяжку"),
)


def _lines(error: str | None) -> tuple[str, str]:
    """(the agent's sentence without its «ВАЦ: », the raw text it put on the lines below)."""
    first, _, rest = (error or "").partition("\n")
    first = first.strip()
    while first.startswith("ВАЦ: "):
        first = first[len("ВАЦ: "):]
    return first, rest.strip()


def _sentence(error: str | None) -> str:
    """The agent's Russian sentence fit for the banner, without COM names; "" — there is none in the text."""
    text = _lines(error)[0]
    for pattern, words in _KNOWN_ENGLISH:
        if pattern.search(text):
            return words
    if re.search(r"проверка чтением не совпала: [^А-Яа-яЁё]*$", text):   # a COM name only: nothing for the operator in it
        return "S2VNA не приняла настройку"
    # The button says what it does since 22.12.2026; agents before 2.16.0 still name the old one.
    text = text.replace("нажмите «Восстановить»", "нажмите «Откалибровать АКМ»" if "АКМ" in text else f"нажмите {STOP_BUTTON}")
    text = _COM_PATH.sub("", text).strip().rstrip(".;:")
    return text if re.search(r"[А-Яа-яЁё]", text) and not _ENGLISH.search(text) else ""


def reason(error: str | None) -> str:
    """Why S2VNA or the agent refused, for a line that already says what was not done; what to press is the button's word."""
    return re.sub(r"\s*(?:и|,)?\s*нажмите «[^»]+»$", "", _sentence(error)).rstrip(" ,;—") or "прибор вернул ошибку"


def operator_text(op: str, error: str | None, step: str, *, calibrated: bool = False, retry: bool = False, kept: bool = False) -> str:
    """What happened and what to do, in the operator's words. `step` — the step's name on the screen; `calibrated` — the
    session holds a valid calibration; `retry` — «Повторить» is offered; `kept` — the calibration also lies in a file of the VNA's
    PC and comes back by itself. Never the raw text (`operator_detail`)."""
    result = outcome(error)
    press = " Нажмите «Повторить»." if retry else ""
    if result == UNSENT:
        untouched = "Прибор не тронут, калибровка действует." if calibrated else "Прибор не тронут."
        return f"Команда не дошла до ВАЦ — ПК не получил ответ ERP. {untouched}{press}"
    if result == RESTART:
        return f"S2VNA не закончила прежнюю операцию. Перезапустите S2VNA, затем нажмите {STOP_BUTTON}."
    if result == UNKNOWN:
        hold = "" if not (calibrated and retry) else " Калибровка сохранится." if kept else " Калибровка сохранится, если она цела на приборе."
        # In words why no sweep started: the simulator holds the adapters' correction, over an unknown one it could be wrong.
        lost = (" Неизвестно, какой экран на приборе и включена ли поправка на переходы, поэтому замер не начат — ERP сначала "
                "выставит их заново." if op == SCREEN else "")
        return f"ВАЦ не ответил вовремя на шаг «{step}».{lost} Проверьте окна S2VNA на экране прибора.{press}{hold}"
    said = _sentence(error)
    if said and not said[:2].isupper():
        said = said[:1].lower() + said[1:]
    kept = " Прежняя калибровка действует." if calibrated and op in (*CALIBRATING, "apply_profile") else ""
    return f"Шаг «{step}» не выполнен: {said or 'прибор вернул ошибку'}.{kept}{press}"


def operator_detail(error: str | None) -> str | None:
    """The raw text for «Подробности» (the command's journal holds it too); None — the banner already says all of it."""
    first, rest = _lines(error)
    if rest:
        return rest
    return None if not first or first.rstrip(".;:") == _sentence(error) else first
