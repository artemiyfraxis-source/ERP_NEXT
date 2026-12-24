"""Python 3.12 or newer, standard library only: runs on the server's own python3.

One situation: a migration has changed the production database and its integrity check is not green. The API and the worker stay
stopped, nothing is installed over it, and the owner says which way out: recover.sh --accept or recover.sh --restore.

$ERP_HOME/status/update-hold, written whole (tmp, fsync, rename, fsync of the folder); nothing is installed while it is there:
    red         update.sh writes it BEFORE the migration starts and takes it off when the check is green: cut off anywhere in
                between, the server reads as red. It names both versions, both images and the dump taken right before.
    restored    the database is at the migration before again (--restore, or --accept of one that is). main still has the version that was given up, so the timer installs nothing; the
                button does, and takes this off.
    unreadable  empty, damaged, or written by a version this one does not know: the same as red, but a person has to look first
                (deploy/README.md «Отметка не читается»).
Everything else around an update is update.sh and auto-update.sh as before. Tried out by test/deploy/serverstate_test.py: every
sequence of events, with a power cut at every step and with every operation failing.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

LATEST = "erp-next:latest"
README = "deploy/README.md «Отметка не читается»"
FIELDS = {"red": ("rev", "head", "image", "old", "was", "old_image", "dump"), "restored": ("rev", "old", "dump")}


class Refused(Exception):
    """Nothing has been changed; the text says why."""


class NotDone(Exception):
    """Begun and not finished: HOLD stands, the same command may be repeated."""


class Machine:
    def __init__(self, server):
        self.s = server

    def hold(self):
        text = self.s.read_hold()
        if text is None:
            return None
        try:
            hold = json.loads(text)
            if all(hold[field] and isinstance(hold[field], str) for field in FIELDS[hold["state"]]):
                return hold
        except (ValueError, KeyError, TypeError):
            pass
        return {"state": "unreadable"}

    def refusal(self, asked):
        """Why auto-update.sh must not install anything now; "" — it may. `asked` — the button, a person is there."""
        hold = self.hold()
        decided = hold and (hold["state"] == "restored" or hold.get("accepted"))
        if hold is None or decided and asked:
            return ""
        if hold["state"] == "restored":
            return (f"Обновление до {hold['rev']} отменено владельцем, на месте база и версия до него — {hold['old']}. "
                    "По расписанию ничего не ставится, пока не нажата кнопка «Обновить сервер»")
        if hold["state"] == "unreadable":
            return f"Автообновления остановлены: отметка status/update-hold не читается. Что сделать на сервере — {README}"
        if hold.get("accepted"):
            return (f"Данные после миграции до {hold['head']} владелец принял, но {hold['rev']} не отвечает. Исправление с main ставит кнопка "
                    f"«Обновить сервер», по расписанию — ничего. Вернуть базу из копии и версию {hold['old']} — на сервере: {self.s.command} --restore")
        return (f"Сверка данных после миграции до {hold['head']} не зелёная — решает владелец, до этого ничего не ставится. На сервере: "
                f"{self.s.command} --accept — данные верные, работать на них; {self.s.command} --restore — вернуть базу из копии "
                f"перед миграцией и версию {hold['old']}")

    def update_refusal(self):
        """The same for update.sh, whoever has started it: auto-update.sh of an older version knows nothing of HOLD."""
        hold = self.hold()
        if hold and not self.refusal(True) and not self.s.knows_hold("app"):
            return f"{self.refusal(False)}. Версия на сервере кнопку от расписания не отличает: разрешить — sudo rm {self.s.hold_path}"
        return self.refusal(True)

    def protect(self):
        """Before a dump that rotates the older ones away. No list — no rotation (backup-loop.sh `keep_newest`)."""
        hold = self.hold() or {}
        self.s.save_protected([] if not hold else [hold["dump"]] if "dump" in hold else ["*"])

    # ── update.sh around the migration ───────────────────────────────────────────────────────────

    def red(self, **facts):
        before = self.hold()
        if not all(facts.values()):
            raise OSError("не известны код, образ или копия, к которым возвращаться")
        self.s.dump_to_disk(facts["dump"])  # the way back, before anything says that there is one
        self.s.save_protected([*filter(None, [(before or {}).get("dump")]), facts["dump"]])  # both: cut off here, the old mark stands
        self.s.save_hold(json.dumps({"state": "red", **facts, "since": self.s.now(), **({"held": "1"} if before else {})}, ensure_ascii=False))

    def not_changed(self, dump):
        """The migration that `dump` was taken before has not changed the database, and the version before works again."""
        hold = self.hold() or {}
        if hold.get("state") != "red" or hold["dump"] != dump:
            return  # its mark was never written: what is there is an earlier one
        self._back(hold, True) if hold.get("held") else self.s.remove_hold()  # HOLD had stood: the timer still waits for the button

    # ── The owner's two commands ─────────────────────────────────────────────────────────────────

    def _red(self):
        hold = self.hold()
        if hold and hold["state"] == "unreadable":
            raise Refused(f"отметка status/update-hold не читается — {README}")
        if not hold or hold["state"] != "red":
            raise Refused("решать нечего: ни одна сверка не ждёт")
        return hold

    def _version(self, revision, image):
        """→ the folder with its code and its image; both are looked for before anything is touched."""
        folder = next((name for name in ("app", "app.prev", "app.failed", "app.new") if self.s.revision(name) == revision), None)
        if not folder:
            raise Refused(f"кода версии {revision} на сервере нет — deploy/README.md «Ручное восстановление»")
        rebuilt = f"erp-next:{revision}"
        found = self.s.image_id(image) or self.s.image_id(rebuilt)
        if not found:
            raise Refused(f"образа версии {revision} нет. Собрать и повторить: {self.s.build_command(rebuilt, folder, revision)}")
        return folder, found

    def _put_in_place(self, folder, image):
        if not self.s.stop_apps():
            raise NotDone("не остановились api и worker")
        if folder != "app":
            self.s.exchange("app", folder)
        if not self.s.tag(image, LATEST) or not self.s.recreate_apps():
            raise NotDone("docker не переключил образ")

    def accept(self):
        """The database stays as it is; the version that fits it runs."""
        hold = self._red()
        now = self.s.db_revision()
        if now not in (hold["head"], hold["was"]):
            raise Refused(f"база на ревизии {now}, её не понимает ни {hold['rev']}, ни {hold['old']} — вернуть копию: {self.s.command} --restore"
                          if now else "база не отвечает — ./erp.sh logs db")
        revision = hold["rev"] if now == hold["head"] else hold["old"]
        folder, image = self._version(revision, hold["image"] if now == hold["head"] else hold["old_image"])
        # From here on people may work, and --restore has to say so.
        self.s.save_hold(json.dumps({**hold, "worked": "1", **({"accepted": "1"} if now == hold["head"] else {})}, ensure_ascii=False))
        self._put_in_place(folder, image)
        works = self.s.up() and self.s.answers(now)
        if now == hold["was"]:  # the migration is not in the database: there is nothing left to decide, only main to be fixed
            return self._back(hold, works)
        if not works:
            raise NotDone(f"версия {revision} не отвечает — журнал: ./erp.sh logs api")
        notes = self.s.after_update()
        self.s.remove_hold()
        self.s.banner("")
        text = f"сверку принял владелец; работает {revision}, база на {now}{notes}"
        self.s.result(text, revision, now)
        return text

    def restore(self, sure=False):
        """The dump taken right before the migration, and the version that worked with it. Repeated, it does all of it again."""
        hold = self._red()
        folder, image = self._version(hold["old"], hold["old_image"])
        if not self.s.dump_ok(hold["dump"]):
            raise Refused(f"копия {hold['dump']} пропала или повреждена. Оставить базу как есть — {self.s.command} --accept; "
                          "другая копия — deploy/README.md «Ручное восстановление»")
        if not self.s.db_revision():
            raise Refused("база не отвечает — ./erp.sh logs db")
        started = self.s.started_since(hold["dump"])  # not «does it answer now»: it may have worked for a day and be down again
        if started is None:
            raise Refused("docker не отвечает")
        worked = hold.get("worked") or started
        if worked and not sure:
            raise Refused(f"после этой копии сайт запускали: всё, что записали за {self.s.age(hold['dump'])} после копии, пропадёт. Точно вернуть — "
                          f"{self.s.command} --restore --lose-data-since-dump")
        if worked and not hold.get("worked"):  # said again if this does not go through
            self.s.save_hold(json.dumps({**hold, "worked": "1"}, ensure_ascii=False))
        self._put_in_place(folder, image)
        before = self.s.db_oid()
        code = self.s.restore(hold["dump"]) if before else None
        after = self.s.db_oid()
        # Not by the revision: a database restored by hand from another dump has it too. The exchange makes `erp` another database.
        # 0 — in place and the version before answers; 3 — in place, but that version does not fit it (it had not worked before either).
        if code not in (0, 3) or not after or after == before or self.s.db_revision() != hold["was"]:
            self.s.stop_apps()  # restore.sh starts them again when it has not gone through
            raise NotDone(f"копия {hold['dump']} не восстановлена (код {code}), " +
                          ("база прежняя" if after == before else "какая база на месте — status/restore-result.json"))
        return self._back(hold, self.s.up() and self.s.answers(hold["was"]))

    def _back(self, hold, works):
        self.s.save_hold(json.dumps({"state": "restored", **{key: hold[key] for key in ("rev", "old", "dump")}, "since": self.s.now()}, ensure_ascii=False))
        text = self.refusal(False) + ("" if works else f". САЙТ НЕ ПОДНЯТ: {hold['old']} не отвечает — журнал: ./erp.sh logs api")
        self.s.banner(text)
        return text


# ── The real server ──────────────────────────────────────────────────────────────────────────────


class Server:
    def __init__(self, home):
        self.home, self.status = Path(home), Path(home) / "status"
        self.hold_path = f"{self.home.as_posix()}/status/update-hold"
        self.command = f"sudo bash {self.home.as_posix()}/recover/recover.sh"
        self.bash = os.environ.get("ERP_BASH", "bash")

    # files
    def _write(self, path, text):
        new = path.with_name(path.name + ".tmp")
        with open(new, "w", encoding="utf-8", newline="\n") as out:
            out.write(text + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(new, path)
        self._to_disk(path.parent)

    @staticmethod
    def _to_disk(path):
        if os.name != "nt":
            handle = os.open(path, os.O_RDONLY)
            try:
                os.fsync(handle)
            finally:
                os.close(handle)

    def read_hold(self):
        try:
            return Path(self.hold_path).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return None
        except OSError:
            return ""

    def save_hold(self, text):
        self._write(Path(self.hold_path), text)

    def remove_hold(self):
        Path(self.hold_path).unlink(missing_ok=True)
        self._to_disk(self.status)

    def save_protected(self, dumps):
        self._write(self.home / "backups" / ".protected", "\n".join(dump.removeprefix(f"{self.home.as_posix()}/backups/") for dump in dumps))

    def revision(self, folder):
        try:
            return (self.home / folder / "REVISION").read_text(encoding="utf-8").strip() or "?"
        except OSError:
            return "?" if (self.home / folder).is_dir() else None

    def knows_hold(self, folder):
        return (self.home / folder / "deploy" / "serverstate.py").is_file()

    def exchange(self, one, two):
        """The two folders trade names in one step: there is always an app/ — the timers' scripts live in it."""
        first, second = self.home / one, self.home / two
        libc = ctypes.CDLL(None) if sys.platform == "linux" else None
        if not libc or not hasattr(libc, "renameat2") or libc.renameat2(-100, os.fsencode(first), -100, os.fsencode(second), 2) != 0:
            aside = self.home / f"{one}.swap"
            first.rename(aside)
            second.rename(first)
            aside.rename(second)
        self._to_disk(self.home)

    def dump_to_disk(self, dump):
        for path in (dump, dump + ".sha256", os.path.dirname(dump)):
            self._to_disk(path)

    def dump_ok(self, dump):
        try:
            with open(dump, "rb") as source:
                return Path(dump + ".sha256").read_text(encoding="utf-8").split()[0] == hashlib.file_digest(source, "sha256").hexdigest()
        except (OSError, IndexError):
            return False

    def age(self, dump):
        minutes = int(time.time() - os.path.getmtime(dump)) // 60
        return f"{minutes // 60} ч {minutes % 60} мин"

    # docker
    def _run(self, *words, text=None):
        return subprocess.run([self.bash, "-c", 'exec "$@"', "_", *map(str, words)], encoding="utf-8", capture_output=True,
                              **({"input": text} if text is not None else {"stdin": subprocess.DEVNULL}))

    def _erp(self, *words, **options):
        done = self._run(self.bash, self.home / "app" / "deploy" / "erp.sh", *words, **options)
        return done.stdout.strip() if done.returncode == 0 else None

    def _query(self, database, sql):
        rows = (self._erp("exec", "-T", "db", "psql", "-U", "erp", "-d", database, "-tAc", sql) or "").split()
        return rows[0] if len(rows) == 1 else None

    def db_revision(self):
        return self._query("erp", "SELECT version_num FROM alembic_version")

    def db_oid(self):
        return self._query("postgres", "SELECT oid FROM pg_database WHERE datname = 'erp'")

    def image_id(self, name):
        done = self._run("docker", "image", "inspect", "--format", "{{.Id}}", name)
        return done.stdout.strip() or None if done.returncode == 0 else None

    def build_command(self, tag, folder, revision):
        path = (self.home / folder).as_posix()
        return f"docker build -t {tag} --build-arg APP_REVISION={revision} -f {path}/Dockerfile {path}"

    def tag(self, image, name):
        return self._run("docker", "tag", image, name).returncode == 0

    def stop_apps(self):
        return self._erp("stop", "api", "worker") is not None

    def recreate_apps(self):
        """Containers of the code and image in place now, not started: restore.sh starts the ones that are there."""
        return self._erp("up", "--no-start", "--no-deps", "--force-recreate", "api", "worker") is not None

    def up(self):
        return self._erp("up", "-d") is not None

    def started_since(self, dump):
        """Was the API's container started after the dump was taken? None — docker does not say."""
        container = self._erp("ps", "-a", "-q", "api")
        if not container:
            return None if container is None else False
        done = self._run("docker", "inspect", "--format", "{{.State.StartedAt}}", container.split()[0])
        taken = datetime.datetime.fromtimestamp(os.path.getmtime(dump), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        return done.stdout.strip()[:19] >= taken if done.returncode == 0 else None

    def answers(self, head):
        """Does the API answer from the database at `head`?"""
        script = self._run(self.bash, self.home / "app" / "deploy" / "rehearse.sh", "health-script").stdout
        tries = int(os.environ.get("ERP_HEALTH_TRIES", "60")) if script else 0
        for attempt in range(tries):
            if self._erp("exec", "-T", "api", "python", "-", head, text=script) is not None:
                return True
            if attempt < tries - 1:
                time.sleep(3)
        return False

    def restore(self, dump):
        return subprocess.run([self.bash, (self.home / "app" / "deploy" / "restore.sh").as_posix(), dump], stdin=subprocess.DEVNULL).returncode

    def after_update(self):
        done = subprocess.run([self.bash, (self.home / "app" / "deploy" / "after-update.sh").as_posix()], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, encoding="utf-8")
        return done.stdout.strip()  # what the result of the update should mention

    # words
    def now(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _public(self, name, body):
        self._write(self.status / name, json.dumps({**body, "finished_at": self.now()}, ensure_ascii=False))
        (self.status / name).chmod(0o644)

    def banner(self, text):
        """Caddy gives this file to anyone: our own words only."""
        if text:
            self._public("update-status.json", {"ok": False, "kind": "update", "reason": text, "retry": None})
        else:
            (self.status / "update-status.json").unlink(missing_ok=True)

    def result(self, text, revision, head):
        self._public("update-result.json", {"ok": True, "step": "finished", "message": text, "revision": revision, "migration": head,
                                            "db_revision": head, "approve": ""})


def main(arguments):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    server = Server(os.environ["ERP_HOME"])
    machine, command = Machine(server), arguments[0] if arguments else ""
    try:
        if command in ("refusal", "refusal-asked", "update-refusal"):
            text = machine.update_refusal() if command == "update-refusal" else machine.refusal(command == "refusal-asked")
            print(text)
            return 1 if text else 0
        if command == "is-not-red":  # did the update to this version end red? A failure to answer means it did
            hold = machine.hold() or {}
            return 1 if hold.get("state") == "unreadable" or hold.get("state") == "red" and hold["rev"] == arguments[1] else 0
        if command == "red":
            machine.red(**dict(zip(FIELDS["red"], arguments[1:], strict=True)))
        elif command in ("protect", "not-changed"):
            machine.protect() if command == "protect" else machine.not_changed(arguments[1])
        elif command == "clear":
            server.remove_hold()
        elif command in ("accept", "restore"):
            print("ГОТОВО: " + (machine.accept() if command == "accept" else machine.restore("--lose-data-since-dump" in arguments)))
        else:
            print("serverstate.py: см. начало файла", file=sys.stderr)
            return 64
        return 0
    except Refused as error:
        print(f"НЕ СДЕЛАНО: {error}")
    except (NotDone, OSError) as error:
        print(f"НЕ ЗАКОНЧЕНО: {error}. Автообновления стоят; повторить команду или выбрать другую")
        if command in ("accept", "restore"):
            try:
                server.banner(f"{machine.refusal(False)}. Последняя попытка не закончена: {error if isinstance(error, NotDone) else 'сбой на сервере'}")
            except OSError:
                pass  # not even that can be written
    return 1


if __name__ == "__main__":
    if sys.version_info < (3, 12):
        sys.exit("нужен Python 3.12 или новее: apt-get install -y python3")
    sys.exit(main(sys.argv[1:]))
