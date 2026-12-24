"""Python 3.12 or newer, standard library only: runs on the server's own python3.

One situation: a migration has changed the production database and its integrity check is not green. The API and the worker stay
stopped, nothing is installed over it, and the owner says which way out: recover.sh --accept or recover.sh --restore.

$ERP_HOME/status/update-hold, written whole (tmp, fsync, rename, fsync of the folder); nothing is installed while it is there:
    red         update.sh writes it BEFORE the migration starts and takes it off when the check is green: cut off anywhere in
                between, the server reads as red. It names both versions, both images and the dump taken right before.
                `accepted` — the data is taken (by the owner, or a green check after an earlier decision), but the version does not answer: the button may bring a fix. While that
                fix is being put in, `earlier` is this mark whole, and the way back still leads to the version that worked.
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
import shutil
import subprocess
import sys
import time
from pathlib import Path

LATEST = "erp-next:latest"
KEPT = ("recover/app", "recover/app.2")  # where no update wipes the code either command needs (`keep_code`)
PLACES = ("app", "app.prev", "app.failed", "app.new", *KEPT)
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
            return (f"Данные после миграции до {hold['head']} приняты, но {hold['rev']} не отвечает. Исправление с main ставит кнопка "
                    f"«Обновить сервер», по расписанию — ничего. Вернуть базу из копии и версию {hold['old']} — на сервере: {self.s.command} --restore")
        return (f"Сверка данных после миграции до {hold['head']} не зелёная или не закончена — решает владелец, до этого ничего не ставится. На сервере: "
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
        named = {one["dump"] for one in (hold, hold.get("earlier") or {}) if "dump" in one}
        self.s.save_protected(["*"] if hold.get("state") == "unreadable" else sorted(named))

    # ── update.sh around the migration ───────────────────────────────────────────────────────────

    def red(self, **facts):
        earlier = self.hold() or {}
        earlier.pop("earlier", None)
        if not all(facts.values()):
            raise OSError("не известны код, образ или копия, к которым возвращаться")
        self.s.dump_to_disk(facts["dump"])  # the way back, before anything says that there is one
        taken = facts["dump"]
        if earlier.get("accepted"):  # that version has never answered: back means past it, to the one that worked
            facts |= {key: earlier[key] for key in ("old", "was", "old_image", "dump", "worked") if key in earlier}
        self.s.write_way_back(facts["old"], facts["dump"])  # for a person, should the mark be damaged (README.md)
        self.s.save_protected(sorted({facts["dump"], earlier.get("dump", taken)}))  # both: cut off here, the earlier mark stands
        self.s.save_hold(json.dumps({"state": "red", **facts, "since": self.s.now(), "taken": taken, **({"earlier": earlier} if earlier else {})},
                                    ensure_ascii=False))

    def checked(self):
        """The check is green. After an earlier decision the mark goes only when the version answers: until then the way back is needed."""
        hold = self.hold() or {}
        if "earlier" in hold:
            self._save({**{key: value for key, value in hold.items() if key != "earlier"}, "accepted": "1"})
        else:
            self.s.remove_hold()

    def not_changed(self, taken):
        """The migration that the dump `taken` was made before has not changed the database: all is as it was, the mark too."""
        hold = self.hold() or {}
        if hold.get("state") == "red" and hold.get("taken") == taken:  # otherwise its mark was never written
            self._save(hold["earlier"]) if "earlier" in hold else self.s.remove_hold()

    def keep_code(self):
        """The code of the version to go back to, and of the one that was accepted, leaves the folders the next update wipes."""
        hold = self.hold() or {}
        needed = [hold["old"], hold["rev"]] if hold.get("state") == "red" else []
        for code in needed:
            folder = next((name for name in ("app", *KEPT, *PLACES) if self.s.revision(name) == code), "app")
            if folder != "app" and folder not in KEPT:
                self.s.move(folder, next(place for place in KEPT if self.s.revision(place) not in needed))

    def clear(self):
        self.s.remove_hold()
        self.s.banner("")
        self.s.forget_code()

    def _save(self, hold):
        self.s.save_hold(json.dumps(hold, ensure_ascii=False))

    # ── The owner's two commands ─────────────────────────────────────────────────────────────────

    def _red(self):
        hold = self.hold()
        if hold and hold["state"] == "unreadable":
            raise Refused(f"отметка status/update-hold не читается — {README}")
        if not hold or hold["state"] != "red":
            raise Refused("решать нечего: ни одна сверка не ждёт")
        # A migration outlives the update.sh that has started it: decided now, the database would change afterwards.
        self.s.stop_migration()
        busy = self.s.one_off_commands()
        if busy is None:
            raise Refused("docker не отвечает")
        if busy:
            raise Refused(f"ещё работает разовая команда: {busy}. Дождаться её или docker stop {busy}, затем повторить")
        return hold

    def _version(self, revision, image):
        """→ the folder with its code and its image; both are looked for before anything is touched."""
        folder = next((name for name in PLACES if self.s.revision(name) == revision), None)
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
        now, earlier = self.s.db_revision(), hold.get("earlier") or {}
        if earlier.get("accepted") and now == earlier["head"] != hold["head"]:
            self._save(earlier)  # the fix has not reached the database: what was decided before it is still the question
            return self.accept()
        if now not in (hold["head"], hold["was"]):
            raise Refused(f"база на ревизии {now}, её не понимает ни {hold['rev']}, ни {hold['old']} — вернуть копию: {self.s.command} --restore"
                          if now else "база не отвечает — ./erp.sh logs db")
        revision = hold["rev"] if now == hold["head"] else hold["old"]
        folder, image = self._version(revision, hold["image"] if now == hold["head"] else hold["old_image"])
        hold["worked"] = "1"  # from here on people may work, and --restore has to say so
        self._save(hold)
        self._put_in_place(folder, image)
        works = self.s.up() and self.s.answers(now)
        if now == hold["was"]:  # the migration is not in the database: there is nothing left to decide, only main to be fixed
            return self._back(hold, works)
        if not works:
            self.keep_code()
            self._save({**hold, "accepted": "1"})
            raise NotDone(f"версия {revision} не отвечает — журнал: ./erp.sh logs api")
        notes = self.s.after_update()
        self.clear()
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
        if worked:  # said again if this does not go through; and what was accepted no longer is: the button must not go over a half-done way back
            hold = {key: value for key, value in hold.items() if key != "accepted"} | {"worked": "1"}
            self._save(hold)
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
        earlier = hold.get("earlier") or {}  # the owner had gone back once before already: that is what stands
        self._save(earlier if earlier.get("state") == "restored" else
                   {"state": "restored", **{key: hold[key] for key in ("rev", "old", "dump")}, "since": self.s.now()})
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

    def write_way_back(self, revision, dump):
        (self.home / "recover").mkdir(exist_ok=True)
        self._write(self.home / "recover" / "way-back.txt", f"версия {revision}\nкопия {dump}")

    def save_protected(self, dumps):
        (self.home / "backups").mkdir(exist_ok=True)
        self._write(self.home / "backups" / ".protected", "\n".join(dump.removeprefix(f"{self.home.as_posix()}/backups/") for dump in dumps))

    def revision(self, folder):
        try:
            return (self.home / folder / "REVISION").read_text(encoding="utf-8").strip() or "?"
        except OSError:
            return "?" if (self.home / folder).is_dir() else None

    def knows_hold(self, folder):
        return (self.home / folder / "deploy" / "serverstate.py").is_file()

    def move(self, folder, to):
        shutil.rmtree(self.home / to, ignore_errors=True)
        (self.home / to).parent.mkdir(exist_ok=True)
        (self.home / folder).rename(self.home / to)
        self._to_disk((self.home / to).parent)
        self._to_disk(self.home)

    def forget_code(self):
        for place in KEPT:
            shutil.rmtree(self.home / place, ignore_errors=True)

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
        except (OSError, IndexError, ValueError):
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

    def stop_migration(self):
        """update.sh names its container so; whatever it had not committed is rolled back."""
        self._run("docker", "rm", "-f", "erp-migrate")

    def _containers(self, one_off, template, *also):
        done = self._run("docker", "ps", "--filter", "label=com.docker.compose.project=erp", "--filter", f"label=com.docker.compose.oneoff={one_off}",
                         "--format", template, *also)
        return done.stdout.split() if done.returncode == 0 else None

    def one_off_commands(self):
        """The names of `run` containers that are still at work; None — docker does not say."""
        names = self._containers("True", "{{.Names}}")
        return None if names is None else " ".join(names)

    def started_since(self, dump):
        """Was the API's container started after the dump was taken? None — docker does not say."""
        containers = self._containers("False", "{{.ID}}", "-a", "--filter", "label=com.docker.compose.service=api")
        if not containers:
            return None if containers is None else False
        done = self._run("docker", "inspect", "--format", "{{.State.StartedAt}}", *containers)
        taken = datetime.datetime.fromtimestamp(os.path.getmtime(dump), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        return max(done.stdout.split(), default="")[:19] >= taken if done.returncode == 0 else None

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
        if command == "is-not-red":  # [version] — has (the update to it) not ended red? A failure to answer means it has
            hold = machine.hold() or {}
            return 1 if hold.get("state") == "unreadable" or hold.get("state") == "red" and hold["rev"] in (arguments[1:] or [hold["rev"]]) else 0
        if command == "red":
            machine.red(**dict(zip(FIELDS["red"], arguments[1:], strict=True)))
        elif command == "not-changed":
            machine.not_changed(arguments[1])
        elif command in ("protect", "keep-code", "checked", "clear"):
            {"protect": machine.protect, "keep-code": machine.keep_code, "checked": machine.checked, "clear": machine.clear}[command]()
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
