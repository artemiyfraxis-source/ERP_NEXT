"""auto-update.sh answers an explicit update request even when main is already installed (20.11.2026: runs
44665483896 and 44723206031 waited 45 minutes for an update-result.json nobody wrote)."""
from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "auto-update.sh"


def _bash() -> str | None:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="нужны bash и git")


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


def _server(tmp_path: Path, home: Path, revision: str) -> dict[str, str]:
    """An installed version that answers (docker is test/deploy/stubs/docker) → the environment of the script."""
    shutil.copytree(SCRIPT.parent, home / "app" / "deploy", ignore=shutil.ignore_patterns("__pycache__"))
    (home / "app" / "REVISION").write_text(revision + "\n", encoding="utf-8")
    (home / "config" / ".env").write_text("", encoding="utf-8")
    state = tmp_path / "docker"
    state.mkdir()
    for name, text in (("db_rev", "0208_x"), ("site", "up"), ("image_latest", "old"), ("image_of_api", "old")):
        (state / name).write_text(text + "\n", encoding="utf-8", newline="\n")
    shims = tmp_path / "shims"  # flock (absent on Windows) and python3 (a Store stub on Windows)
    shims.mkdir()
    (shims / "flock").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
    (shims / "python3").write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8",
                                   newline="\n")
    shutil.copy(SCRIPT.parents[1] / "test" / "deploy" / "stubs" / "docker", shims / "docker")
    for shim in shims.iterdir():
        shim.chmod(0o755)
    no_pauses = tmp_path / "bash_env"  # the pauses between fetch attempts
    no_pauses.write_text("sleep() { :; }\n", encoding="utf-8", newline="\n")
    return {**os.environ, "BASH_ENV": no_pauses.as_posix(), "ERP_HOME": home.as_posix(), "ERP_BASH": str(BASH), "PYTHONUTF8": "1", "ERP_HEALTH_TRIES": "1",
            "STUB_STATE": state.as_posix(), "STUB_LOG": (tmp_path / "docker.log").as_posix(),
            "PATH": shims.as_posix() + os.pathsep + os.environ["PATH"]}


def _setup(tmp_path: Path, *, request: bool, last_result: dict | None = None) -> tuple[Path, subprocess.CompletedProcess]:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "f.txt").write_text("x", encoding="utf-8")
    _git(origin, "add", "f.txt")
    _git(origin, "commit", "-q", "-m", "c1")
    short = _git(origin, "rev-parse", "--short=7", "HEAD")

    home = tmp_path / "erp"
    (home / "config").mkdir(parents=True)
    (home / "config" / "github-deploy-key").write_text("k", encoding="utf-8")
    (home / "status").mkdir()
    if last_result is not None:
        (home / "status" / "update-result.json").write_text(json.dumps(last_result), encoding="utf-8")
    if request:
        (home / "update-now").write_text("", encoding="utf-8")

    env = {**_server(tmp_path, home, short), "ERP_GIT_REPO": origin.as_posix()}
    proc = subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    return home, proc


def test_request_with_current_version_writes_fresh_ok_result(tmp_path: Path) -> None:
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    home, proc = _setup(tmp_path, request=True, last_result={"migration": "0208", "db_revision": "0208_x", "ok": False})
    assert proc.returncode == 0, proc.stderr
    short = (home / "app" / "REVISION").read_text(encoding="utf-8").strip()
    result = json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))
    assert result["ok"] is True
    assert result["step"] == "finished"
    assert result["revision"] == short
    assert result["message"] == f"уже установлена {short}; новых миграций нет"
    assert result["db_revision"] == "0208_x" and result["migration"] == "0208_x"  # what the database is at now
    finished = datetime.datetime.strptime(result["finished_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)
    assert finished >= before  # the workflow requires finished_at later than its dispatch time
    assert not (home / "update-now").exists()


def test_request_without_previous_result_still_answers(tmp_path: Path) -> None:
    home, proc = _setup(tmp_path, request=True)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))["ok"] is True


def test_scheduled_run_with_current_version_stays_silent(tmp_path: Path) -> None:
    home, proc = _setup(tmp_path, request=False)
    assert proc.returncode == 0, proc.stderr
    assert not (home / "status" / "update-result.json").exists()


def test_failed_fetch_status_carries_fresh_finished_at(tmp_path: Path) -> None:
    """The workflow's wait step fails fast on update-status.json ok=false with finished_at after its request."""
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    home = tmp_path / "erp"
    (home / "config").mkdir(parents=True)
    (home / "config" / "github-deploy-key").write_text("k", encoding="utf-8")
    (home / "update-now").write_text("", encoding="utf-8")
    env = {**_server(tmp_path, home, "0000000"), "ERP_GIT_REPO": (tmp_path / "missing").as_posix()}
    proc = subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 1
    status = json.loads((home / "status" / "update-status.json").read_text(encoding="utf-8"))
    assert status["ok"] is False and status["kind"] == "fetch" and status["reason"]
    finished = datetime.datetime.strptime(status["finished_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)
    assert finished >= before


def _pressed_meanwhile(tmp_path: Path, *, hook: str) -> tuple[Path, Path, dict[str, str]]:
    """A server with the installed version in main and the clone made; `hook` runs while the script is at work."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "f.txt").write_text("x", encoding="utf-8")
    _git(origin, "add", "f.txt")
    _git(origin, "commit", "-q", "-m", "c1")
    home = tmp_path / "erp"
    (home / "config").mkdir(parents=True)
    (home / "config" / "github-deploy-key").write_text("k", encoding="utf-8")
    env = {**_server(tmp_path, home, _git(origin, "rev-parse", "--short=7", "HEAD")), "ERP_GIT_REPO": origin.as_posix(),
           "ORIGIN": origin.as_posix()}
    _git(tmp_path, "clone", "-q", origin.as_posix(), (home / "src").as_posix())
    Path(env["BASH_ENV"]).write_text(hook, encoding="utf-8", newline="\n")
    return home, origin, env


def _run(env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)


# The first fetch finds no repository; during the pause the button is pressed and GitHub is back.
PRESS_IN_THE_PAUSE = 'sleep() { mv "$ORIGIN.off" "$ORIGIN"; touch "$ERP_HOME/update-now"; }\n'


def test_press_between_fetch_attempts_is_answered_by_the_same_run(tmp_path: Path) -> None:
    home, origin, env = _pressed_meanwhile(tmp_path, hook=PRESS_IN_THE_PAUSE)
    origin.rename(f"{origin}.off")
    proc = _run(env)
    assert proc.returncode == 0, proc.stderr
    assert "попытка 1 из 4 не удалась" in proc.stdout
    assert json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))["ok"] is True
    assert not (home / "update-now").exists()


def test_press_during_a_fetch_that_fails_is_answered_by_the_status(tmp_path: Path) -> None:
    home, origin, env = _pressed_meanwhile(tmp_path, hook='sleep() { touch "$ERP_HOME/update-now"; }\n')
    origin.rename(f"{origin}.off")
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    proc = _run(env)
    assert proc.returncode == 1
    status = json.loads((home / "status" / "update-status.json").read_text(encoding="utf-8"))
    assert status["kind"] == "fetch"
    assert status["finished_at"] >= before.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert not (home / "update-now").exists()  # answered: not left for a later run


def _press_during_health_check(tmp_path: Path, then: str = "") -> None:
    """The python3 shim runs serverstate.py; on `healthy` the button is pressed first."""
    shim = tmp_path / "shims" / "python3"
    line = 'case "$*" in *"serverstate.py healthy") touch "$ERP_HOME/update-now"; ' + then + ' :;; esac\n'
    shim.write_text(shim.read_text(encoding="utf-8").replace("#!/bin/sh\n", "#!/bin/sh\n" + line), encoding="utf-8",
                    newline="\n")


def test_press_during_the_health_check_gets_an_answer(tmp_path: Path) -> None:
    home, _, env = _pressed_meanwhile(tmp_path, hook="")
    _press_during_health_check(tmp_path)
    proc = _run(env)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))["ok"] is True
    assert not (home / "update-now").exists()


def test_press_for_a_version_merged_meanwhile_installs_it(tmp_path: Path) -> None:
    home, origin, env = _pressed_meanwhile(tmp_path, hook="")
    (origin / "deploy").mkdir()
    (origin / "deploy" / "update.sh").write_text('touch "$ERP_HOME/updated"\n', encoding="utf-8", newline="\n")
    _git(origin, "checkout", "-q", "-b", "next")
    _git(origin, "add", "deploy/update.sh")
    _git(origin, "commit", "-q", "-m", "c2")
    merged = _git(origin, "rev-parse", "HEAD")
    _git(origin, "checkout", "-q", "main")
    _press_during_health_check(tmp_path, then='git -C "$ORIGIN" update-ref refs/heads/main ' + merged + ";")
    proc = _run(env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (home / "updated").exists()
    assert not (home / "status" / "update-result.json").exists()  # update.sh writes it, not «уже установлена»


def _press_during_the_first_fetch(then: str = ":") -> str:
    """The button is pressed while a fetch that succeeds is at work; `then` happens to GitHub at the same time."""
    return ('sleep() { :; }\n'
            'timeout() {\n'
            '  command timeout "$@"; local rc=$?\n'
            '  case "$*" in *" fetch "*)\n'
            '    echo x >> "$ERP_HOME/fetches"\n'
            f'    [ -e "$ERP_HOME/pressed" ] || {{ : > "$ERP_HOME/pressed"; touch "$ERP_HOME/update-now"; {then}; }} ;;\n'
            '  esac\n'
            '  return $rc\n'
            '}\n')


def test_press_during_a_successful_fetch_fetches_again_and_is_answered(tmp_path: Path) -> None:
    home, _, env = _pressed_meanwhile(tmp_path, hook=_press_during_the_first_fetch())
    proc = _run(env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (home / "fetches").read_text(encoding="utf-8").split() == ["x", "x"]
    assert json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))["ok"] is True
    assert not (home / "update-now").exists()


def test_second_fetch_failing_installs_nothing_of_the_first(tmp_path: Path) -> None:
    home, origin, env = _pressed_meanwhile(tmp_path, hook=_press_during_the_first_fetch('mv "$ORIGIN" "$ORIGIN.off"'))
    (origin / "deploy").mkdir()  # main is ahead: the first fetch brings a version to install
    (origin / "deploy" / "update.sh").write_text('touch "$ERP_HOME/updated"\n', encoding="utf-8", newline="\n")
    _git(origin, "add", "deploy/update.sh")
    _git(origin, "commit", "-q", "-m", "c2")
    proc = _run(env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert json.loads((home / "status" / "update-status.json").read_text(encoding="utf-8"))["kind"] == "fetch"
    assert not (home / "updated").exists() and not (home / "app.new").exists()
    assert not (home / "status" / "update-result.json").exists()
    assert not (home / "update-now").exists()


def test_press_at_the_very_end_of_the_silent_exit_is_taken(tmp_path: Path) -> None:
    home, _, env = _pressed_meanwhile(tmp_path, hook="")
    shim = tmp_path / "shims" / "python3"  # the last serverstate.py call before the exit
    line = 'case "$*" in *"serverstate.py protect") touch "$ERP_HOME/update-now";; esac\n'
    shim.write_text(shim.read_text(encoding="utf-8").replace("#!/bin/sh\n", "#!/bin/sh\n" + line), encoding="utf-8",
                    newline="\n")
    proc = _run(env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads((home / "status" / "update-result.json").read_text(encoding="utf-8"))["ok"] is True
    assert not (home / "update-now").exists()


def test_workflow_wait_step_reads_update_status() -> None:
    text = (SCRIPT.parents[1] / ".github" / "workflows" / "update-server.yml").read_text(encoding="utf-8")
    assert "/update-status.json" in text and "select(.ok == false)" in text and "finished_at" in text
