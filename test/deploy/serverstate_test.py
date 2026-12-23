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
    I6  rows lost by a migration are never accepted without --accept.
"""

from __future__ import annotations

import copy
import hashlib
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
from serverstate import ACCEPT, BUTTON, KEEP_OLD, LATEST, RESTORE, Machine, Refused  # noqa: E402

FOLDERS = ("app", "app.kept", "app.prev", "app.failed", "app.new")
FILES = ("update-switch", "update-hold", "auto-update.state")
# A commit on main: does it bring a migration, does its API answer, does its data check turn red, is it DESTRUCTIVE.
COMMITS = {
    "good": (False, True, False, False), "good+migration": (True, True, False, False),
    "silent": (False, False, False, False), "silent+migration": (True, False, False, False),
    "red": (True, True, True, False), "red+silent": (True, False, True, False), "destructive": (True, True, False, True),
}


class PowerCut(Exception):
    pass


class Lab:
    """The same methods as serverstate.Server, over plain values."""

    def __init__(self):
        self.versions = {"a000000": (0, True)}  # revision → (the last migration it knows, does it answer)
        self.chain = [(False, False)]  # migrations: (loses rows, destructive)
        self.main = "a000000"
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
        self.cut_at = self.steps = 0
        self.log, self.github, self.stops, self.restore_fails, self.numbers = [], True, False, False, 0
        self.room = None  # how many files can still be written; None — the disk is not full

    # -- the lab itself
    def step(self):
        self.steps += 1
        if self.steps == self.cut_at:
            raise PowerCut

    def clone(self):
        other = copy.copy(self)
        for name in ("versions", "folders", "tags", "files"):
            setattr(other, name, dict(getattr(self, name)))
        other.chain, other.images, other.apps, other.db = list(self.chain), set(self.images), list(self.apps), list(self.db)
        other.dumps = {path: list(dump) for path, dump in self.dumps.items()}
        other.log, other.cut_at, other.steps = [], 0, 0
        other.github, other.stops, other.restore_fails, other.room = True, False, False, None
        return other

    def serves(self):
        image, running = self.apps
        return running and self.versions[image] == (self.db[0], True)

    def key(self):
        """All that the future depends on; versions, migrations and dumps by the order they are met in, not by name. What nothing
        refers to is left out: a folder or an image that neither the mark nor app/ names is the same as none, containers that
        do not run are made anew before they start, the snapshot is read only for a mark «switching», a migration already applied
        is only a number, and the image of what main has is built before it is used. Attempts are counted for the timer, which HOLD stops before it looks at them."""
        names, mark = {}, json.loads(self.files["update-switch"]) if self.files["update-switch"] else {}
        # What the update came from is read only until its data is checked; `head` is only for the result.
        mark = {field: value for field, value in mark.items() if field != "head"
                and (mark["state"] == "switching" or field not in ("from", "from_db", "from_image", "prior"))}
        needed = {self.folders["app"], *(mark.get(field) for field in ("rev", "from", "old"))} - {None}

        def name(revision):
            return None if revision is None else names.setdefault(revision, len(names))

        seen = [name(self.folders["app"]), name(self.tags.get(LATEST)), name(self.apps[0]) if self.apps[1] else None, name(self.main)]
        for field in sorted(mark):
            value = mark[field]
            seen.append((field, name(value) if value in self.versions else "dump" if field == "dump" and value else
                         "m" if field in ("head", "was", "from_db") else value))
        places = tuple(sorted({names[revision] for folder, revision in self.folders.items() if folder != "app" and revision in needed}))
        dump = self.dumps.get(mark.get("dump"))
        levels = {"db": self.db[0], **({"dump": dump[0]} if dump else {})}
        levels |= {field: int(mark[field][1:]) for field in ("head", "was", "from_db") if mark.get(field)}
        levels |= {number: self.versions[revision][0] for revision, number in names.items()}
        order = sorted(set(levels.values()))
        between = tuple((any(lost for lost, _ in self.chain[low + 1:high + 1]), any(destroys for _, destroys in self.chain[low + 1:high + 1]))
                        for low, high in zip(order, order[1:]) if low >= self.db[0])
        attempts = json.loads(self.files["auto-update.state"]) if self.files["auto-update.state"] else {}
        tried = min(attempts.get("attempts", 0), 3) if attempts.get("revision") == self.main else 0
        state = (tuple(seen), places, tuple(sorted((str(field), order.index(level)) for field, level in levels.items())), between,
                tuple(self.versions[revision][1] for revision in names), tuple(revision in self.images for revision in names if revision != self.main or revision in needed),
                self.tags.get(KEEP_OLD) == mark.get("old") if mark else None, self.db[1], tuple(dump[1:]) if dump else None,
                self.snapshot if mark.get("state") == "switching" else None, self.files["update-hold"] is not None, tried if self.files["update-hold"] is None else None,
                getattr(self, "accepted", False))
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
        return self.folders[folder]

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

    def dump_ok(self, path):
        return path in self.dumps

    def age(self, path):
        return "1 ч 0 мин"

    # -- images
    def image_id(self, name):
        image = self.tags.get(name, name)
        return image if image in self.images else None

    def tag(self, image, name):
        self.step()
        if self.image_id(image):
            self.tags[name] = self.image_id(image)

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

    def answers(self, seconds):
        return self.serves()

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

    def restore(self, path):
        assert path in self.dumps, "I3: restored from a dump that is not verified"
        assert "owner" in self.log, "I3: the database is replaced without the owner's command"
        assert not self.dumps[path][2] or "sure" in self.log or "again" in self.log, "I3: work since the dump is lost without a word"
        self.step()
        if self.restore_fails:
            return 1
        self.db = self.dumps[path][:2]
        self.step()
        self.apps[1] = True  # restore.sh starts them itself
        self.step()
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

    def result(self, *_):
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
        return self.main

    def unpack(self, revision):
        assert not self.open or "timer" not in self.log, "I2: the timer installs after a switch that never ended in an answer"
        self.log.append("install")
        self.step()
        self.folders["app.new"] = None
        self.step()
        self.folders["app.new"] = revision

    def update(self, revision, approval):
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
        if self.stops:
            return False, "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (rehearsal): копия"
        if any(destroys for _, destroys in self.chain[self.db[0] + 1:head + 1]) and not approval:
            return False, "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (approval): нужна отмашка"
        try:
            installed, step, text = machine.install(revision, f"m{self.db[0]}", f"m{head}", head > self.db[0])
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


def two_minutes(lab):
    lab.log.append("timer")
    machine = Machine(lab)
    site = machine.recover(look=0)
    if site.text or not site.up:
        machine.banner(site, "", quiet=True)


def owner(lab, command, *words):
    lab.log += ["owner", *words]
    machine = Machine(lab)
    mark = machine.mark()
    if mark and mark["state"] == "restoring":
        lab.log.append("again")
    try:
        site = getattr(machine, command)(*([True] if "sure" in words else []))
    except Refused as refused:
        assert command != "accept" or not mark or mark["state"] != "restoring" or RESTORE in str(refused), "I1: --accept over a half-done --restore does not say to repeat it"
        raise
    if site.text or not site.up:
        machine.banner(site, "")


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
    table[f"{RESTORE}, the dump does not restore"] = (lambda lab: setattr(lab, "restore_fails", True), lambda lab: owner(lab, "restore", "sure"))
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


def play(before, prepare, event, cut_at=0):
    lab = before.clone()
    if prepare:
        prepare(lab)
    lab.cut_at, refused, lab.open = cut_at, None, lab.files["update-hold"] is not None
    try:
        event(lab)
    except Refused as error:
        refused = str(error)
    except PowerCut:
        lab.cut_at = 0  # Docker starts again what was running
    except OSError:  # a full disk: serverstate.py main() says so and ends
        refused = "disk"
    steps, lab.cut_at, lab.steps = lab.steps, 0, 0
    if cut_at:
        lab.approval = False  # an hour later it is worth nothing
    if lab.serves():  # people work
        for dump in lab.dumps.values():
            dump[2] = True
    return lab, steps, refused


# ── Invariants ───────────────────────────────────────────────────────────────────────────────────


def assert_step(before, after, name, cut):
    timer_started = "timer" in after.log
    assert not after.open or after.files["update-hold"] is not None, "I2: no HOLD after a switch that did not end in an answer"
    if timer_started and before.files["update-hold"] is not None:
        assert "install" not in after.log, "I2: the timer installs while HOLD stands"
        known = {before.folders["app"], *(json.loads(before.files["update-switch"] or "{}").get(key) for key in ("rev", "from", "old"))}
        assert after.folders["app"] in known, "I2: the timer has put a version in place that was not"
        assert before.files["update-switch"] or "migrate" not in after.log, "I2: the timer migrates while HOLD stands"
    if name.startswith("button") and not cut:
        assert not after.approval, "I5: the approval outlives the run it was asked for"
    if timer_started and before.main == after.main or timer_started and "approval" not in name:
        lost = [destroys for _, destroys in after.chain[before.db[0] + 1:after.db[0] + 1]]
        assert not any(lost) or before.files["update-switch"], "I5: the timer has run a destructive migration"
    mark = json.loads(after.files["update-switch"] or "null")
    if mark is None:
        code, image = after.folders["app"], after.tags[LATEST]
        assert code == image and after.versions[code][0] == after.db[0], f"I4: no mark, but code {code}, image {image}, database {after.db}"
    if after.db[1] and not before.db[1] or (after.db[1] and not getattr(after, "accepted", False)):
        assert mark and mark["state"] in ("switching", "red", "restoring") or ACCEPT in name or getattr(before, "accepted", False), \
            "I6: lost rows are accepted without --accept"


def assert_way_out(state):
    """I1, two minutes later: the site is up, or the banner names what brings it up, and it does."""
    lab, _, _ = play(state, None, two_minutes)
    if lab.serves():
        return
    assert lab.banner, "I1: the site is down and the banner is empty"
    ways = []
    if RESTORE in lab.banner:
        ways.append(lambda: owner_way(lab, "restore", "sure"))
    if ACCEPT in lab.banner:
        ways.append(lambda: owner_way(lab, "accept"))
    if BUTTON in lab.banner:
        ways.append(lambda: play(lab, lambda now: commit(now, "good"), button)[0])
    assert ways, f"I1: the site is down and the banner names nothing to do: {lab.banner}"
    assert ways[0]().serves(), f"I1: the banner names a command that does not bring the site up: {lab.banner}"


def owner_way(lab, *words):
    after, _, refused = play(lab, None, lambda now: owner(now, *words))
    if refused and "docker build" in refused:  # the image of the old version is gone: it says how to make it, then once more
        after, _, refused = play(play(lab, None, build_again)[0], None, lambda now: owner(now, *words))
    assert not refused, f"I1: the command the banner names is refused: {refused}"
    return after


# ── The walk ─────────────────────────────────────────────────────────────────────────────────────


def named(lab):
    mark = json.loads(lab.files["update-switch"] or "{}")
    state = mark.get("state", "clean") + (", answered" if mark.get("state") == "started" and mark.get("answered") else "")
    return state + (" + HOLD" if lab.files["update-hold"] is not None else "")


def every_event(before):
    """All events from one state, each of them whole and cut off at every step → its edges, the states they lead to, counts."""
    edges, reached, runs = Counter(), {}, Counter()
    for name, (prepare, event) in events().items():
        cut, steps = 0, None
        while steps is None or cut <= steps:
            what = name + (f" [cut at {cut} of {steps}]" if cut else "")
            try:
                after, taken, _ = play(before, prepare, event, cut)
                steps = taken if steps is None else steps
                after.accepted = bool(after.db[1] and (getattr(before, "accepted", False) or ACCEPT in name))
                assert_step(before, after, name, cut)
                key = after.key()
                if key not in reached:
                    assert_way_out(after)
            except AssertionError as error:
                return f"{error}\n  event: {what}\n  banner: {after.banner}\n  files: {after.files}", reached, runs
            runs["power cut" if cut else "whole"] += 1
            edges[key] += 1
            reached.setdefault(key, (after, what))
            cut += 1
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


def main():
    depth, began = int(sys.argv[1]) if len(sys.argv) > 1 else 5, time.monotonic()
    states, edges, runs, names, total, longest = walk(depth, min(os.cpu_count() or 2, 12), LIMIT)
    assert len(edges) == len(states) or LIMIT < 60, "the walk was cut off before every state was tried"
    for wanted in ("clean", "clean + HOLD", "started + HOLD", "red + HOLD", "restoring + HOLD", "switching + HOLD"):
        assert names[wanted], f"state «{wanted}» was never met"
    if len(edges) < len(states):
        print(f"serverstate_test.py: only the {len(edges)} states nearest to a clean server, {runs['whole'] + runs['power cut']} transitions; "
              f"{time.monotonic() - began:.0f} s; invariants I1–I6 hold there")
        return
    print("states: " + ", ".join(f"{name} {count}" for name, count in sorted(names.items())))
    print(f"serverstate_test.py: {len(states)} states (the farthest is {longest} events away), {len(events())} events; "
          f"{runs['whole']} transitions run whole and {runs['power cut']} with a power cut; "
          f"{total:,} sequences of up to {depth} events from every state; {time.monotonic() - began:.0f} s; invariants I1–I6 hold")


if __name__ == "__main__":
    main()
