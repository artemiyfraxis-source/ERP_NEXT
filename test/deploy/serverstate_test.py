"""Every sequence of events around an update, up to five in a row, from every state — run by the production code itself
(deploy/serverstate.py) against a server kept in memory, with a power cut at every single step of every event.

    python3 test/deploy/serverstate_test.py [depth]      # prints how many sequences and transitions it went through

The server in memory is small and its future depends only on what `Lab.key` lists (folders, images, containers, database, dumps,
the files in status/, what main has). So a state that has been met before is not played again: sequences are COUNTED over the
graph of states, transitions are RUN. After every step the invariants are asserted:

    I1  the site is up, or the banner names a command — and that command, run right there, does bring the site up;
    I2  while HOLD stands nothing the timer starts installs or migrates a version — nor after any switch that has not ended in a
        version that fully answered: the lab knows by itself when that is so, and HOLD must be on disk then after any event and any cut;
    I3  the database is replaced only by a verified dump, by the owner's command, and work done since the dump is given up only
        when he said so (that restore.sh dumps the replaced database first is its own test, restore.test.sh);
    I4  code, image and database belong to one version, or there is a mark that says what to repeat;
    I5  an approval of a destructive migration is never used by the timer and never outlives a run that was asked for;
    I6  rows lost by a migration are never accepted without --accept;
    I7  success is recorded only when the database is at the migration of the version installed and its own image runs;
    I8  whenever the API runs, its container was made from the image of the code in app/ (after a cut: two minutes later);
    I9  a dump that the mark or HOLD names is there: no rotation takes it;
    I10 after a restore by hand that did not end well HOLD stands until a person has resolved it.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import inspect
import json
import multiprocessing
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))
import serverstate  # noqa: E402
from serverstate import ACCEPT, BUTTON, BY_HAND, KEEP_OLD, LATEST, RESTORE, UNREADABLE, Machine, Refused, Server  # noqa: E402

FOLDERS = ("app", "app.kept", "app.prev", "app.failed", "app.new", "app.push")
FILES = ("update-switch", "update-hold", "auto-update.state")
# A commit on main: does it bring a migration, does its API answer, does its data check turn red, is it DESTRUCTIVE.
COMMITS = {
    "good": (False, True, False, False), "good+migration": (True, True, False, False),
    "silent": (False, False, False, False), "silent+migration": (True, False, False, False),
    "red": (True, True, True, False), "red+silent": (True, False, True, False), "destructive": (True, True, False, True),
}


@functools.lru_cache(100_000)
def loaded(text):
    """For reading only."""
    return json.loads(text)


class Lab:
    """The same methods as serverstate.Server, over plain values."""

    def __init__(self):
        self.versions = {"a000000": (0, True)}  # revision → (the last migration it knows, does it answer)
        self.chain = [(False, False)]  # migrations: (loses rows, destructive)
        self.main = self.pushed = "a000000"
        self.folders = dict.fromkeys(FOLDERS) | {"app": "a000000"}
        self.tags = {LATEST: "a000000"}  # an image is named by the version it was built from
        self.images = {"a000000"}
        self.apps = ["a000000", True]  # the image api and worker were created from; do they run
        self.db = [0, False]  # migration it is at; has it lost rows
        self.dumps = {}  # path → [migration, lost rows, work has been done since]
        self.snapshot = False
        self.files = dict.fromkeys(FILES)
        self.banner = None
        self.approval = self.request = False
        # A switch has begun, and since then no version has fully answered nor has a person asked for an update. Kept by the lab, not
        # read from HOLD: while it is true HOLD must be there after every event (assert_step), and it begins as true where HOLD is.
        self.open = False
        # The run in progress.
        self.cuts = None  # the server as a power cut would leave it, one for every step
        self.log, self.github, self.stops, self.restore_fails, self.numbers = [], True, False, False, 0
        self.tag_fails = self.inspect_fails = self.blind = False  # docker; app/REVISION
        self.protected, self.by_hand = (), False
        self.room = None  # how many files can still be written; None — the disk is not full

    # -- the lab itself
    def step(self):
        """Nothing the code does later can change what is on disk now: a power cut here leaves exactly this."""
        if self.cuts is not None:
            self.cuts.append(self.copy())

    def copy(self):
        other = copy.copy(self)
        for name in ("versions", "folders", "tags", "files"):
            setattr(other, name, dict(getattr(self, name)))
        other.chain, other.images, other.apps, other.db = list(self.chain), set(self.images), list(self.apps), list(self.db)
        other.dumps, other.log, other.cuts = {path: list(dump) for path, dump in self.dumps.items()}, list(self.log), None
        return other

    def clone(self):  # before the next event
        other = self.copy()
        other.log, other.github, other.stops, other.restore_fails, other.room = [], True, False, False, None
        other.tag_fails = other.inspect_fails = other.blind = other.by_hand = False
        return other

    def forget_main(self):
        """While HOLD stands only the button looks at main, and «button: …» puts there whatever may be there. So a commit that is not
        in place anywhere is forgotten: main is what is in app/."""
        mark = loaded(self.files["update-switch"] or "{}")
        inner = [mark.get(field) or {} for field in ("under", "by_hand", "hand")]
        needed = {self.folders["app"], *(one.get(field) for one in (mark, *inner) for field in ("rev", "from", "old"))} - {None}
        self.dumps = {path: dump for path, dump in self.dumps.items() if path in self.protected}  # nothing names the others
        if self.files["update-hold"] is not None and self.main not in needed:
            self.main = self.folders["app"]
            top = max(self.db[0], *(self.versions[one][0] for one in needed), *(dump[0] for dump in self.dumps.values()), 0)
            del self.chain[top + 1:]

    def serves(self):
        image, running = self.apps
        return running and self.versions[image] == (self.db[0], True)

    def key(self):
        """All that the future depends on; versions, migrations and dumps by the order they are met in, not by name. What nothing
        refers to is left out: a folder or an image that neither the mark nor app/ names is the same as none, containers that
        do not run are made anew before they start, the snapshot is read only for a mark «switching», a migration already applied
        is only a number, and the image of what main has is built before it is used. Attempts are counted for the timer, which HOLD stops before it looks at them."""
        names, mark = {}, loaded(self.files["update-switch"]) if self.files["update-switch"] else {}
        if mark.get("state") == "paused":  # nobody can read it, so nothing but a person will ever move it
            return hashlib.blake2b(repr(("unreadable", self.serves())).encode(), digest_size=12).digest()
        # What the update came from is read only until its data is checked; `head` is only for the result.
        mark = {field: value for field, value in mark.items() if field != "head"
                and (mark["state"] == "switching" or field not in ("from", "from_db", "from_image", "by_hand", "prior"))}
        mark["hold_after"] = bool(mark.get("hold_after"))
        for field in ("under", "by_hand", "hand"):  # what is of use in them: the way back, and which question was open
            if mark.get(field):
                inner = mark.pop(field)
                mark |= {f"{field}.{key}": inner.get(key) for key in ("over", "answered", "worked")} | {f"{field}.under": bool(inner.get("under"))}
                for key in ("rev", "image", "old", "was", "dump", "old_image"):
                    mark.setdefault(key, inner.get(key)) if field != "under" else mark.update({f"under.{key}": inner.get(key)})
        needed = {self.folders["app"], *(mark.get(field) for field in ("rev", "from", "old", "under.old"))} - {None}

        def name(revision):
            return None if revision is None else names.setdefault(revision, len(names))

        seen = [name(self.folders["app"]), name(self.tags.get(LATEST)), name(self.apps[0]) if self.apps[1] else None, name(self.main)]
        for field in sorted(mark):
            value = mark[field]
            seen.append((field, name(value) if value in self.versions else "dump" if field.endswith("dump") and value else
                         "m" if field in ("head", "was", "from_db", "under.was") and value else value))
        places = tuple(sorted({names[revision] for folder, revision in self.folders.items() if folder != "app" and revision in needed}))
        dump, under = self.dumps.get(mark.get("dump")), self.dumps.get(mark.get("under.dump"))
        if mark.get("state") == "by-hand" and dump and (not mark["over"] or mark.get("under.old")):
            dump = [0, False, False]  # nothing will ask for this one again
        levels = {**({"dump": dump[0]} if dump else {}), **({"under.dump": under[0]} if under else {})}
        levels |= {field: int(mark[field][1:]) for field in ("was", "from_db", "under.was") if mark.get(field)}
        levels |= {number: self.versions[revision][0] for revision, number in names.items()}
        ahead = sorted({level for level in levels.values() if level > self.db[0]})
        between = tuple((any(lost for lost, _ in self.chain[low + 1:high + 1]), any(destroys for _, destroys in self.chain[low + 1:high + 1]))
                        for low, high in zip([self.db[0], *ahead], ahead))
        heights = tuple(sorted((str(field), ahead.index(level) + 1 if level > self.db[0] else -(level < self.db[0])) for field, level in levels.items()))
        attempts = loaded(self.files["auto-update.state"]) if self.files["auto-update.state"] else {}
        tried = min(attempts.get("attempts", 0), 3) if attempts.get("revision") == self.main else 0
        state = (tuple(seen), places, heights, between,
                tuple(self.versions[revision][1] for revision in names), tuple(revision in self.images for revision in names if revision != self.main or revision in needed),
                self.tags.get(KEEP_OLD) == mark.get("old") if mark else None, self.db[1], tuple(dump[1:]) if dump else None, tuple(under[1:]) if under else None,
                self.snapshot if mark.get("state") == "switching" else None, self.files["update-hold"] is not None, tried if self.files["update-hold"] is None else None)
        return hashlib.blake2b(repr(state).encode(), digest_size=12).digest()

    # -- files
    def read(self, name):
        return self.files[name]

    def save(self, name, text):
        if self.room is not None:
            if self.room == 0:
                raise OSError(28, "No space left on device")
            self.room -= 1
        self.step()  # before the rename: the old file is there, whole
        self.files[name] = text
        self.step()

    def remove(self, name):
        self.step()
        self.files[name] = None

    def revision(self, folder):
        return "?" if self.blind and folder == "app" else self.folders[folder]

    def exchange(self, one, two):
        self.step()
        self.folders[one], self.folders[two] = self.folders[two], self.folders[one]
        self.open = True
        self.step()

    def move(self, folder, to):
        if self.folders[folder] is not None:
            self.step()
            self.folders[to] = None
            self.step()
            self.folders[to], self.folders[folder] = self.folders[folder], None

    def remove_tree(self, folder):
        self.step()
        self.folders[folder] = None

    def knows_hold(self, folder):
        return True  # a version without serverstate.py: test/deploy/push-apply.test.sh

    def protect(self, dumps):
        if tuple(dumps) != self.protected:
            self.step()
            self.protected = tuple(dumps)

    def dump_ok(self, path):
        return path in self.dumps

    def age(self, path):
        return "1 ч 0 мин"

    # -- images
    def image_id(self, name):
        if self.inspect_fails:
            return None
        image = self.tags.get(name, name)
        return image if image in self.images else None

    def tag(self, image, name):
        self.step()
        image = self.tags.get(image, image)
        if self.tag_fails or image not in self.images:
            raise OSError("docker tag")
        self.tags[name] = image

    def image_head(self):
        return f"m{self.versions[self.tags[LATEST]][0]}"

    def keep(self, image, name):
        if image:
            self.tag(image, name)

    def untag(self):
        self.step()
        self.tags.pop(KEEP_OLD, None)

    def build_command(self, folder, revision):
        return f"docker build -t {KEEP_OLD} {folder}"

    # -- containers and the database
    def up(self):
        self.step()
        self.apps = [self.tags[LATEST], True]
        self.step()
        return True

    def stop_apps(self):
        self.step()
        self.apps[1] = False
        self.step()
        return True

    def running_image(self):
        if self.inspect_fails:
            raise OSError("docker inspect")
        return self.apps[0] if self.apps[1] else None

    def recreate_apps(self):
        self.step()
        self.apps = [self.tags[LATEST], False]
        self.step()
        return True

    def start_db(self):
        self.step()
        return True

    def db_revision(self, wait=False):
        return f"m{self.db[0]}"

    def answers(self, seconds, head=None):
        return self.serves() and head in (None, self.db_revision())

    def wait_dumps(self):
        pass

    def stop_migration(self):
        self.step()

    def final_dump(self):
        self.step()
        self.numbers += 1
        path = f"dump{self.numbers}"
        self.dumps[path] = [*self.db, False]
        self.step()
        return path

    def clear_snapshots(self):
        self.step()
        self.snapshot = False

    def has_snapshot(self):
        return self.snapshot

    def migrate(self, part):
        self.log.append("migrate")
        self.step()
        if part == "full":
            self.snapshot = True
        self.step()  # cut off here, the transaction rolls back
        target = self.versions[self.tags[LATEST]][0]
        self.db = [target, self.db[1] or any(lost for lost, _ in self.chain[self.db[0] + 1:target + 1])]
        self.step()  # committed, and nobody has heard of it
        return 24 if part != "upgrade" and self.db[1] else 0

    def restore(self, path, stays_down=True):
        """restore.sh: its steps and its exit codes."""
        assert path in self.dumps, "I3: restored from a dump that is not verified"
        assert "owner" in self.log, "I3: the database is replaced without the owner's command"
        assert not self.dumps[path][2] or self.by_hand or "sure" in self.log or "again" in self.log, "I3: work since the dump is lost without a word"
        self.step()
        if self.restore_fails == "early":
            return 1
        self.apps[1] = False
        self.step()
        if self.restore_fails == "late":
            self.apps[1] = not stays_down
            self.step()
            return 1
        before, self.db, was_open = self.db, self.dumps[path][:2], self.open
        self.open = True
        self.step()
        if self.db_revision() != self.image_head():
            return 3
        self.apps[1] = True  # `start`: the containers that are there
        self.step()
        if not self.serves():
            self.apps[1] = False
            self.step()
            self.db = before
            self.step()
            self.apps[1] = not stays_down
            self.step()
            self.open = was_open
            return 1
        self.open = was_open
        return 0

    def after_update(self):
        self.step()
        self.step()
        self.open = False
        return ""

    # -- words
    def now(self):
        return "now"

    def say(self, text):
        pass

    def status(self, kind, text, next_step, quiet):
        self.step()
        self.banner = f"{text} | {next_step}"

    def status_clear(self):
        self.step()
        self.banner = None

    def result(self, ok, step, text, mark, revision=None):
        if ok:
            head, image = (mark["head"], mark["image"]) if mark else (self.db_revision(), self.folders["app"])
            assert self.serves() and self.db_revision() == head and self.apps[0] == image == self.folders["app"], \
                f"I7: «{text}» with containers of {self.apps}, database {self.db}, code {self.folders['app']}"
        self.step()

    # -- a run of the automatic update
    def take_approval(self):
        self.step()
        approval, self.approval = self.approval, False
        return "all" if approval else ""

    def take_request(self):
        self.open = False
        self.step()
        self.request = False

    def fetch(self):
        self.step()
        return "" if self.github else "сервер не достучался до GitHub"

    def main_head(self):
        if "timer" not in self.log:  # what was unfinished is in order by now, and a person is there
            self.open = False
        return self.main

    def unpack(self, revision):
        assert not self.open or "timer" not in self.log, "I2: the timer installs after a switch that never ended in an answer"
        self.log.append("install")
        self.step()
        self.folders["app.new"] = None
        self.step()
        self.folders["app.new"] = revision

    def update(self, revision, approval):
        return self.update_sh(revision, approval)

    def update_sh(self, revision, approval, pinned=False):
        """update.sh: build, dump, rehearse — then the switch by the same `Machine`."""
        machine = Machine(self)
        try:
            machine.ready()
        except Refused as refused:
            return False, str(refused)
        self.step()
        self.images.add(revision)
        self.tags[serverstate.CANDIDATE] = revision
        head = self.versions[revision][0]
        if head < self.db[0]:
            return False, "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (plan): база новее кода"
        if self.stops:
            return False, "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (rehearsal): копия"
        if any(destroys for _, destroys in self.chain[self.db[0] + 1:head + 1]) and not approval:
            return False, "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (approval): нужна отмашка"
        try:
            installed, step, text = machine.install(revision, f"m{self.db[0]}", f"m{head}", head > self.db[0], pinned=pinned)
        except Refused as refused:
            return False, str(refused)
        return installed, f"ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ({step}): {text}"


# ── Events ───────────────────────────────────────────────────────────────────────────────────────


def commit(lab, kind):
    migration, answers, red, destructive = COMMITS[kind]
    if migration:
        lab.chain.append((red, destructive))
    lab.main = f"{len(lab.versions):07x}"
    lab.versions[lab.main] = (len(lab.chain) - 1, answers)


def timer(lab):  # 02:00 and 06:00
    lab.log.append("timer")
    Machine(lab).run(asked=False)


def button(lab):
    Machine(lab).run(asked=True)


def timer_then_button(lab):
    level = lab.db[0]
    timer(lab)
    assert lab.approval, "I5: the timer has taken the approval"
    assert not any(destroys for _, destroys in lab.chain[level + 1:lab.db[0] + 1]), "I5: the timer has run a destructive migration"
    lab.log.clear()  # what follows is another run, and somebody has asked for it
    button(lab)


def two_minutes(lab):  # update-request.sh, then recover.sh
    lab.log.append("timer")
    machine = Machine(lab)
    if machine.next_step() == "recover":
        machine.tick(look=0)


def push(lab):  # push.ps1 -Ref: push-apply.sh, then update.sh of that version
    lab.log.append("owner")
    machine = Machine(lab)
    lab.folders["app.push"] = lab.pushed
    machine.place("app.push")
    installed, _ = lab.update_sh(lab.pushed, "", pinned=True)
    assert not installed or lab.files["update-hold"] is not None, "I2: the night run would replace the version a person has chosen"


def choose(lab, kind):  # a version that is not main's
    main = lab.main
    commit(lab, kind)
    lab.pushed, lab.main = lab.main, main


def by_hand(lab, older, *words):  # restore.sh <dump>: of this very database, or one migration older
    lab.log += ["owner", "hand"]
    path = next((word for word in words if word in lab.dumps), None) or f"hand{lab.numbers}"
    lab.numbers += 1
    lab.dumps.setdefault(path, [max(lab.db[0] - older, 0), lab.db[1] and not older, False])
    lab.by_hand = True
    machine = Machine(lab)
    code, site = machine.restore_by_hand(path, over="over" in words)
    assert code == 0 or lab.files["update-hold"] is not None or lab.serves(), "I10: a restore that did not end well has left no HOLD"
    machine.after_command(site)


def newer_state(lab):  # a version from the future has written the mark
    lab.files["update-switch"] = json.dumps({"state": "paused", "rev": lab.folders["app"]})
    lab.files["update-hold"] = lab.files["update-hold"] or ""


def rotation(lab):  # backup-loop.sh `keep_newest` on many days in a row
    for path in set(lab.dumps) - set(lab.protected):
        del lab.dumps[path]


def owner(lab, command, *words):
    lab.log += ["owner", command, *words]
    machine = Machine(lab)
    mark = machine.mark()
    if mark and mark["state"] == "restoring":
        lab.log.append("again")
    try:
        site = getattr(machine, command)(*([True] if "sure" in words else []))
    except Refused as refused:
        assert command != "accept" or not mark or mark["state"] != "restoring" or RESTORE in str(refused), "I1: --accept over a half-done --restore does not say to repeat it"
        raise
    machine.after_command(site)


def events():
    """name → (what happens before it, the event)."""
    table = {}
    for name, run in (("timer", timer), ("button", button)):
        table[name] = (None, run)
        for kind in COMMITS:
            table[f"{name}: {kind}"] = (lambda lab, kind=kind: commit(lab, kind), run)
        table[f"{name}: GitHub unreachable"] = (lambda lab: setattr(lab, "github", False), run)
        table[f"{name}: stopped before the switch"] = (lambda lab: (commit(lab, "good+migration"), setattr(lab, "stops", True)), run)
        table[f"{name}: the same version, stopped before the switch"] = (lambda lab: setattr(lab, "stops", True), run)
    table["button with approval: destructive"] = (lambda lab: (commit(lab, "destructive"), setattr(lab, "approval", True)), button)
    table["button with approval"] = (lambda lab: setattr(lab, "approval", True), button)
    table["an approval waits while the timer runs"] = (lambda lab: (commit(lab, "destructive"), setattr(lab, "approval", True)), timer_then_button)
    table["2-minute timer"] = (None, two_minutes)
    table[ACCEPT] = (None, lambda lab: owner(lab, "accept"))
    table[RESTORE] = (None, lambda lab: owner(lab, "restore"))
    table[f"{RESTORE}, sure"] = (None, lambda lab: owner(lab, "restore", "sure"))
    for when in ("early", "late"):
        table[f"{RESTORE}, the dump does not restore ({when})"] = (lambda lab, when=when: setattr(lab, "restore_fails", when), lambda lab: owner(lab, "restore", "sure"))
        table[f"{BY_HAND} by hand does not restore ({when})"] = (lambda lab, when=when: setattr(lab, "restore_fails", when), lambda lab: by_hand(lab, 0, "over"))
    for older, what in ((0, "a dump of this migration"), (1, "an older dump")):
        table[f"{BY_HAND} by hand: {what}"] = (None, lambda lab, older=older: by_hand(lab, older))
        table[f"{BY_HAND} by hand --over-update: {what}"] = (None, lambda lab, older=older: by_hand(lab, older, "over"))
    for kind in ("good", "silent+migration"):
        table[f"push: {kind}"] = (lambda lab, kind=kind: choose(lab, kind), push)
    for flag, what in (("tag_fails", "docker tag fails"), ("inspect_fails", "docker inspect fails"), ("blind", "app/REVISION cannot be read")):
        fails = lambda lab, flag=flag: setattr(lab, flag, True)
        for name, run in (("timer", timer), ("button", button)):
            table[f"{name}: {what}"] = (lambda lab, fails=fails: (commit(lab, "good"), fails(lab)), run)
        table[f"2-minute timer: {what}"] = (fails, two_minutes)
        table[f"{RESTORE}: {what}"] = (fails, lambda lab: owner(lab, "restore", "sure"))
        table[f"{ACCEPT}: {what}"] = (fails, lambda lab: owner(lab, "accept"))
    table["a state of a newer version"] = (None, newer_state)
    table["dumps are rotated"] = (None, rotation)
    table[f"{RESTORE} and {ACCEPT} at once"] = (None, lambda lab: (attempt(lab, "restore", "sure"), attempt(lab, "accept")))
    for room, when in ((0, "the disk is full"), (1, "the disk is full after one file")):
        for name, run in (("timer", timer), ("button", button)):
            table[f"{name}: {when}"] = (lambda lab, room=room: (commit(lab, "good+migration"), setattr(lab, "room", room)), run)
        table[f"{RESTORE}: {when}"] = (lambda lab, room=room: setattr(lab, "room", room), lambda lab: owner(lab, "restore", "sure"))
    table["unused images are cleaned up"] = (None, lambda lab: lab.images.intersection_update({*lab.tags.values(), lab.apps[0]}))
    table["the old image is built again"] = (None, build_again)
    return table


def attempt(lab, *words):  # the second command waits for the lock and then finds what the first one has left
    try:
        owner(lab, *words)
    except Refused:
        pass


def build_again(lab):
    mark = Machine(lab).mark() or {}
    if mark.get("old") and mark["old"] in lab.folders.values():
        lab.images.add(mark["old"])
        lab.tags[KEEP_OLD] = mark["old"]


def play(before, prepare, event, cuts=False):
    """→ the server after the event, the same after a power cut at each of its steps, the refusal."""
    lab = before.clone()
    if prepare:
        prepare(lab)
    lab.open, lab.cuts, refused = lab.files["update-hold"] is not None, [] if cuts else None, None
    try:
        event(lab)
    except Refused as error:
        refused = str(error)
    except OSError as error:  # a full disk, docker: serverstate.py main() says so and ends
        refused = "broke"
        Machine(lab).broke(error)
    cut_off, lab.cuts = lab.cuts or [], None
    for one in cut_off:  # Docker starts again what was running; an hour later an approval is worth nothing
        one.approval = False
    for one in (lab, *cut_off):
        if one.db[1] and {"accept", "hand"} & set(one.log):
            left = Machine(one).mark() or {}
            if left.get("state") in (None, "started") or left["state"] == "by-hand" and not left["over"]:
                one.db[1] = False  # the owner has looked: from here on these rows are not «lost»
        if one.serves():  # people work
            for dump in one.dumps.values():
                dump[2] = True
    return lab, cut_off, refused


# ── Invariants ───────────────────────────────────────────────────────────────────────────────────


def assert_step(before, after, name, cut):
    timer_started = "timer" in after.log
    assert not after.open or after.files["update-hold"] is not None, "I2: no HOLD after a switch that did not end in an answer"
    if timer_started and before.files["update-hold"] is not None:
        assert "install" not in after.log, "I2: the timer installs while HOLD stands"
        known = {before.folders["app"], *(loaded(before.files["update-switch"] or "{}").get(key) for key in ("rev", "from", "old"))}
        assert after.folders["app"] in known, "I2: the timer has put a version in place that was not"
        assert before.files["update-switch"] or "migrate" not in after.log, "I2: the timer migrates while HOLD stands"
    if name.startswith("button") and not cut:
        assert not after.approval, "I5: the approval outlives the run it was asked for"
    if timer_started and before.main == after.main or timer_started and "approval" not in name:
        lost = [destroys for _, destroys in after.chain[before.db[0] + 1:after.db[0] + 1]]
        assert not any(lost) or before.files["update-switch"], "I5: the timer has run a destructive migration"
    mark = loaded(after.files["update-switch"] or "null")
    if mark is None:
        code, image = after.folders["app"], after.tags[LATEST]
        assert code == image and after.versions[code][0] == after.db[0], f"I4: no mark, but code {code}, image {image}, database {after.db}"
        assert not after.apps[1] or after.apps[0] == code, f"I8: code {code}, but the API runs from {after.apps[0]}"
    for file in ("update-switch", "update-hold"):
        for path in Machine(after)._dumps(Machine(after)._json(file)):
            assert path is None or path in after.dumps, f"I9: {file} names a dump that is gone"
    if after.db[1]:
        assert mark and mark["state"] in ("switching", "red", "restoring", "by-hand", "paused"), "I6: lost rows are accepted without --accept"


def assert_way_out(state):
    """I1, two minutes later: the site is up, or the banner names what brings it up, and it does — by itself or by the next words
    of the banner (where it names two, the owner chooses: the second one after the first has not helped). I8 as well."""
    lab, _, _ = play(state, None, two_minutes)
    named, tried = [], []
    for _ in range(8):
        mark = loaded(lab.files["update-switch"] or "null")
        if mark and mark["state"] == "paused":
            assert UNREADABLE in (lab.banner or ""), f"I1: nobody can read the mark, and the banner does not say what to do: {lab.banner}"
            return
        assert not lab.apps[1] or lab.apps[0] == lab.folders["app"], f"I8: code {lab.folders['app']}, but the API runs from {lab.apps[0]}"
        if lab.serves():
            return
        assert lab.banner, "I1: the site is down and the banner is empty"
        named.append(lab.banner)
        ways = [way for way in (f"{BY_HAND} ", RESTORE, ACCEPT, BUTTON) if way in lab.banner]
        way = min(ways, key=tried.count, default=None)
        tried.append(way)
        if way == f"{BY_HAND} ":
            lab = owner_way(lab, lambda now: by_hand(now, 0, "over", (Machine(now).mark() or {})["dump"]))
        elif way == RESTORE:
            lab = owner_way(lab, lambda now: owner(now, "restore", "sure"))
        elif way == ACCEPT:
            lab = owner_way(lab, lambda now: owner(now, "accept"))
        elif way == BUTTON:
            lab = play(lab, lambda now: (commit(now, "good"), setattr(now, "approval", True)), button)[0]
        else:
            raise AssertionError(f"I1: the site is down and the banner names nothing to do: {lab.banner}")
    raise AssertionError("I1: the commands the banner names do not bring the site up: " + " → ".join(named))


def owner_way(lab, event):
    after, _, refused = play(lab, None, event)
    if refused and "docker build" in refused:  # the image of the old version is gone: it says how to make it, then once more
        after, _, refused = play(play(lab, None, build_again)[0], None, event)
    assert not refused, f"I1: the command the banner names is refused: {refused}"
    return after


# ── The walk ─────────────────────────────────────────────────────────────────────────────────────


def named(lab):
    mark = loaded(lab.files["update-switch"] or "{}")
    state = mark.get("state", "clean") + (", answered" if mark.get("state") == "started" and mark.get("answered") else "")
    return state + (" + HOLD" if lab.files["update-hold"] is not None else "")


def every_event(before):
    """All events from one state, each of them whole and cut off at every step → its edges, the states they lead to, counts."""
    edges, reached, runs = Counter(), {}, Counter()
    for name, (prepare, event) in events().items():
        cut, after = 0, before
        try:
            whole, cut_off, _ = play(before, prepare, event, cuts=True)
            for cut, after in enumerate((whole, *cut_off)):
                assert_step(before, after, name, cut)
                after.forget_main()
                key = after.key()
                if key not in reached:
                    assert_way_out(after)
                    reached[key] = (after, name + (f" [cut at {cut} of {len(cut_off)}]" if cut else ""))
                runs["power cut" if cut else "whole"] += 1
                edges[key] += 1
        except (AssertionError, LookupError, TypeError) as error:
            what = name + (f" [cut at {cut}]" if cut else "")
            return f"{error!r}\n  event: {what}\n  banner: {after.banner}\n  files: {after.files}", reached, runs
    return edges, reached, runs


def walk(depth, workers, limit):
    first = Lab()
    states, paths, edges = {first.key(): first}, {first.key(): ()}, {}
    runs, names, level = Counter(), Counter(), [first.key()]
    with multiprocessing.Pool(workers) as pool:
        for distance in range(limit):
            if not level:
                break
            following = []
            for here, (found, reached, done) in zip(level, pool.imap(every_event, [states[key] for key in level], chunksize=8)):
                if isinstance(found, str):
                    sys.exit(f"{found}\n  state: {named(states[here])}\n  sequence before it: {' → '.join(paths[here]) or 'none'}")
                names[named(states[here])] += 1
                edges[here] = found
                runs += done
                for key, (after, what) in reached.items():
                    if key not in states:
                        states[key], paths[key] = after, (*paths[here], what)
                        following.append(key)
            level = following
            print(f"  {distance + 1} events away: {len(states)} states", flush=True)
    # From EVERY state met: the number of sequences of up to `depth` events that the edges above make up.
    ways, total = dict.fromkeys(edges, 1), 0
    for _ in range(depth):
        ways = {here: sum(count * ways.get(key, 0) for key, count in edges[here].items()) for here in edges}
        total += sum(ways.values())
    return states, edges, runs, names, total, max(map(len, paths.values()))


# The graph closes by itself long before 60; a runaway must not go on for ever. ERP_WALK_LIMIT=3 — only what is reached in three events
# from a clean server (seconds, for `check`); the whole of it runs in image.yml, whenever deploy/ changes.
LIMIT = int(os.environ.get("ERP_WALK_LIMIT", "60"))


def same_as_server():
    """The lab answers to the same calls as the real server: a method or a parameter only one of them has is a model that has drifted."""
    for name, real in inspect.getmembers(Server, inspect.isfunction):
        if not name.startswith("_") and name != "load":
            ours = getattr(Lab, name, None)
            assert ours, f"Server.{name} is not in the lab"
            if name not in ("result",):
                assert len(inspect.signature(ours).parameters) == len(inspect.signature(real).parameters), f"Server.{name} takes something else than the lab's"


def main():
    same_as_server()
    depth, began = int(sys.argv[1]) if len(sys.argv) > 1 else 5, time.monotonic()
    states, edges, runs, names, total, longest = walk(depth, min(os.cpu_count() or 2, 12), LIMIT)
    assert len(edges) == len(states) or LIMIT < 60, "the walk was cut off before every state was tried"
    for wanted in ("clean", "clean + HOLD", "started + HOLD", "red + HOLD", "restoring + HOLD", "switching + HOLD", "by-hand + HOLD", "paused + HOLD"):
        assert names[wanted], f"state «{wanted}» was never met"
    if len(edges) < len(states):
        print(f"serverstate_test.py: only the {len(edges)} states nearest to a clean server, {runs['whole'] + runs['power cut']} transitions; "
              f"{time.monotonic() - began:.0f} s; invariants I1–I10 hold there")
        return
    print("states: " + ", ".join(f"{name} {count}" for name, count in sorted(names.items())))
    print(f"serverstate_test.py: {len(states)} states (the farthest is {longest} events away), {len(events())} events; "
          f"{runs['whole']} transitions run whole and {runs['power cut']} with a power cut; "
          f"{total:,} sequences of up to {depth} events from every state; {time.monotonic() - began:.0f} s; invariants I1–I10 hold")


if __name__ == "__main__":
    main()
