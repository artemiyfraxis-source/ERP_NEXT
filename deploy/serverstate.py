"""Python 3.12 or newer, standard library only: runs on the server's own /usr/bin/python3 (no pip, no venv there).

The states of the server around an update, and what may happen in each: the only place where it is decided whether a version
is installed, started again, taken back or left to the owner — and whether anybody else may start or replace something meanwhile
(erp.sh, update-request.sh, restore.sh and push-apply.sh ask here). The scripts hold the locks and do the work; everything that
touches the running server goes through `Machine`. test/deploy/serverstate_test.py runs this same code against a server in memory:
every sequence of events, with a power cut at every single step. The table state × event is in deploy/README.md.

Two files in $ERP_HOME/status, each written whole (tmp, fsync, rename, fsync of the folder) BEFORE the step it announces:

update-hold     HOLD: nothing is installed by the timer, whatever is on main. Set before every switch and before every restore;
                taken off when a version has fully answered. An empty or unreadable file is HOLD too.
update-switch   the mark of something unfinished, and the way back:
    switching   code, image or database are being changed;
    started     the new version is in place and its data is checked, but it has not fully answered yet (or the steps after
                its start were cut off);
    red         the database has changed and its check is not green: api and worker stay stopped, the owner decides;
    restoring   «вернуть копию» is not finished;
    by-hand     restore.sh by hand has put a database in place that the code there does not fit, or was cut off. `under` — the
                unfinished update it was done over, so that its way back is not lost; `over` — that one was RED, and nobody
                knows whether its database is still the one in place.
  A mark that cannot be read, or whose state this version does not know: HOLD, nothing is started or installed, a person looks.
  No mark: code, image and database belong to one version.
The dumps either file names are listed in $ERP_HOME/backups/.protected: no rotation takes them.

Over a RED check the button decides nothing: the version it installs would answer, the way back would go, and rows a migration
has lost would be accepted without anybody having looked. First --accept or --restore, then the button.

Nothing here runs twice at a time: every caller that changes something holds status/update.lock.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ACCEPT, RESTORE = "recover.sh --accept", "recover.sh --restore"
BY_HAND = "restore.sh"
UNREADABLE = "README.md «Отметка не читается»"
BUTTON = "кнопка «Обновить сервер»"
TARGET = ("old", "was", "dump", "old_image", "worked")  # the way back: code, database revision, dump, image; was work done since
# state → the field that says whose code is in app/ then; a mark about other code is about nothing here.
STATES = {"started": ("rev",), "red": ("rev",), "restoring": ("rev", "old"), "switching": ("rev", "from"), "by-hand": ("rev",)}
LATEST, CANDIDATE, KEEP_OLD = "erp-next:latest", "erp-next:candidate", "erp-next:keep-old"


class Refused(Exception):
    """Nothing has been changed; the text says why."""


def to_disk(path):
    """A file somebody else has written, or a folder whose names have changed: on disk now."""
    if os.name == "nt" and Path(path).is_dir():
        return
    handle = os.open(path, os.O_RDONLY if os.name != "nt" else os.O_RDWR)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def write_whole(path, text):
    """The one way anything that matters is written: never half a file, and on disk before the next step (the shop does have
    power cuts)."""
    new = path.with_name(path.name + ".tmp")
    with open(new, "w", encoding="utf-8", newline="\n") as out:
        out.write(text + "\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(new, path)
    to_disk(path.parent)


class Site:
    """How a pass ended: does the site answer, does it wait for a decision, the words for the banner."""

    def __init__(self, up, text="", command="", waits=False):
        self.up, self.text, self.command, self.waits = up, text, command, waits


class Machine:
    def __init__(self, server):
        self.s = server
        self.finished = False  # has a version fully answered here, in this process

    # ── The two files ────────────────────────────────────────────────────────────────────────────

    def _json(self, name):
        try:
            text = self.s.read(name)
            found = json.loads(text) if text is not None else {}
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def mark(self):
        if self.s.read("update-switch") is None:
            return None
        mark = self._json("update-switch")
        if mark.get("state") not in STATES:
            return {"state": "unreadable"}
        code = self.s.revision("app")
        if code is not None and code in [mark.get(key) for key in STATES[mark["state"]]]:
            return mark
        # Somebody else has moved the code since (the scripts of an older version, a hand): the mark is about nothing here. But
        # when it cannot be told what code there is, the mark may be the only one who knows about a red check.
        return {"state": "unreadable"} if code in (None, "?") else None

    def put_mark(self, mark, state):
        mark["state"] = state
        self._protect(*self._dumps(mark))
        self.s.save("update-switch", json.dumps(mark, ensure_ascii=False))

    def hold(self):
        """None — no HOLD; otherwise its reason and time in words."""
        if self.s.read("update-hold") is None:
            return None
        hold = self._json("update-hold")
        return f"{hold['reason']} ({hold['since']})" if {"reason", "since"} <= hold.keys() else "причина не записана"

    def put_hold(self, reason, dump=None):
        self._protect(dump)
        self.s.save("update-hold", json.dumps({"reason": reason, "since": self.s.now(), **({"dump": dump} if dump else {})}, ensure_ascii=False))

    def _protect(self, *more):
        """Before a file names a dump: from now on no rotation takes it."""
        named = [dump for name in ("update-switch", "update-hold") for dump in self._dumps(self._json(name))]
        self.s.protect(sorted({*named, *more} - {None}))

    def _dumps(self, mark):
        inner = [mark.get("under"), mark.get("by_hand"), mark.get("hand")]
        return [mark.get("dump"), *(dump for one in inner if one for dump in self._dumps(one))]

    def _release(self):
        try:
            self._protect()
        except OSError:
            pass  # one dump too many is kept

    def _before_any_change(self, reason, mark, state):
        """HOLD and the mark, or nothing at all: without them on disk nobody would know the way back."""
        before = self.s.read("update-switch"), self.s.read("update-hold")
        try:
            self.put_hold(reason, mark.get("dump"))
            self.put_mark(mark, state)
        except OSError as error:
            self._put_back(*before)
            raise Refused(f"не записывается папка status ({error.strerror or error}) — ничего не начато") from error
        return before

    def _put_back(self, mark, hold):
        for name, text in (("update-switch", mark), ("update-hold", hold)):
            try:
                self.s.remove(name) if text is None else self.s.save(name, text.strip())
            except OSError:
                pass
        self._release()

    # ── What the scripts around ask ──────────────────────────────────────────────────────────────

    def next_step(self):
        """The 2-minute timer: is there anything to do?"""
        return "recover" if self.s.read("update-switch") is not None or self.s.read("update-hold") is not None else ""

    def may_start(self, words):
        """erp.sh up | start | restart | unpause: `up -d` of anything pulls the API up with it (Caddy depends on it), and a red
        check would be accepted by accident. The database alone may be started."""
        mark = self.mark()
        if not mark or mark["state"] in ("started", "switching") or mark["state"] == "by-hand" and not mark.get("over"):
            return
        services = [word for word in words[1:] if not word.startswith("-")]
        if services and all(service in ("db", "backup") for service in services):
            return
        raise Refused(f"сервер ждёт решения владельца. На сервере: {self._decision(mark)}")

    def _decision(self, mark):
        """The command an unfinished state waits for."""
        match mark["state"]:
            case "red":
                return f"{self._way_back(mark)} или {ACCEPT}"
            case "restoring":
                return RESTORE
            case "by-hand":
                under = mark.get("under") or {}
                return f"{RESTORE if under.get('old') else BY_HAND + ' ' + mark['dump']} или {ACCEPT}"
            case "unreadable":
                return f"{UNREADABLE}, затем удалить status/update-switch"
        return "recover.sh"

    def place(self, folder):
        """push.ps1 has unpacked a version into `folder`: may it be installed? Only then it takes the place of app.new, which after
        a cut may be the only copy of the previous code. → does it know HOLD; the timer must be off for one that does not."""
        self.ready()
        knows = self.s.knows_hold(folder)
        if not knows and self.next_step():
            raise Refused(f"версия {self.s.revision(folder)} не знает о HOLD и отметке обновления, ночью она поставила бы main. "
                          f"Сначала довести сервер до «чисто»: {self.hold() or 'обновление не закончено'}")
        self._keep_code(self.mark())
        self.s.move(folder, "app.new")
        return knows

    # ── Pieces ───────────────────────────────────────────────────────────────────────────────────

    def _put_in_place(self, revision, image):
        """Code and image of `revision` instead of what is there; False — its code is nowhere, nothing changed."""
        if revision and self.s.revision("app") != revision:
            folder = next((name for name in ("app.kept", "app.new", "app.prev", "app.failed")
                           if self.s.revision(name) == revision), None)
            if folder is None:
                return False
            self.s.exchange("app", folder)
        if image:
            self.s.tag(image, LATEST)
        return True

    def _keep_code(self, mark):
        """The code the way back leads to goes to app.kept: app.new is wiped by the next version, app.prev by the one after."""
        old = (mark or {}).get("old") or ((mark or {}).get("under") or {}).get("old")
        if old and old not in (self.s.revision("app"), self.s.revision("app.kept")):
            folder = next((name for name in ("app.prev", "app.new", "app.failed") if self.s.revision(name) == old), None)
            if folder:
                self.s.move(folder, "app.kept")

    def _start(self, seconds, head=None):
        self.s.wait_dumps()
        return self.s.up() and self.s.answers(seconds, head)

    def _way_back(self, mark):
        """The owner's command that undoes this update."""
        if mark.get("old"):
            return RESTORE
        return f"{BY_HAND} {mark['dump']} --over-update"  # before it a database restored by hand waited: no version worked with it

    def _down(self, text, command, waits=False):
        return Site(False, f"САЙТ НЕ ПОДНЯТ: {text}", command, waits)

    def _seen_working(self, mark):
        """People may have worked in it: --restore has to say so, whenever it comes."""
        update = mark.get("under") if mark["state"] == "by-hand" else mark
        if update and not update.get("answered"):
            update["answered"] = 1
            self.put_mark(mark, mark["state"])

    def _red(self, mark, text):
        self.put_mark(mark, "red")
        self.s.stop_apps()
        return self._red_site(mark, text)

    def _red_site(self, mark, text):
        return Site(False, f"САЙТ НЕ ПОДНЯТ: {text} — решает владелец", self._decision(mark), waits=True)

    def _finish(self, mark, start, note="", look=None):
        """The new version is in place: it is installed when it answers at ITS migration and runs from ITS image."""
        if look is None or not self.s.answers(look, mark["head"]) or self.s.running_image() != mark["image"]:
            if not self._start(start, mark["head"]):
                return self._silent(mark)
            if self.s.running_image() != mark["image"]:
                return Site(True, f"Версия {mark['rev']} отвечает, но не подтверждено, что она запущена из своего образа", "recover.sh")
        return self._done(mark, note)

    def _done(self, mark, note=""):
        """The new version has answered: the steps after its start, and everything is as after a whole update."""
        mark["answered"] = 1
        self.put_mark(mark, "started")
        notes = self.s.after_update()
        # First: cut off here, the mark alone leads back to this very step.
        if mark.get("hold_after"):  # a reason why the night run should not go on from here
            self.put_hold(mark["hold_after"])
        else:
            self.s.remove("update-hold")
        self.s.remove("auto-update.state")
        self._clean()
        self.s.status_clear()
        self.s.result(True, "finished", f"установлена {mark['rev']}{'; ' + note if note else ''}{notes}", mark)
        self.finished = True
        return Site(True)

    def _clean(self):
        self.s.remove("update-switch")
        self.s.remove_tree("app.kept")
        self.s.untag()
        self._release()

    # ── A pass without a decision: the 2-minute timer, the start of every run, the end of a failed one ───

    def recover(self, look=60, start=300):
        """Bring the site up or finish what was cut off. Installs nothing that is not in place already."""
        mark = self.mark()
        state = mark["state"] if mark else None
        if state is None:
            self.s.remove("update-switch")  # one about code that is not here any more
            if self.s.answers(look) or self._start(start):
                return Site(True)
            return self._down(f"версия {self.s.revision('app')} не отвечает", f"{BUTTON}, если на main есть исправление; "
                              "журнал — ./erp.sh logs api")
        if self.s.read("update-hold") is None and not (state == "started" and mark.get("answered")):
            self.put_hold(f"обновление до {mark.get('rev', '?')} не закончено")
        if state == "switching":
            return self._recover_switching(mark, start)
        if state == "started":
            return self._finish(mark, start, look=look)
        if state == "by-hand":
            return self._recover_by_hand(mark, start)
        if state == "red":
            if self.s.answers(0):  # past erp.sh and recover.sh
                self._seen_working(mark)
                return Site(True, "Сверка данных после миграции красная и никем не принята, но сайт запущен в обход — "
                            "решает владелец", self._decision(mark), waits=True)
            return self._red_site(mark, f"база обновлена до версии {mark['rev']}, сверка данных не зелёная")
        if state == "restoring":
            if self.s.revision("app") == mark["old"] and self.s.image_id(LATEST) == mark.get("back_image") \
                    and self.s.db_revision() == mark["was"]:
                return self._restored(mark, start)
            self.s.stop_apps()
            return Site(False, "САЙТ НЕ ПОДНЯТ: возвращение копии базы прервано", RESTORE, waits=True)
        # Unreadable: it may have been a red check, so nothing is started either.
        up = self.s.answers(look)
        return Site(up, ("" if up else "САЙТ НЕ ПОДНЯТ: ") + "отметка обновления status/update-switch не читается", self._decision(mark), waits=True)

    def _silent(self, mark):
        return self._down(f"версия {mark['rev']} установлена, но не отвечает", self._way_back(mark) if mark.get("dump") else BUTTON)

    def _recover_switching(self, mark, start):
        self.s.stop_migration()
        now = self.s.db_revision(wait=True) if self.s.start_db() else None
        if now is None:
            return self._down(f"обновление до {mark['rev']} прервано, база не отвечает", "recover.sh; журнал — ./erp.sh logs db")
        if now == mark["from_db"] and self.s.revision("app") == mark["rev"] and self.s.running_image() == mark["image"] \
                and self.s.answers(0, mark["head"]):
            return self._done(mark)  # cut off between its start and its first answer: people may be working in it
        if now == mark["from_db"]:  # nothing in the database has changed: back to what ran before this update
            if not self._put_in_place(mark["from"], mark["from_image"]):
                return self._down(f"обновление до {mark['rev']} прервано, прежнего кода {mark['from']} на сервере нет",
                                  "README.md «Ручное восстановление»")
            failed = mark["rev"]
            if mark.get("prior"):  # that one had never answered either: its own mark again, with the way back it had
                again = {"rev": mark["from"], "head": mark["from_db"], "image": mark["from_image"], "answered": 0, "prior": 0, "hold_after": f"обновление до {failed} не удалось",
                         "from": None, "from_db": None, "from_image": None, **{key: mark.get(key) for key in TARGET}}
                self.put_mark(again, "started")
                return self._finish(again, start)
            if mark.get("by_hand"):  # what ran before was nothing: a database restored by hand
                self.put_mark(mark["by_hand"], "by-hand")
                return self._recover_by_hand(self.mark(), start)
            up = self._start(start, mark["from_db"])
            self._clean()  # after it: cut off in between, this is done once more
            if not up:
                return self._down(f"обновление до {failed} не удалось, база не менялась, прежняя версия {mark['from']} "
                                  "возвращена, но не отвечает", f"{BUTTON}, если на main есть исправление; журнал — ./erp.sh logs api")
            return Site(True, f"Обновление до {failed} не закончено: база не менялась, работает прежняя версия {mark['from']}", BUTTON)
        if not self.s.has_snapshot():
            return self._red(mark, f"база обновлена до версии {mark['rev']}, снимка до миграции нет — сверить не с чем")
        if self.s.migrate("check") != 0:
            return self._red(mark, f"база обновлена до версии {mark['rev']}, сверка данных не прошла")
        self.put_mark(mark, "started")
        return self._finish(mark, start)

    def _recover_by_hand(self, mark, start):
        if mark.get("over"):  # over an unfinished update, and nobody knows which database is there now
            if self.s.answers(0):
                self._seen_working(mark)
            self.s.stop_apps()
            return self._down("восстановление базы вручную поверх красной сверки прервано — решает владелец", self._decision(mark), waits=True)
        now = self.s.db_revision(wait=True) if self.s.start_db() else None
        if now is None:
            return self._down("после восстановления вручную база не отвечает", "recover.sh; журнал — ./erp.sh logs db")
        if now != self.s.image_head():
            self.s.stop_apps()
            return self._down(f"база восстановлена из копии вручную (ревизия {now}), код {mark['rev']} ждёт другую",
                              f"{BUTTON} — поставит версию с main и обновит базу; прежний код — push.ps1 -Ref", waits=True)
        if not self._start(start, now):
            return self._down(f"база восстановлена из копии вручную, версия {mark['rev']} не отвечает", f"{BUTTON}; журнал — ./erp.sh logs api")
        self._clean()
        return Site(True, "База восстановлена из копии вручную или это восстановление прервано — проверить данные", BUTTON)

    # ── An update: from the switch to the first full answer ───────────────────────────────────────

    def ready(self):
        """May an update begin at all? Asked before the build as well."""
        mark = self.mark()
        if mark and mark["state"] != "started" and (mark["state"] != "by-hand" or mark.get("over")):
            raise Refused(f"прошлое обновление не закончено — сначала на сервере: {self._decision(mark)}")

    def install(self, revision, db, head, migrate, unpacked=True, pinned=False, start=300):
        """update.sh has built the image, dumped the database and rehearsed. `pinned` — a person has chosen a version that is not
        main's: HOLD stays after it. Returns (installed, step, text)."""
        self.ready()
        mark = self.mark() or {}
        if mark and self.s.answers(0):  # cut off before that was written down: what is here works, so the way back leads to it
            self.recover(look=0, start=start)
            mark, self.finished = self.mark() or {}, False
        in_place, by_hand = self.s.revision("app"), mark.get("state") == "by-hand"
        if in_place in (None, "?"):
            raise Refused("не читается app/REVISION: без неё не записать путь назад — ничего не начато")
        way = (mark.get("under") or {}) if by_hand else mark if mark.get("state") == "started" and not mark.get("answered") else {}
        prior = bool(way.get("dump"))
        image, candidate = self.s.image_id(LATEST), self.s.image_id(CANDIDATE)
        if not image or not candidate:
            raise Refused("docker не называет образ " + ("работающей" if not image else "новой") + " версии — ничего не начато")
        new = {"rev": revision, "head": head, "image": candidate, "answered": 0, "prior": int(prior),
               "hold_after": f"версия {revision} поставлена вручную, на main другая" if pinned else None,
               "from": in_place, "from_db": db, "from_image": image,
               "by_hand": mark if by_hand else None}
        if prior:  # the way back leads past a version that never answered, to the last one that worked
            new.update({key: way.get(key) for key in TARGET} | {"worked": int(bool(way.get("worked") or way.get("answered")))})
        elif by_hand:  # no version has worked with this database
            new.update({"old": None, "was": db, "dump": None, "old_image": None, "worked": 0})
        else:
            new.update({"old": in_place, "was": db, "dump": None, "old_image": image, "worked": 0})
        self._before_any_change(f"обновление до {revision} не закончено", new, "switching")
        self.s.keep(new["old_image"], KEEP_OLD)
        self.s.keep(image, "erp-next:previous")
        if unpacked:  # otherwise update.sh runs from app/ itself: only the image and the database are new
            self.s.exchange("app", "app.new")
        if prior:
            self._keep_code(new)
        else:
            self.s.remove_tree("app.kept")
        if unpacked:
            self.s.move("app.new", "app.prev")
        if migrate:
            stopped = self._migrate(new)
            if stopped:
                return stopped
        else:
            self.s.tag(new["image"], LATEST)
        site = self._finish(new, start, "миграции прошли репетицию и сверку" if migrate else "новых миграций нет")
        if self.finished:
            return True, "finished", f"установлена {revision}"
        return self._failed("start", site.text if site.up else f"новая версия {revision} не ответила", start)

    def _migrate(self, new):
        if not self.s.stop_apps():
            return self._failed("stop", "не остановились api и worker, миграции не начаты")
        dump = self.s.final_dump()
        if not dump:
            return self._failed("final-backup", "копия базы перед миграцией не снята, миграции не начаты")
        if not new["prior"]:
            new["dump"] = dump
            self.put_mark(new, "switching")
        self.s.tag(new["image"], LATEST)
        self.s.clear_snapshots()
        code = self.s.migrate("full")
        if code == 0:
            self.put_mark(new, "started")
            return None
        if code == 24 and self.s.db_revision(wait=True) not in (None, new["from_db"]):
            site = self._red(new, f"база обновлена до версии {new['rev']}, сверка данных не прошла")
            return False, "compare", f"{site.text}. На сервере: {site.command}"
        # Not migrated — back to the version before; no answer from the check — it is asked once more.
        return self._failed("migrate", f"миграции или проверка после них не прошли (код {code})")

    def _failed(self, step, text, start=300):
        site = self.recover(look=0, start=start)
        if self.finished:  # with the second try
            return True, "finished", "установлена"
        return False, step, f"{text}. {site.text}".rstrip(". ") + (f". На сервере: {site.command}" if not site.up else "")

    # ── The owner's two commands ─────────────────────────────────────────────────────────────────

    def accept(self, start=300):
        mark = self.mark()
        if mark and mark["state"] == "by-hand" and mark.get("over"):  # whichever of the two databases is there
            self.put_mark({**mark, "over": 0}, "by-hand")
            return self._recover_by_hand(self.mark(), start)
        if mark and mark["state"] == "restoring":
            raise Refused(f"возвращение копии не закончено — его и повторить: {RESTORE}")
        if not mark or mark["state"] != "red":
            raise Refused("принимать нечего: сверка данных ничего не ждёт")
        if self.s.revision("app") != mark["rev"]:
            raise Refused(f"на месте код {self.s.revision('app')}, а ждёт решения версия {mark['rev']} — {RESTORE}")
        if self.s.migrate("upgrade") != 0:
            return self._red_site(mark, f"миграции до версии {mark['rev']} не завершаются")
        self.put_mark(mark, "started")
        return self._finish(mark, start, "красную сверку принял владелец")

    def restore(self, sure=False, start=300):
        mark = self.mark()
        if mark and mark["state"] == "switching":  # is there anything to give back at all?
            site = self.recover(start=start)
            mark = self.mark()
            if mark is None:
                return site
        hand = mark if mark and mark["state"] == "by-hand" else None
        if hand:  # the way back of the update it was done over still leads to a version that worked
            mark = {**(hand.get("under") or {}), "state": "by-hand", "hand": hand}
        if not mark or mark["state"] not in ("red", "started", "restoring", "by-hand") or hand and not hand.get("under"):
            raise Refused("возвращать нечего: ни одно обновление не ждёт решения")
        if not mark.get("old") and mark.get("dump"):
            raise Refused(f"до этого обновления база была восстановлена вручную, работавшей с ней версии нет. Та же база: {self._way_back(mark)}")
        again = mark["state"] == "restoring"
        old, folder = mark.get("old"), None
        if old:
            folder = next((name for name in ("app", "app.kept", "app.new", "app.prev", "app.failed") if self.s.revision(name) == old), None)
        if not folder:
            raise Refused(f"прежнего кода {old or ''} на сервере нет — README.md «Ручное восстановление»")
        if not mark.get("dump") or not self.s.dump_ok(mark["dump"]):
            raise Refused(f"копии базы перед миграцией нет или она повреждена ({mark.get('dump')}) — README.md «Ручное восстановление»")
        image = (mark.get("old_image") and self.s.image_id(mark["old_image"])) or self.s.image_id(KEEP_OLD)
        if not image:
            raise Refused(f"образа версии {old} на сервере нет. Собрать его и повторить {RESTORE}:\n" + self.s.build_command(folder, old))
        ago = self.s.age(mark["dump"])
        works = self.s.answers(0)
        worked = "сайт работает" if works else f"версия {mark['rev']} уже работала" if mark.get("answered") else \
            "после этой копии уже работали" if mark.get("worked") else ""
        if worked and not again and not sure:
            raise Refused(f"{worked}: всё, что записали за {ago} после копии, пропадёт. Точно вернуть — {RESTORE} --lose-data-since-dump")
        back = {**mark, "back_image": image, "before": mark["before"] if again else mark["state"],
                "answered": int(bool(works or mark.get("answered")))}  # seen working: whoever asks next is told so again
        if hand:
            back["hand"] = {**hand, "under": {**hand["under"], "answered": back["answered"]}}
        self._before_any_change(f"владелец вернул копию базы, версия {mark['rev']} отменена", back, "restoring")
        self.s.say(f"возвращаю версию {old} и копию базы {mark['dump']}, снятую {ago} назад")
        # Stopped first: what people write into the given-up version from here on would be lost without a word.
        if not self.s.stop_apps() or not self._put_in_place(old, image) or not self.s.recreate_apps():
            return self._undo(back, "контейнеры прежней версии не создаются")
        if self.s.restore(mark["dump"]) != 0:
            # restore.sh may have been killed: whether the databases were exchanged, only the database can tell.
            now = self.s.db_revision(wait=True)
            if now is None:
                return Site(False, "САЙТ НЕ ПОДНЯТ: копия восстанавливалась, но база не отвечает", RESTORE, waits=True)
            if now != mark["was"]:
                return self._undo(back, "копия базы не восстановилась")
        return self._restored(back, start)

    def _restored(self, mark, start):
        """Code, image and database are the old version's again. HOLD stays: main still has the version that was given up."""
        up = self._start(start, mark["was"])  # everything, not only the API: the other containers run by the old compose file again too
        self._clean()
        text = f"Обновление до {mark['rev']} отменено владельцем: база возвращена из копии, версия {mark['old']} "
        self.s.result(False, "restored", text + "на месте", mark, mark["old"])
        if not up:
            return self._down(text + "на месте, но не отвечает", f"{BUTTON}, если на main есть исправление; журнал — ./erp.sh logs api")
        return Site(True, text + "работает", BUTTON)

    def _undo(self, mark, text):
        """The database is as it was before «вернуть копию»: the new version's code, image and mark again."""
        self._put_in_place(mark["rev"], mark["image"])
        self._keep_code(mark)
        self.s.recreate_apps()
        if mark["before"] == "by-hand":
            self.put_mark(mark["hand"], "by-hand")
            return self._recover_by_hand(mark["hand"], 0)
        mark = {key: value for key, value in mark.items() if key not in ("back_image", "before")} | {"state": mark["before"]}
        self.put_mark(mark, mark["state"])
        if mark["state"] == "red":
            return self._red_site(mark, text + f", база обновлена до версии {mark['rev']}")
        return self._down(text + f", код версии {mark['rev']} на месте", RESTORE)

    def restore_by_hand(self, dump, over=False):
        """restore.sh typed by a person: any dump, the code stays. → its exit code and how it ended."""
        mark = self.mark()
        unfinished = bool(mark) and mark["state"] != "by-hand"
        if unfinished and not (over and mark["state"] in ("red", "started")):
            raise Refused(f"прошлое обновление не закончено — сначала на сервере: {self._decision(mark)}" +
                          (f". Всё равно эту копию — {BY_HAND} {dump} --over-update" if mark["state"] in ("red", "started") else ""))
        if mark and self.s.answers(0):
            self._seen_working(mark)
        stays_down = unfinished or bool(mark and mark.get("over"))
        under = {key: mark.get(key) for key in ("rev", "head", "image", "answered", *TARGET)} if mark and unfinished else (mark or {}).get("under")
        new = {"rev": self.s.revision("app"), "dump": dump, "under": under,
               "over": int(bool(mark) and (mark["state"] == "red" or bool(mark.get("over"))))}
        before = self._before_any_change(f"база восстанавливается вручную из {os.path.basename(dump)}", new, "by-hand")
        if mark and not self.s.recreate_apps():  # restore.sh starts the containers that are there: not those of another version
            self._put_back(*before)
            return 1, self.recover(look=0)
        code = self.s.restore(dump, stays_down)
        if code == 0:  # checked by restore.sh: it fits the code, and the site answers
            self._clean()
            if before[1] is None:
                self.s.remove("update-hold")
                self._release()
                self.s.status_clear()
                return 0, Site(True)
            self.s.save("update-hold", before[1].strip())
            self._release()
            return 0, Site(True, "База восстановлена из копии вручную", BUTTON)
        if code == 1 and (stays_down or mark or self.s.answers(60)):  # nothing has changed, and it is as before again
            self._put_back(*before)
            return 1, self.recover(look=0) if before[0] else Site(True)
        if code == 3:
            self.put_mark({**new, "over": 0}, "by-hand")
        return code, self.recover(look=0)

    # ── A run of the automatic update ────────────────────────────────────────────────────────────

    def run(self, asked):
        """`asked` — a person is there: the button or `erp-update now`. Otherwise the timer, and nobody is watching.
        Returns the exit code; the banner is written only where the run ends (the button takes a fresh one for its answer)."""
        approval = self.s.take_approval() if asked else ""  # for this run only, whatever comes of it
        if asked:
            self.s.take_request()
        held = self.hold() is not None
        site = self.recover(look=20, start=150)  # short: the fix may be the update itself
        mark = self.mark()
        by_hand = bool(mark) and mark["state"] == "by-hand" and not mark.get("over")
        if mark and mark["state"] != "started" and not (by_hand and asked):
            return self._end(site, "")
        hold = self.hold()
        if hold is not None and not asked:
            self.banner(site, f"Автообновления остановлены до нажатия кнопки: {hold}", quiet=True)
            return 0 if site.up else 1
        if held and not asked:  # it was finishing the update before; one thing at a time, with nobody watching
            self.s.say("прошлое обновление закончено, следующее — со следующего запуска")
            return 0
        why = self.s.fetch()
        if why:
            next_step = "нажмите «Обновить сервер» снова" if asked else "повтор при следующем обновлении"
            return self._end(site, f"{why} — ничего не изменено", next_step, kind="fetch")
        head = self.s.main_head()
        here = self.s.revision("app") or "?"  # REVISION may be a short sha of another length (push.ps1)
        if head.startswith(here) and not by_hand:  # the same version again is what fits a database restored by hand to its code
            if not site.up or self.mark():
                return self._end(site, "")
            self.s.remove("update-hold")  # main and the server are one again, and it answers
            self._release()
            self.s.remove("auto-update.state")
            self.s.status_clear()
            if asked:
                self.s.result(True, "finished", f"уже установлена {here}; новых миграций нет", None, here)
            self.s.say(f"уже последняя версия: {here}")
            return 0
        failed, attempts = self._attempts()
        attempts = attempts if failed == head else 0
        if attempts >= 3 and not asked:
            return self._end(site, f"Версия {head[:7]} не установилась за три попытки", f"ждёт следующей версии, сразу — {BUTTON}")
        self.s.save("auto-update.state", json.dumps({"revision": head, "attempts": attempts + 1}))
        short = head[:7]
        self._keep_code(self.mark())
        self.s.unpack(short)
        self.finished = False
        installed, reason = self.s.update(short, approval)
        site = self.recover(look=20, start=150)
        if installed or self.finished:
            self.s.remove("auto-update.state")
            self.s.status_clear()
            return 0
        if self.hold() is not None:
            return self._end(site, reason, f"автообновления остановлены до нажатия кнопки. На сервере: {site.command}" if site.command else "")
        left = f"повтор при следующем обновлении ({attempts + 1} из 3), сразу — {BUTTON}" if attempts + 1 < 3 \
            else f"три попытки не удались: ждёт следующей версии, сразу — {BUTTON}"
        return self._end(site, reason, left)

    def _attempts(self):
        try:
            state = self._json("auto-update.state")
            return state.get("revision"), int(state.get("attempts", 0))
        except (ValueError, AttributeError, TypeError):
            return None, 0

    def tick(self, look=60, start=300):
        """recover.sh without a command."""
        site, hold = self.recover(look, start), self.hold()
        if hold is not None:
            self.banner(site, "Автообновления остановлены до нажатия кнопки" + ("" if site.text else f": {hold}"), quiet=True)
        elif site.text or not site.up:
            self.banner(site, quiet=True)
        return site

    def after_command(self, site):
        """The banner after a command of the owner."""
        if site.text or not site.up:
            self.banner(site, "" if self.hold() is None else "Автообновления остановлены до нажатия кнопки")
        return site

    def broke(self, error):
        """Docker, the disk or a tool has failed in the middle. What is on disk says where to go on; the banner says that much."""
        try:
            self.banner(Site(self.s.answers(0), f"Сбой на сервере: {error.strerror or error}", "recover.sh"), "" if self.hold() is None else
                        "Автообновления остановлены до нажатия кнопки")
        except OSError:
            pass  # not even that can be written

    def _end(self, site, text, next_step="", kind=None, quiet=False):
        self.banner(site, text, next_step, kind, quiet)
        return 1

    def banner(self, site, text="", next_step="", kind=None, quiet=False):
        """`quiet` — the same words as before keep their first moment: a repeat is not news, and a fresh time would look to the
        button like the end of its own request."""
        command = f"на сервере: {site.command}" if site.command and BUTTON not in site.command else site.command
        words = ". ".join(part for part in (text, "" if site.text and site.text in text else site.text) if part)
        steps = "; ".join(part for part in (next_step, "" if site.command and site.command in next_step else command) if part)
        self.s.status(("start" if not site.up else kind or "update"), words, steps, quiet)


# ── The real server ──────────────────────────────────────────────────────────────────────────────


class Server:
    """$ERP_HOME, docker and the shell scripts beside this file."""

    def __init__(self, home):
        self.home, self.dir = Path(home), Path(home) / "status"
        self.bash = os.environ.get("ERP_BASH", "bash")
        self.scripts = {}
        self.pull_wait = int(os.environ.get("ERP_DB_SECONDS", "120"))

    def load(self):
        """Read before anything moves: the folder this file lies in changes its name in the middle of an update."""
        here = Path(__file__).resolve().parent
        self.scripts = {name: self._output(["rehearse.sh", f"{name}-script"], here) for name in ("migrate", "check", "health")}

    def _output(self, words, folder):
        done = subprocess.run([self.bash, str(folder / words[0]), *words[1:]], capture_output=True, encoding="utf-8")
        if done.returncode or not done.stdout:
            raise OSError(f"не читается {words[0]}")
        return done.stdout

    def _run(self, *words, script=None, quiet=False, env=None):
        """A command, through bash where the system cannot start scripts itself; its exit code. close_fds=False, here and in
        `update`: what it starts holds status/update.lock too, should this process alone be killed."""
        command = [self.bash, "-c", 'exec "$@"', "_", *map(str, words)]
        done = subprocess.run(command, input=script.encode() if script is not None else None, env={**os.environ, **(env or {})},
                              stdin=None if script is not None else subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL if quiet else sys.stdout, stderr=subprocess.DEVNULL if quiet else sys.stdout,
                              close_fds=False)
        return done.returncode

    def _erp(self, *words, **options):
        # erp.sh refuses to start anything while the owner's decision is awaited; this is the one that may.
        return self._run(self.bash, self.home / "app" / "deploy" / "erp.sh", *words, **{**options, "env": {"ERP_HOLD_OK": "1"}})

    def _ask(self, *words, must=False):
        """What a command has printed; "" when it failed — with `must` that is an error: «no» and «docker is silent» differ."""
        done = subprocess.run([self.bash, "-c", 'exec "$@"', "_", *map(str, words)], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
        if done.returncode and must:
            raise OSError(f"docker не ответил: {words[-1]}")
        return done.stdout.strip() if done.returncode == 0 else ""

    # files
    def read(self, name):
        try:
            return (self.dir / name).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return None
        except OSError:
            return ""

    def save(self, name, text):
        self.dir.mkdir(parents=True, exist_ok=True)
        write_whole(self.dir / name, text)

    def remove(self, name):
        (self.dir / name).unlink(missing_ok=True)

    def revision(self, folder):
        try:
            return (self.home / folder / "REVISION").read_text(encoding="utf-8").strip() or "?"
        except OSError:
            return "?" if (self.home / folder).is_dir() else None

    def exchange(self, one, two):
        """The two folders trade names in one step: there is always an app/ — the timers' own scripts live in it."""
        one, two = self.home / one, self.home / two
        if sys.platform == "linux":
            libc = ctypes.CDLL(None, use_errno=True)
            if hasattr(libc, "renameat2") and libc.renameat2(-100, os.fsencode(one), -100, os.fsencode(two), 2) == 0:
                to_disk(self.home)
                return
        aside = one.with_name(one.name + ".swap")  # no renameat2 here: three renames, each undone when the next one fails
        one.rename(aside)
        try:
            two.rename(one)
        except OSError:
            aside.rename(one)
            raise
        aside.rename(two)
        to_disk(self.home)

    def move(self, folder, to):
        if (self.home / folder).is_dir():
            self.remove_tree(to)
            (self.home / folder).rename(self.home / to)
            to_disk(self.home)

    def remove_tree(self, folder):
        shutil.rmtree(self.home / folder, ignore_errors=True)

    def knows_hold(self, folder):
        return (self.home / folder / "deploy" / "serverstate.py").is_file()

    def protect(self, dumps):
        """backup-loop.sh `keep_newest`, in the container and out of it: names relative to backups/."""
        root, listed = self.home.as_posix() + "/backups/", self.home / "backups" / ".protected"
        text = "\n".join(dump.removeprefix(root) for dump in dumps)
        try:
            same = listed.read_text(encoding="utf-8").strip() == text
        except OSError:
            same = not text
        if not same:
            listed.parent.mkdir(parents=True, exist_ok=True)
            write_whole(listed, text)

    def dump_ok(self, dump):
        try:
            digest = hashlib.sha256()
            with open(dump, "rb") as source:
                for block in iter(lambda: source.read(1 << 20), b""):
                    digest.update(block)
            return Path(dump + ".sha256").read_text(encoding="utf-8").split()[0] == digest.hexdigest()
        except (OSError, IndexError):
            return False

    def age(self, dump):
        minutes = int(time.time() - os.path.getmtime(dump)) // 60
        return f"{minutes // 60} ч {minutes % 60} мин"

    # images
    def image_id(self, name):
        return self._ask("docker", "image", "inspect", "--format", "{{.Id}}", name) or None

    def tag(self, image, name):
        if self._run("docker", "tag", image, name):
            raise OSError(f"docker не назвал образ {name}")

    def image_head(self):
        """The migration the code in erp-next:latest expects."""
        return (self._ask("docker", "run", "--rm", "--network", "none", LATEST, "alembic", "heads").split() or [None])[0]

    def keep(self, image, name):
        if image:  # a clean-up of unused images must not take it
            self.tag(image, name)

    def untag(self):
        self._run("docker", "image", "rm", KEEP_OLD, quiet=True)

    def build_command(self, folder, revision):
        path = (self.home / folder).as_posix()
        return f"  docker build -t {KEEP_OLD} --build-arg APP_REVISION={revision} -f {path}/Dockerfile {path}"

    # containers and the database
    def up(self):
        return self._erp("up", "-d") == 0

    def stop_apps(self):
        return self._erp("stop", "api", "worker") == 0

    def running_image(self):
        """The image the API container that runs now was made from: after a cut the tag may already mean another one."""
        container = self._ask(self.bash, self.home / "app" / "deploy" / "erp.sh", "ps", "-q", "api", must=True)
        return self._ask("docker", "inspect", "--format", "{{.Image}}", container.split()[0], must=True) if container else None

    def recreate_apps(self):
        """Containers of the code and image in place now, not started: `start` alone would run the old ones."""
        return self._erp("up", "--no-start", "--no-deps", "--force-recreate", "api", "worker") == 0

    def start_db(self):
        return self._erp("up", "-d", "db") == 0

    def db_revision(self, wait=False):
        until = time.monotonic() + (self.pull_wait if wait else 0)
        while True:
            rows = self._ask(self.bash, self.home / "app" / "deploy" / "erp.sh", "exec", "-T", "db", "psql", "-U", "erp", "-d", "erp",
                             "-tAc", "SELECT version_num FROM alembic_version").split()
            if len(rows) == 1:
                return rows[0]
            if time.monotonic() >= until:
                return None
            time.sleep(5)

    def answers(self, seconds, head=None):
        """Does the API answer from the database at `head` (from whatever is there, when nothing is expected)?"""
        until = time.monotonic() + int(os.environ.get("ERP_HEALTH_SECONDS", seconds))
        while True:
            now = self.db_revision()
            if now and head in (None, now) and self._erp("exec", "-T", "api", "python", "-", now, script=self.scripts["health"], quiet=True) == 0:
                return True
            if time.monotonic() >= until:
                return False
            time.sleep(5)

    def wait_dumps(self):
        """`up -d` may recreate the backup container: a dump in progress is let finish."""
        if (self.home / "backups").is_dir():
            self._run("flock", "-w", "900", self.home / "backups" / ".lock", "true", quiet=True)

    def stop_migration(self):
        self._run("docker", "rm", "-f", "erp-migrate", quiet=True)  # left running it would go on beside us; its transaction rolls back

    def final_dump(self):
        name = os.environ["ERP_UPDATE_STAMP"] + "-final"
        script = (self.home / "app" / "deploy" / "backup-loop.sh").read_text(encoding="utf-8")
        self._erp("exec", "-T", "backup", "bash", "-s", "--", "--pre-update", name, script=script)
        dump = f"{self.home.as_posix()}/backups/pre-update/erp_{name}.dump"
        if not self.dump_ok(dump):
            return None
        for path in (dump, dump + ".sha256", os.path.dirname(dump)):  # the mark is about to name it as the way back
            to_disk(path)
        return dump

    def clear_snapshots(self):
        folder = self.dir / "integrity"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("before.json", "after.json"):
            (folder / name).unlink(missing_ok=True)
        try:
            os.chown(folder, 10001, -1)
        except (OSError, AttributeError):
            pass

    def has_snapshot(self):
        try:
            return (self.dir / "integrity" / "before.json").stat().st_size > 0
        except OSError:
            return False

    def migrate(self, part):
        """In a container of erp-next:latest: `full` — snapshot, upgrade, snapshot, compare; `check` — upgrade again (a cut
        may have come after its COMMIT, before the foreign keys became deferrable), snapshot, compare; `upgrade` alone."""
        script = {"full": self.scripts["migrate"], "check": self.scripts["check"], "upgrade": "alembic upgrade head\n"}[part]
        self.stop_migration()
        return self._erp("run", "--rm", "--no-deps", "-T", "--name", "erp-migrate", "-v", f"{self.dir.as_posix()}/integrity:/integrity",
                         "-e", "INTEGRITY_DIR=/integrity", "api", "sh", "-s", script=script)

    def restore(self, dump, stays_down=True):
        """restore.sh: the dump into a new database, checked, a dump of the database being replaced, then the exchange. `stays_down`:
        when it does not go, the API is not started again — it waited for a decision, or its containers are being replaced."""
        return self._run(self.bash, self.home / "app" / "deploy" / "restore.sh", dump,
                         env={"ERP_HOLD_OK": "1", "ERP_RESTORING": "1", "ERP_KEEP_STOPPED": str(int(stays_down))})

    def after_update(self):
        script = self.home / "app" / "deploy" / "after-update.sh"
        done = subprocess.run([self.bash, str(script)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=sys.stdout, encoding="utf-8")
        return done.stdout.strip()  # what the result of the update should mention

    # words
    def now(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def say(self, text):
        print(f"== {text}", flush=True)

    def status(self, kind, text, next_step, quiet):
        """Caddy gives update-status.json to anyone: our own words only, never a line of a log."""
        body = {"ok": False, "kind": kind, "reason": text[:700], "retry": next_step or None}
        try:
            old = json.loads(self.read("update-status.json") or "{}")
        except ValueError:
            old = {}
        if quiet and {key: old.get(key) for key in body} == body:
            return
        self.save("update-status.json", json.dumps({**body, "finished_at": self.now()}, ensure_ascii=False))
        (self.dir / "update-status.json").chmod(0o644)

    def status_clear(self):
        self.remove("update-status.json")

    def result(self, ok, step, text, mark, revision=None):
        try:
            last = json.loads(self.read("update-result.json") or "{}") if mark is None else {}  # nothing about the database is new
            head, was = last.get("migration"), last.get("db_revision")
        except (ValueError, AttributeError):
            head = was = None
        if mark:
            head, was = mark.get("head"), mark.get("from_db") or mark.get("was")
        body = {"ok": ok, "step": step, "message": text, "revision": revision or mark["rev"], "migration": head or "",
                "db_revision": was or "", "approve": "", "finished_at": self.now()}
        self.save("update-result.json", json.dumps(body, ensure_ascii=False))
        (self.dir / "update-result.json").chmod(0o644)

    # a run of the automatic update
    def take_approval(self):
        """The DESTRUCTIVE revision the owner has allowed, within an hour of the request; gone with this run."""
        path = self.dir / "migration-approved"
        try:
            fresh = time.time() - path.stat().st_mtime <= 3600
            text = path.read_text(encoding="utf-8") if fresh else ""
        except OSError:
            return ""
        path.unlink(missing_ok=True)
        return text.strip()

    def take_request(self):
        (self.home / "update-now").unlink(missing_ok=True)

    def _git(self, *words, limit=600, output=None):
        try:
            return subprocess.run(["git", *map(str, words)], stdin=subprocess.DEVNULL, stdout=output or subprocess.DEVNULL,
                                  stderr=subprocess.STDOUT if output else subprocess.DEVNULL, timeout=limit, check=False).returncode
        except subprocess.TimeoutExpired:
            return 124

    def fetch(self):
        """Bounded in time (19.11.2026: an unbounded fetch hung 33 min). github.com goes away for minutes at a time (three times
        in the night of 23.12.2026): asked three times; a download that ran out of its time is not started over."""
        source, repository = self.home / "src", os.environ.get("ERP_GIT_REPO", "git@github.com:artemiyfraxis-source/ERP_NEXT.git")
        for attempt in (1, 2, 3):
            if not (source / ".git").is_dir():
                self.remove_tree("src")
                code = self._git("clone", "-q", "--branch", "main", repository, source, limit=900)
                if code:
                    self.remove_tree("src")
            else:
                code = 0
            code = code or self._git("-C", source, "fetch", "-q", "origin", "main")
            if code == 0:
                return ""
            if code == 124:
                return "загрузка с GitHub не уложилась в отведённое время"
            if attempt < 3:
                self.say(f"GitHub не ответил (попытка {attempt} из 3)")
                time.sleep(int(os.environ.get("ERP_FETCH_PAUSE", "60")))
        return "сервер не достучался до GitHub"

    def main_head(self):
        return self._ask("git", "-C", self.home / "src", "rev-parse", "origin/main")

    def unpack(self, revision):
        self.remove_tree("app.new")
        new = self.home / "app.new"
        new.mkdir()
        pack = subprocess.Popen(["git", "-C", str(self.home / "src"), "archive", "origin/main"], stdout=subprocess.PIPE)
        tar = subprocess.run([self.bash, "-c", 'exec tar -x -C "$1"', "_", new.as_posix()], stdin=pack.stdout)
        if pack.stdout:
            pack.stdout.close()
        if pack.wait() or tar.returncode:
            raise OSError("код новой версии не распакован")
        write_whole(new / "REVISION", revision)

    def update(self, revision, approval):
        """update.sh of the new code; (installed, its own last words — any other line of the log may quote data)."""
        log = self.dir / "update-last.log"
        with open(log, "w", encoding="utf-8") as out:
            out.write(f"== обновление {self.revision('app')} → {revision}\n")
            out.flush()
            code = subprocess.run([self.bash, (self.home / "app.new" / "deploy" / "update.sh").as_posix()], stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=subprocess.STDOUT, env={**os.environ, "ERP_APPROVED_MIGRATION": approval}, close_fds=False).returncode
        words = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if line.startswith("ОБНОВЛЕНИЕ ОСТАНОВЛЕНО")]
        return code == 0, words[-1] if words else f"версия {revision} не установилась, журнал на сервере: erp-update status"


def main(arguments):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
        sys.stderr.reconfigure(encoding="utf-8")
    server = Server(os.environ["ERP_HOME"])
    machine, command = Machine(server), arguments[0] if arguments else ""
    code = None
    try:
        if command in ("run", "run-asked", "install", "recover", "accept", "restore", "restore-by-hand"):
            server.load()
        if command in ("run", "run-asked"):
            return machine.run(asked=command == "run-asked")
        if command == "ready":
            machine.ready()
            return 0
        if command == "next":
            print(machine.next_step())
            return 0
        if command == "may-start":
            machine.may_start(arguments[1:])
            return 0
        if command == "place":
            print("place" if machine.place(arguments[1]) else "place-timer-off")
            return 0
        if command == "install":
            revision, db, head, migrate, unpacked, pinned = arguments[1:7]
            try:
                installed, step, text = machine.install(revision, db, head, migrate == "1", unpacked == "1", pinned == "1")
            except Refused as refused:
                installed, step, text = False, "switch", str(refused)
            except OSError as error:  # the mark is on disk: recover.sh goes on from it
                installed, step, text = False, "switch", f"сбой при переключении ({error.strerror or error}) — приводит в порядок recover.sh"
            if not installed:
                server.result(False, step, text, {"head": head, "was": db}, revision)
                print(f"ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ({step}): {text}")
            return 0 if installed else 1
        if command == "recover":
            site = machine.tick(look=int(os.environ.get("ERP_LOOK_SECONDS", "60")), start=int(os.environ.get("ERP_START_SECONDS", "300")))
        elif command == "accept":
            site = machine.after_command(machine.accept())
        elif command == "restore":
            site = machine.after_command(machine.restore(sure="--lose-data-since-dump" in arguments))
        elif command == "restore-by-hand":
            code, site = machine.restore_by_hand(arguments[1], over="--over-update" in arguments)
            machine.after_command(site)
        else:
            print("serverstate.py: run | run-asked | ready | next | may-start | place | install | recover | accept | restore | restore-by-hand",
                  file=sys.stderr)
            return 64
    except Refused as refused:
        print(f"НЕ СДЕЛАНО: {refused}")
        return 3 if command == "may-start" else 1
    except OSError as error:
        machine.broke(error)
        print(f"СБОЙ: {error.strerror or error} — повторить ту же команду")
        return 1
    print(f"{site.text or 'сайт работает'}{'. На сервере: ' + site.command if site.command and not site.up else ''}")
    return code if code is not None else 2 if site.waits else 0 if site.up else 1


if __name__ == "__main__":
    if sys.version_info < (3, 12):
        sys.exit("нужен Python 3.12 или новее: apt-get install python3")
    sys.exit(main(sys.argv[1:]))
