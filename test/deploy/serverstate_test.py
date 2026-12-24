"""deploy/serverstate.py and the scripts around it (update.sh, auto-update.sh, restore.sh — modelled here step by step) against a
server kept in memory: from every state every event, whole, with a power cut at every step, with every single operation failing
once and with every kind of operation failing throughout.

    python3 test/deploy/serverstate_test.py [events in a row, 5]

    K1  while HOLD is red or unreadable nothing installs or migrates; once the owner has decided, only the button does;
    K2  «restored» is recorded only when the database IS the dump that was named, with the version and the image before the migration;
    K3  the dump HOLD names is there, whatever is rotated away;
    K4  rows a migration has lost are in use without HOLD only by the owner's decision;
    K5  from every red state a named command or the documented manual way leads to a working site;
    K6  work done since the dump is given up only when the owner has said so.
"""

from __future__ import annotations

import copy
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
from serverstate import KEPT, LATEST, PLACES, Machine, NotDone, Refused, Server  # noqa: E402

# A commit on main: does it migrate, does its API answer, does it lose rows, does its migration fail before it changes anything.
KINDS = {"no migration": (0, 1, 0, 0), "migration": (1, 1, 0, 0), "red": (1, 1, 1, 0), "red, silent": (1, 0, 1, 0), "silent": (0, 0, 0, 0),
         "silent, migration": (1, 0, 0, 0), "migration fails": (1, 1, 0, 1)}


class Lab:
    command, hold_path = "recover.sh", "/opt/erp/status/update-hold"

    def __init__(self, knows):
        self.versions = {"v0": {"level": 0, "answers": 1, "red": 0, "fails": 0, "knows": knows}}
        self.main, self.folders = "v0", dict.fromkeys(PLACES) | {"app": "v0"}
        self.tags, self.images, self.gone = {LATEST: "v0"}, {"v0"}, set()
        self.container, self.runs, self.started = "v0", True, 0
        self.db = {"level": 0, "rows": 0, "lost": False, "oid": 1}
        self.dumps = {}  # path → the database as it was, damaged, has the site worked since
        self.held = self.words = self.listed = None
        self.numbers = 1
        self.paper = {}  # recover/way-back.txt; the migration whose update.sh was killed, still at work beside everybody
        self.migrating = self.left_behind = None
        self.fresh()

    def fresh(self):
        self.log, self.cuts, self.calls, self.fail_at, self.broken, self.restore_ends, self.commits_at = [], None, [], None, None, "well", None
        return self

    # the lab itself
    def copy(self):
        other = copy.copy(self)
        for name in ("folders", "tags", "db", "versions"):
            setattr(other, name, dict(getattr(self, name)))
        other.dumps = {path: dict(dump) for path, dump in self.dumps.items()}
        other.images, other.gone, other.log, other.calls, other.cuts = set(self.images), set(self.gone), list(self.log), [], None
        return other

    def step(self):
        if self.cuts is not None:
            self.cuts.append(self.copy())

    def works(self, operation):
        """Does this call go through? A step as well: the power may go before it."""
        self.step()
        self.calls.append(operation)
        if len(self.calls) == self.commits_at:
            self.commit_behind()
        return operation != self.broken and len(self.calls) != self.fail_at

    def commit_behind(self):
        """Nobody has been waiting for it any more, and it goes through now."""
        if self.left_behind:
            version, self.left_behind = self.versions[self.left_behind], None
            self.migrate(version)

    def migrate(self, version):
        self.db = {"level": version["level"], "rows": self.number(), "lost": self.db["lost"] or bool(version["red"]), "oid": self.db["oid"]}

    def number(self):
        self.numbers += 1
        return self.numbers

    def serves(self):
        version = self.versions[self.container]
        return bool(self.runs and version["answers"] and version["level"] == self.db["level"])

    # Server: files
    def read_hold(self):
        return self.held

    def save_hold(self, text):
        if not self.works("disk"):
            raise OSError("disk")
        self.held = text
        self.step()

    def remove_hold(self):
        if not self.works("disk"):
            raise OSError("disk")
        self.held = None

    def write_way_back(self, revision, dump):
        if not self.works("disk"):
            raise OSError("disk")
        self.paper = {"old": revision, "dump": dump}

    def save_protected(self, dumps):
        if not self.works("disk"):
            raise OSError("disk")
        self.listed = tuple(dumps)

    def revision(self, folder):
        return self.folders[folder]

    def knows_hold(self, folder):
        return self.versions[self.folders[folder]]["knows"]

    def exchange(self, one, two):
        if not self.works("rename"):
            raise OSError("rename")
        self.folders[one], self.folders[two] = self.folders[two], self.folders[one]

    def move(self, folder, to):
        if not self.works("rename"):
            raise OSError("rename")
        self.folders[to] = None
        self.step()
        self.folders |= {to: self.folders[folder], folder: None}

    def forget_code(self):
        self.step()
        self.folders |= dict.fromkeys(KEPT)

    def dump_to_disk(self, dump):
        if not self.works("disk"):
            raise OSError("disk")

    def dump_ok(self, dump):
        return dump in self.dumps and not self.dumps[dump]["damaged"]

    def age(self, dump):
        return "1 ч"

    # Server: docker
    def stop_migration(self):
        if self.works("docker rm"):
            self.left_behind = None

    def one_off_commands(self):
        return ("erp-migrate" if self.left_behind else "") if self.works("docker ps") else None

    def db_revision(self):
        return f"m{self.db['level']}" if self.works("database") else None

    def db_oid(self):
        return str(self.db["oid"]) if self.works("database") else None

    def image_id(self, name):
        image = self.tags.get(name, name)
        return image if image in self.images and self.works("docker image") else None

    def build_command(self, tag, folder, revision):
        return "docker build"

    def tag(self, image, name):
        if not self.works("docker tag"):
            return False
        self.tags[name] = self.tags.get(image, image)
        return True

    def stop_apps(self):
        if not self.works("stop"):
            return False
        self.runs = False
        return True

    def recreate_apps(self):
        if not self.works("recreate"):
            return False
        self.container, self.runs, self.started = self.tags[LATEST], False, 0
        return True

    def up(self):
        if not self.works("up"):
            return False
        if not self.runs or self.container != self.tags[LATEST]:
            self.container, self.runs, self.started = self.tags[LATEST], True, self.number()
        return True

    def started_since(self, dump):
        return self.started > self.dumps[dump]["number"] if self.works("docker ps") else None

    def answers(self, head):
        return self.serves() and self.works("health")

    def start(self):  # `erp.sh start`: the containers that are there
        if self.works("up") and not self.runs:
            self.runs, self.started = True, self.number()

    def restore(self, dump):
        """restore.sh, as it is on main."""
        assert self.dump_ok(dump), "K2: restored from a dump that is damaged"
        if self.restore_ends == "refused" or not self.works("restore"):  # no room, the lock is taken, the dump does not go in
            return 1
        if self.restore_ends == "says it is done":  # and has not exchanged the databases
            return 0
        self.step()
        self.runs = False
        self.step()
        if self.restore_ends == "late":
            self.start()
            return 1
        before = self.db
        self.db = {**self.dumps[dump]["db"], "oid": self.number()}
        self.step()
        if self.versions[self.tags[LATEST]]["level"] != self.db["level"]:
            return 3
        self.start()
        if not self.serves():
            self.db = before
            self.start()
            return 1
        self.step()
        return 0

    def after_update(self):
        self.step()
        return ""

    # Server: words
    def now(self):
        return "now"

    def banner(self, text):
        if not self.works("disk"):
            raise OSError("disk")
        self.words = text

    def result(self, text, revision, head):
        self.step()


# ── The scripts ──────────────────────────────────────────────────────────────────────────────────


def dump(lab, name):
    """backup-loop.sh --pre-update: the new dump, then the rotation (here: all the others go)."""
    if not lab.works("backup"):
        return None
    path = f"{name}{lab.number()}"
    lab.dumps[path] = {"db": dict(lab.db), "damaged": False, "worked": False, "number": lab.numbers}
    rotate(lab, path)
    return path


def rotate(lab, newest=None):
    if lab.listed is not None and "*" not in lab.listed:
        for path in [one for one in lab.dumps if one.startswith("pre") and one != newest and one not in lab.listed]:
            del lab.dumps[path]


def update_sh(lab, revision):
    machine, version = Machine(lab), lab.versions[revision]
    if lab.held is not None and machine.update_refusal():
        return False
    lab.images.add(revision)
    lab.tags["candidate"] = revision
    try:
        machine.protect()
    except OSError:
        pass
    if not dump(lab, "pre"):
        return False
    lab.log.append("install")
    old, old_image, level = lab.folders["app"], lab.tags[LATEST], lab.db["level"]
    if lab.held is not None:
        try:
            machine.keep_code()
        except OSError:
            return False
    lab.step()
    lab.folders |= {"app.prev": old, "app": revision, "app.new": None}
    lab.step()
    if version["level"] > level:
        if not lab.stop_apps():
            lab.start()
            return False
        final = dump(lab, "pre-final")
        if not final:
            lab.start()
            return False
        try:
            if version["level"] > level:
                machine.red(rev=revision, head=f"m{version['level']}", image=revision, old=old, was=f"m{level}", old_image=old_image, dump=final)
        except OSError:
            lab.start()
            attempt(lambda: machine.not_changed(final))
            return False
        if not lab.tag(old_image, "previous") or not lab.tag(revision, LATEST):
            return False  # set -e
        lab.log.append("migrate")
        lab.left_behind, lab.migrating = None, not version["fails"] and revision
        code = 22 if version["fails"] or not lab.works("migration") else 0
        lab.migrating = None
        if not code:
            lab.migrate(version)
            lab.step()
            code = 24 if version["red"] else 0 if lab.works("check") else 23
        if code:
            if lab.db["level"] == level:
                lab.tag(old_image, LATEST)
                lab.start()
                attempt(lambda: machine.not_changed(final))
            return False
        try:
            machine.checked()
        except OSError:
            return False
    elif not lab.tag(old_image, "previous") or not lab.tag(revision, LATEST):
        return False
    if not lab.up() or not lab.answers(None):
        if version["level"] == level:
            lab.tag(old_image, LATEST)
            lab.up()
        return False
    lab.after_update()
    if lab.held is not None:
        attempt(machine.clear)
    return True


def attempt(call):
    try:
        call()
    except OSError:
        pass


def run(lab, asked):
    """auto-update.sh of the version in app/: one that does not know HOLD does as main's does now."""
    knows, machine = lab.knows_hold("app"), Machine(lab)
    if knows and lab.held is not None:
        words = machine.refusal(asked)
        if words:
            lab.words = words
            return
    if lab.main == lab.folders["app"]:
        if knows and state_of(lab) == "restored":
            attempt(machine.clear)
        elif knows and lab.held is not None:
            lab.words = machine.refusal(False)
        return
    lab.folders["app.new"] = lab.main
    if update_sh(lab, lab.main):
        return
    hold = machine.hold() or {}
    if knows and (hold.get("state") == "unreadable" or hold.get("state") == "red" and hold["rev"] == lab.main):
        lab.words = machine.refusal(False)
        return
    if knows and lab.held is not None:
        lab.words = machine.refusal(False)
    if lab.folders["app"] == lab.main and lab.folders["app.prev"]:
        lab.step()
        lab.folders |= {"app.failed": lab.folders["app"], "app": lab.folders["app.prev"], "app.prev": None}
        lab.step()
        lab.images.add(lab.folders["app"])
        lab.tags[LATEST] = lab.folders["app"]
        lab.up()


def commit(lab, kind):
    migrates, answers, red, fails = KINDS[kind]
    lab.main = f"v{lab.number()}"
    level = max(lab.db["level"], lab.versions[lab.folders["app"]]["level"], *(lab.versions[one]["level"] for one in lab.folders.values() if one))
    lab.versions[lab.main] = {"level": level + migrates, "answers": answers, "red": red, "fails": fails, "knows": True}


def owner(lab, command, *sure):
    lab.log.append(command)
    machine = Machine(lab)
    try:
        getattr(machine, command)(*sure)
        lab.log.append("done")
    except Refused as refused:
        lab.log.append(f"refused: {refused}")
    except (NotDone, OSError):
        attempt(lambda: lab.banner(machine.refusal(False)))


def by_hand(lab, *_):
    """restore.sh of the nightly dump: the same revision as before the migration, other rows."""
    lab.log.append("hand")
    hold = json.loads(lab.held) if Machine(lab).hold() and Machine(lab).hold()["state"] == "red" else None
    level = int(hold["was"][1:]) if hold else lab.db["level"]
    path = f"nightly{lab.number()}"
    lab.dumps[path] = {"db": {"level": level, "rows": lab.number(), "lost": False}, "damaged": False, "worked": False, "number": lab.numbers}
    lab.restore(path)


def events():
    table = {}
    for name, asked in (("timer", False), ("button", True)):
        table[name] = (None, lambda lab, asked=asked: run(lab, asked))
        for kind in KINDS:
            table[f"{name}: {kind}"] = (lambda lab, kind=kind: commit(lab, kind), lambda lab, asked=asked: run(lab, asked))
    table["--accept"] = (None, lambda lab: owner(lab, "accept"))
    for ends in ("well", "refused", "late", "says it is done"):
        table[f"--restore ({ends})"] = (lambda lab, ends=ends: setattr(lab, "restore_ends", ends), lambda lab: owner(lab, "restore"))
        table[f"--restore --lose-data ({ends})"] = (lambda lab, ends=ends: setattr(lab, "restore_ends", ends), lambda lab: owner(lab, "restore", True))
        table[f"restore.sh by hand ({ends})"] = (lambda lab, ends=ends: setattr(lab, "restore_ends", ends), by_hand)
    table["the migration left behind goes through"] = (None, Lab.commit_behind)
    table["erp.sh up by hand"] = (None, lambda lab: lab.log.append("hand") or lab.up())
    table["dumps are rotated"] = (None, rotate)
    table["the list of dumps is gone, dumps are rotated"] = (lambda lab: setattr(lab, "listed", None), rotate)
    table["the dump is damaged"] = (None, lambda lab: [one.update(damaged=True) for one in lab.dumps.values()])
    table["images are cleaned up"] = (None, lambda lab: lab.images.intersection_update({*lab.tags.values(), lab.container}))
    table["the mark is damaged"] = (None, lambda lab: setattr(lab, "held", '{"state": "re' if lab.held else lab.held))
    table["the mark is from a newer version"] = (None, lambda lab: setattr(lab, "held", '{"state": "paused"}' if lab.held else lab.held))
    return table


# ── Invariants ───────────────────────────────────────────────────────────────────────────────────


def state_of(lab):
    return (Machine(lab).hold() or {"state": "clean"})["state"]


def loaded(lab):
    return json.loads(lab.held)


def assert_after(before, after, name):
    was, now, hold = state_of(before), state_of(after), Machine(after).hold() or {}
    installed = {"install", "migrate"} & set(after.log)
    decided = was == "restored" or was == "red" and json.loads(before.held).get("accepted")
    assert not (installed and was in ("red", "unreadable") and not decided), "K1: something was installed while HOLD stood"
    assert not (installed and decided and name.startswith("timer")), "K1: the timer has installed after the owner's decision"
    if was != "clean" and now == "clean" and installed:
        assert after.serves(), "K1: HOLD is off, and the version put in does not answer"
    if now == "restored" and was != "restored" and "restore" in after.log:
        red = json.loads(before.held)
        assert after.db["rows"] == after.dumps[red["dump"]]["db"]["rows"], "K2: «restored», but the database is another one"
        assert after.folders["app"] == red["old"] and after.tags[LATEST] == red["old_image"], "K2: «restored» with another version"
    assert "dump" not in hold or hold["dump"] in after.dumps, "K3: the dump HOLD names is gone"
    assert not after.db["lost"] or now in ("red", "unreadable"), "K4: lost rows are in use, and nobody has decided"
    if name == "--restore (well)" and "done" in after.log:
        assert not before.dumps[json.loads(before.held)["dump"]]["worked"], "K6: work since the dump is lost without a word"


def by_the_book(lab):
    """README.md «Отметка не читается», the data is not right: the dump by hand, the mark off, push.ps1 -Ref the version before."""
    paper, lab = lab.paper, lab.copy().fresh()
    if lab.dump_ok(paper["dump"]):
        lab.restore(paper["dump"])
    else:
        by_hand(lab)
    lab.held = None
    update_sh(lab.fresh(), paper["old"])
    if not lab.serves():  # that one does not work either: the button, when main has a fix
        commit(lab.fresh(), "migration")
        run(lab, True)
    return lab


def next_steps(lab):
    """What the banner and the README tell the owner to do in this state → (the words, the server afterwards)."""
    state, hold = state_of(lab), Machine(lab).hold() or {}
    if state == "unreadable":
        right = lab.copy().fresh()  # the data is right: the mark off, up -d
        right.held = None
        right.up()
        if right.serves():
            yield "the mark off", right
        yield "README.md", by_the_book(lab)
    if state == "red":
        for command in (("restore", True),) if hold.get("accepted") else (("restore", True), ("accept",)):  # as the banner has it
            one = lab.copy().fresh()
            owner(one, *command)
            for _ in range(3):
                if "docker build" in one.log[-1]:  # it says how; the same command again
                    one.images.add(one.log[-1].split("образа версии ")[1].split()[0])
                    owner(one.fresh(), *command)
                elif "README.md" in one.log[-1]:  # «Ручное восстановление»: another dump, then --accept
                    by_hand(one.fresh())
                    command = "accept",
                    owner(one.fresh(), *command)
            assert "refused" not in one.log[-1], f"K5: --{command[0]} is named, and refuses: {one.log}"
            yield f"--{command[0]}", one
    if state == "restored" or hold.get("accepted"):
        for kind in KINDS:
            one = lab.copy().fresh()
            if not one.knows_hold("app"):  # the auto-update of that version cannot tell the button from the timer
                assert "sudo rm" in Machine(one).update_refusal(), "K5: an old auto-update.sh, and no word how to let it go on"
                one.held = None
            commit(one, kind)
            run(one, True)
            yield f"the button: {kind}", one


STEPS = {}  # key → (the words, the key of what they lead to, does the site work then)


def steps_from(lab):
    """→ the key of this state; it and everything the named commands lead to, however many in a row, are in STEPS."""
    first, level = key(lab), [lab]
    while level:
        following = []
        for here in level:
            if key(here) in STEPS:
                continue
            STEPS[key(here)] = steps = []
            for words, one in next_steps(here):
                assert one.serves() or state_of(one) != "clean" or not one.knows_hold("app"), f"K5: {words}: the site is down, and nothing is named any more: {one.log}"
                steps.append((words, key(one), one.serves()))
                if not one.serves() and state_of(one) != "clean":
                    following.append(one)
        level = following
    return first


def assert_way_out(lab):
    """K5: everything works again, and the owner does what he is told — whichever of the things he is told, one after another."""
    if state_of(lab) == "clean":
        return
    first, leads = steps_from(lab), set()
    while True:
        more = {here for here, steps in STEPS.items() if here not in leads and any(works or there in leads for _, there, works in steps)}
        if not more:
            break
        leads |= more
    for words, there, works in [("here", first, False), *STEPS[first]]:
        # Without HOLD and down: only under an auto-update.sh of main as it is now (asserted above), and that is as before.
        assert works or there in leads or there[0] is None, f"K5: {words}: nothing that is named from there on leads to a working site: {STEPS.get(there)}"


# ── The walk ─────────────────────────────────────────────────────────────────────────────────────


def play(before, prepare, event, fail_at=None, broken=None, commits_at=None):
    lab = before.copy().fresh()
    if prepare:
        prepare(lab)
    lab.cuts, lab.fail_at, lab.broken, lab.commits_at = [], fail_at, broken, commits_at
    event(lab)
    cuts, lab.cuts = lab.cuts, None
    for one in [one for one in cuts if one.migrating]:  # not the power: only update.sh was killed, its container goes on
        alive = one.copy()
        alive.left_behind = one.migrating
        cuts.append(alive)
    for one in cuts:
        one.migrating = None
    for one in (lab, *cuts):
        if "accept" in one.log and (state_of(one) != "red" or loaded(one).get("accepted")):
            one.db["lost"] = False  # he has looked: not «lost» from here on
        if one is not lab and one.runs:  # docker starts again what was running
            one.started = one.number()
        if one.serves():
            for path in one.dumps.values():
                path["worked"] = True
    return lab, cuts


def key(lab):
    """What the future depends on: versions, dumps and levels by the part they play, not by name."""
    hold, version = Machine(lab).hold() or {}, lab.versions
    if hold.get("state") == "unreadable":  # nothing but a person moves it on
        paper = lab.dumps.get(lab.paper.get("dump"))
        return ("unreadable", lab.serves(), lab.db["lost"], lab.paper.get("old") in lab.folders.values(), bool(lab.left_behind),
                version[lab.folders["app"]]["level"] == lab.db["level"], version[lab.folders["app"]]["answers"], paper and paper["damaged"])
    app, rev, old, latest = lab.folders["app"], hold.get("rev"), hold.get("old"), lab.tags[LATEST]
    roles = [app, rev, old]

    def fits(name):
        ahead = version[name]["level"] - lab.db["level"]
        return (ahead > 0) - (ahead < 0), version[name]["answers"]

    def which(name):  # the same as one of the three, or what it is like
        return roles.index(name) if name in roles else fits(name)

    earlier = hold.get("earlier") or {}
    before = bool(earlier) and (earlier["state"], earlier.get("accepted"), fits(earlier["rev"]), earlier["rev"] in lab.folders.values(), earlier.get("image") in lab.images)
    named = lab.dumps.get(hold.get("dump"))
    ran = named and lab.started > named["number"]
    return (hold.get("state"), before, bool(lab.left_behind), hold.get("worked"), hold.get("accepted"), tuple(name and fits(name) for name in roles), which(latest),
            (lab.runs, which(lab.container)), roles.index(lab.main) if lab.main in roles else 0, tuple(name and version[name]["knows"] for name in (app, old)),
            tuple(name and name in lab.folders.values() for name in (rev, old)), tuple(name and hold.get(name) in lab.images for name in ("image", "old_image")),
            lab.main == rev != app and bool(version[rev]["red"]), lab.db["lost"],
            named and (named["db"]["level"] == lab.db["level"], named["db"]["rows"] == lab.db["rows"], named["damaged"], ran, named["worked"] and not ran),
            lab.listed is None, bool(hold) and hold.get("dump") in (lab.listed or ()))


def settle(lab):
    """What nothing depends on: without HOLD the other folders and the dumps; a commit on main that is not the version in question —
    every «timer: …» and «button: …» puts there whatever may be there."""
    hold = Machine(lab).hold() or {}
    if not hold:
        lab.dumps = {}
        lab.folders |= dict.fromkeys(PLACES[1:])
    if lab.main != hold.get("rev"):
        lab.main = lab.folders["app"]
    if not hold:
        lab.paper = {}


def worth(before, name):
    """A run that HOLD stops at once does so whatever is on main; without HOLD nobody asks whether a person has pressed."""
    who, _, kind = name.partition(": ")
    if who not in ("timer", "button") or not kind:
        return True
    state = state_of(before)
    decided = state == "restored" or state == "red" and loaded(before).get("accepted")
    return who == "timer" if state == "clean" else who == "button" and decided


def whole_version(lab):
    """Where the scripts of main are cut off in the middle of an update (nobody's decision is open), what they leave is as before: it is
    checked, but not walked on from — that is the next pull request."""
    one = lab.folders["app"] == lab.tags[LATEST]
    if state_of(lab) == "clean":
        return one and lab.container == lab.folders["app"] and lab.serves()
    return one or state_of(lab) == "red" and not loaded(lab).get("accepted") or state_of(lab) == "unreadable"


def every_event(before):
    """→ what one state leads to: key → (server, words), how many transitions of each kind, or the words of a failure."""
    reached, runs = {}, Counter()
    for name, (prepare, event) in events().items():
        if not worth(before, name):
            continue
        whole, _ = play(before, prepare, event)
        often = sorted(one for one, times in Counter(whole.calls).items() if times > 1)  # the others are «call N fails»
        failures = [(None, None, None), *((number + 1, None, None) for number in range(len(whole.calls))), *((None, one, None) for one in often)]
        if before.left_behind:  # it may go through at any moment
            failures += [(None, None, number + 1) for number in range(len(whole.calls))]
        for fail_at, broken, commits_at in failures:
            lab, cuts = play(before, prepare, event, fail_at, broken, commits_at)
            for cut, after in enumerate((lab, *cuts)):
                what = name + (f" [call {fail_at} fails]" if fail_at else f" [{broken} fails]" if broken else f" [the migration goes through at call {commits_at}]" if commits_at else "") + (f" [cut {cut}]" if cut else "")
                try:
                    assert_after(before, after, name)
                    settle(after)
                    found = key(after)
                    if found not in reached:
                        assert_way_out(after)
                        reached[found] = after.copy().fresh(), what, whole_version(after)
                except (AssertionError, LookupError, TypeError) as error:
                    return f"{error!r}\n  HOLD: {after.held}\n  log: {after.log}\n  {after.folders} {after.db} {after.dumps}\n  {what}", runs
                runs["cut" if cut else "failure" if fail_at or broken else "whole"] += 1
    return reached, runs


def main():
    for name, real in inspect.getmembers(Server, inspect.isfunction):  # a call only one of the two has is a model that has drifted
        if not name.startswith("_"):
            assert len(inspect.signature(real).parameters) == len(inspect.signature(getattr(Lab, name)).parameters), f"Server.{name} is not the lab's"
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    began, runs, names = time.monotonic(), Counter(), Counter()
    older = Lab(knows=True)  # what main's scripts leave after a version that has migrated and does not start: old code, newer database
    older.db["level"] = 1
    states = {key(lab): (lab, ()) for lab in (Lab(knows=True), Lab(knows=False), older)}  # the second: the auto-update.sh of main as it is now
    level, depth = list(states), 0
    with multiprocessing.Pool(min(os.cpu_count() or 2, 12)) as pool:
        while level and depth < limit:
            following = []
            for here, (reached, done) in zip(level, pool.imap(every_event, [states[one][0] for one in level], chunksize=4)):
                path = states[here][1]
                if isinstance(reached, str):
                    sys.exit(f"{reached}\n  after: {' → '.join(path)}")
                names[state_of(states[here][0])] += 1
                runs += done
                for found, (after, what, further) in reached.items():
                    if found not in states:
                        states[found] = after, (*path, what)
                        if further:  # what main's scripts leave half done without HOLD is as before: checked, not walked on
                            following.append(found)
            level, depth = following, depth + 1
            print(f"  {depth} events away: {len(states)} states", flush=True)
    for wanted in ("clean", "red", "restored", "unreadable"):
        assert names[wanted], f"state «{wanted}» was never met"
    print("states: " + ", ".join(f"{name} {count}" for name, count in sorted(names.items())))
    print(f"serverstate_test.py: every sequence of up to {depth} events from each of 3 servers{"" if level else " (and any longer one)"}: {len(states)} states, {len(events())} events; {runs['whole']} transitions whole, "
          f"{runs['failure']} with a failing operation, {runs['cut']} with a power cut; {time.monotonic() - began:.0f} s; K1–K6 hold")


if __name__ == "__main__":
    main()
