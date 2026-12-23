"""deploy/move-local-db.ps1 (the owner's local ERP → the shop server) and the question it asks first, dry: the server, ssh, scp,
erp.sh and the local ERP are stand-ins in a temporary folder. The server is asked whether its data may be replaced before
anything is stopped, every line of the remote script is reached, and «данные сервера не тронуты» is said only when they are."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from importlib.machinery import PathFinder
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.modules.techcards.infrastructure import ProjectTechcardRow, TechcardRevisionRow
from app.modules.techcards.project_cards import TechcardStatus
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.shared.persistence import Base

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND.parent / "deploy" / "move-local-db.ps1"
TEXT = SCRIPT.read_text(encoding="utf-8-sig")
QUESTION = re.search(r"/erp\.sh run .*api python (.+)\"", TEXT)[1]
REMOTE = re.search(r"\$remote = @'\r?\n(.*?)\r?\n'@", TEXT, re.DOTALL)[1].replace("\r", "")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = (str(GIT_BASH) if GIT_BASH.exists() else None) if os.name == "nt" else shutil.which("bash")
SWITCHING_OFF = "== Выключаю автообновление и локальную ERP"
OUTSIDE = re.compile(r"(?<![\w.:/])/(?!dev/null)\S+")  # an absolute path, /dev/null aside
ZONE = ["--source-zone", "Europe/Berlin"] if "$zone" in REMOTE else []  # #1567
UNTOUCHED = 10  # the remote script's exit code: nothing was replaced and the server runs as before
NOW = datetime(2026, 12, 22, 9, 0)


def test_the_server_is_asked_before_anything_is_stopped():
    steps = (QUESTION, "auto-update-local.ps1') -Uninstall", "'erp.stop') (Get-Date", "& scp @ssh", "./erp.sh backup-now",
             "trap 'rm -f ../../import/real.db; ./erp.sh up -d api worker", "./erp.sh stop api worker", "sqlite_to_postgres.py --sqlite")
    places = [TEXT.index(step) for step in steps]
    assert places == sorted(places)


# ── The question itself ──────────────────────────────────────────────────


@pytest.fixture
def copy_script(monkeypatch):
    """The script behind the question, loaded the way the server image starts it: by path, so its own folder is on sys.path
    and backend/ is not (the image sets no PYTHONPATH)."""
    path = (BACKEND / QUESTION.split()[0]).resolve()
    monkeypatch.setattr(sys, "path", [str(path.parent), *(entry for entry in sys.path if Path(entry or ".").resolve() != BACKEND)])
    monkeypatch.setattr(sys, "argv", QUESTION.split())
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_finds_the_app_by_itself(copy_script):
    found = PathFinder.find_spec("app", sys.path)
    assert found is not None and Path(found.origin).resolve() == BACKEND / "app" / "__init__.py"


@pytest.mark.parametrize("arguments", [["--check"], ["--sqlite", "local.db", "--yes", *ZONE]], ids=["question", "replacement"])
def test_only_postgresql_is_asked_and_replaced(copy_script, monkeypatch, capsys, arguments):
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite+pysqlite:///server.db")
    monkeypatch.setattr(sys, "argv", [QUESTION.split()[0], *arguments])
    assert copy_script.main() == 2
    assert tuple(capsys.readouterr()) == ("", "ERP_DATABASE_URL is not PostgreSQL: 'sqlite+pysqlite:///server.db'\n")


@pytest.mark.parametrize(("issued", "kit", "answer"), [
    ({}, "draft", None),  # drafts hold nothing, like in «Удалить проект…»
    ({"status": TechcardStatus.ISSUED.value, "revision": 1, "issued_at": NOW}, None, "выданных ЭТК 1, ревизий ЭТК 0, выпусков ТД 0"),
    ({}, "signing", "выданных ЭТК 0, ревизий ЭТК 0, выпусков ТД 1"),
], ids=["drafts", "issued-etk-without-its-revision-row", "kit-from-a-draft-etk"])
def test_the_question_is_answered_by_the_rule_of_the_project_delete(copy_script, issued, kit, answer):
    """The rule itself, on SQLite; asked of a PostgreSQL server — tests/techcards/test_card_delete_postgres.py."""
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine, tables=[row.__table__ for row in (ProjectTechcardRow, TechcardRevisionRow, TdIssueRow)])
    with Session(engine) as session:
        card = ProjectTechcardRow(**{
            "id": uuid4(), "version": 1, "project": "621К.2", "item_index": "КБ1", "product_name": "Жгут", "source_calculation": "",
            "status": TechcardStatus.DRAFT.value, "revision": 0, "document": {"operations": []}, "manual_operation_keys": [],
            "created_at": NOW, "updated_at": NOW, **issued})
        session.add(card)
        session.flush()
        if kit:
            session.add(TdIssueRow(
                id=uuid4(), version=1, project_card_id=card.id, change_no=0, sequence_no=1, method_code="85", status=kit,
                etk_revision=0, snapshot={}, signatories={}, created_at=NOW, created_by="Тест"))
        session.commit()
        if answer is None:
            assert copy_script.refuse_to_drop_documents(session.connection()) is None
        else:
            with pytest.raises(SystemExit) as refused:  # a text here is exit code 1, and the text goes to stderr
                copy_script.refuse_to_drop_documents(session.connection())
            assert refused.value.code == (f"На сервере есть документы, которые хранят 5 лет: {answer}. "
                                          "Замена данных стёрла бы их — ничего не записано.")
    engine.dispose()


# ── The script around it ─────────────────────────────────────────────────


def _stub(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _stand_ins(folder: Path) -> None:
    """ssh and scp that note their call in %CALLS% and answer %SAYS%."""
    folder.mkdir(parents=True)
    for name in ("ssh", "scp"):
        if os.name == "nt":
            (folder / f"{name}.cmd").write_text(f'@echo off\r\necho {name} %*>> "%CALLS%"\r\nexit /b %SAYS%\r\n', encoding="ascii")
        else:
            _stub(folder / name, f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\nexit "$SAYS"\n')


def _powershell(script: Path, bin_dir: Path, *arguments: str, **environment: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *arguments],
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **environment}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def _move(tmp_path: Path, server_says: int) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    """The script itself over a stand-in local ERP; ssh and scp answer `server_says`."""
    demo, bin_dir, log = tmp_path / "demo", tmp_path / "bin", tmp_path / "calls.log"
    _stand_ins(bin_dir)
    for folder in (demo / "backend", demo / "scripts"):
        folder.mkdir(parents=True, exist_ok=True)
    (demo / "backend" / "real.db").write_bytes(b"")
    (demo / "scripts" / "auto-update-local.ps1").write_text(
        "param([switch]$Uninstall)\nSet-Content (Join-Path $PSScriptRoot 'uninstalled') 'x'\n", encoding="utf-8")
    # Even past the stand-ins nothing could be reached: loopback, no such user, no key.
    arguments = ["-Server", "127.0.0.1", "-User", "nobody", "-Key", str(tmp_path / "no-key"), "-Demo", str(demo), "-Port", "1"]
    if "$SourceZone" in TEXT:  # #1567
        arguments += ["-SourceZone", "Europe/Berlin"]
    done = _powershell(SCRIPT, bin_dir, *arguments, CALLS=str(log), SAYS=str(server_says))
    return done, log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else [], demo


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
def test_a_refusing_server_leaves_the_local_erp_running(tmp_path):
    done, calls, demo = _move(tmp_path, server_says=1)
    assert done.returncode != 0 and SWITCHING_OFF not in done.stdout
    assert len(calls) == 1 and calls[0].startswith("ssh "), (calls, done.stderr)
    assert f"run --rm --no-deps api python {QUESTION}" in calls[0]  # a question never starts or recreates the database
    assert not (demo / "scripts" / "uninstalled").exists()  # auto-update is still on
    assert [path.name for path in (demo / "backend").iterdir()] == ["real.db"]  # no erp.stop, no snapshot


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
@pytest.mark.parametrize(("script", "arguments", "given"), [
    ("move-local-db.ps1", ["-SourceZone", "Europe/Berlin"], {}),
    ("move-local-db.ps1", ["-SourceZone", "Europe/Berlin"], {"ERP_SERVER": "127.0.0.1"}),
    ("move-local-db.ps1", ["-SourceZone", "Europe/Berlin"], {"ERP_SERVER_USER": "nobody"}),
    ("push.ps1", ["-Server", "127.0.0.1"], {}),
], ids=["move", "move-without-the-user", "move-without-the-address", "push-without-the-user"])
def test_without_the_server_in_the_environment_nothing_is_called(tmp_path, script, arguments, given):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _stand_ins(bin_dir)
    # Called from a script, as from a window: with -File Windows PowerShell leaves $PSScriptRoot empty in the defaults of push.ps1.
    call = tmp_path / "call.ps1"
    call.write_text(f"[Console]::OutputEncoding = [Text.Encoding]::UTF8\n& '{SCRIPT.with_name(script)}' {' '.join(arguments)}\n",
                    encoding="utf-8-sig")
    done = _powershell(call, bin_dir, **{"ERP_SERVER": "", "ERP_SERVER_USER": "", "CALLS": str(log), "SAYS": "0", "NO_COLOR": "1", **given})
    assert done.returncode != 0 and not log.exists()
    said = "".join((done.stdout + done.stderr).replace("|", " ").split())  # the console breaks lines anywhere, pwsh with a «|»
    assert "ERP_SERVER_USER" in said


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
def test_a_free_server_lets_the_move_go_on(tmp_path):
    (tmp_path / "demo" / "backend" / "erp.stop").mkdir(parents=True)  # erp.stop cannot be written: the move ends right there
    done, calls, demo = _move(tmp_path, server_says=0)
    assert done.returncode != 0 and SWITCHING_OFF in done.stdout, done.stderr
    assert len(calls) == 1 and (os.name != "nt" or (demo / "scripts" / "uninstalled").exists())  # `powershell` is Windows only


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
def test_untouched_is_said_only_when_nothing_was_replaced(tmp_path):
    """The end of the script, for each exit code of its remote part (255 — the connection dropped)."""
    _stand_ins(tmp_path / "bin")
    end = TEXT[TEXT.rindex("\n", 0, TEXT.index('"${sudo}bash -s"')) + 1:]
    script = tmp_path / "end.ps1"
    script.write_text(f"""$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ssh = @(); $target = 'nobody@127.0.0.1'; $sudo = ''; $Server = '127.0.0.1'; $db = 'real.db'; $remote = 'x'; $SourceZone = 'Europe/Berlin'
foreach ($code in 0, {UNTOUCHED}, 1, 137, 255) {{
  $env:SAYS = "$code"
  Write-Host "=== $code"
  try {{
{end}
  }} catch {{ Write-Host $_.Exception.Message }}
}}
""", encoding="utf-8-sig")
    done = _powershell(script, tmp_path / "bin", CALLS=str(tmp_path / "calls.log"))
    said = {int(code): text for code, text in re.findall(r"=== (\d+)\r?\n(.*?)(?====|\Z)", done.stdout, re.DOTALL)}

    assert list(said) == [0, UNTOUCHED, 1, 137, 255], done.stderr
    assert "Готово" in said[0]
    assert "данные сервера не тронуты" in said[UNTOUCHED]
    for code in (1, 137, 255):
        assert "результат неизвестен — проверьте сервер (http://127.0.0.1)" in said[code] and "real.db" in said[code]
    assert [code for code, text in said.items() if "не тронуты" in text] == [UNTOUCHED]
    assert [code for code, text in said.items() if "Готово" in text] == [0]


@pytest.mark.skipif(BASH is None, reason="нужен bash")
@pytest.mark.parametrize(("fails", "steps", "ends"), [
    ("", "backup-now stop alembic replace up", 0),
    ("copy", "", UNTOUCHED),  # the new copy did not arrive: the one of an earlier move is not loaded instead
    ("backup-now", "backup-now", UNTOUCHED),  # nothing is stopped yet
    ("alembic", "backup-now stop alembic up", UNTOUCHED),
    ("alembic up", "backup-now stop alembic up", None),  # nothing replaced, but the server's ERP is down
    ("cut-after-stop up", "backup-now stop up", None),  # the text broke off with the server stopped, and it does not start
    ("cut-before-replace", "backup-now stop alembic up", None),
    ("replace", "backup-now stop alembic replace up", None),
    ("up", "backup-now stop alembic replace up", None),  # replaced, not started
], ids=lambda value: value or "nothing" if isinstance(value, str) else str(value))
def test_the_remote_script_starts_the_server_again_and_tells_how_it_ended(tmp_path, fails, steps, ends):
    """Piped to `bash -s` as PowerShell pipes it (CRLF at the end), over an erp.sh that reads stdin as compose does. `ends`:
    None — neither «готово» nor «не тронуты»."""
    for folder in ("opt/erp/import", "opt/erp/app/deploy", "tmp"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "opt" / "erp" / "import" / "real.db").write_bytes(b"of an earlier move")
    if fails != "copy":
        (tmp_path / "tmp" / "real.db").write_bytes(b"db")
    _stub(tmp_path / "opt" / "erp" / "app" / "deploy" / "erp.sh", """#!/bin/sh
cat > /dev/null
case "$*" in *alembic*) step=alembic ;; *sqlite_to_postgres*) step=replace ;; *) step=$1 ;; esac
echo "$step $*" >> calls.log
case " $FAILS " in *" $step "*) exit 10 ;; esac  # the worst code to fail with: it must not pass for «untouched»
""")
    remote = REMOTE.replace("/opt/erp", "opt/erp").replace("/tmp/real.db", "tmp/real.db")  # its paths, inside tmp_path
    # CI may run on the shop's own server: past tmp_path the script names only the container's paths, handed to erp.sh.
    assert all(path.startswith("/app/") for path in OUTSIDE.findall(remote))
    for cut, line in (("cut-after-stop", "./erp.sh run --rm -e "), ("cut-before-replace", "./erp.sh run --rm api python")):
        if cut in fails:
            remote = remote.partition(line)[0]
    done = subprocess.run([BASH, "-s"], input=f"chown() {{ :; }}\n{remote}\r\n".encode(), cwd=tmp_path, capture_output=True,
                          timeout=120, env={**os.environ, "FAILS": fails})

    log = tmp_path / "opt" / "erp" / "app" / "deploy" / "calls.log"
    calls = log.read_bytes().decode().split("\n")[:-1] if log.exists() else []
    assert " ".join(call.split(" ")[0] for call in calls) == steps, done.stderr
    assert not (tmp_path / "opt" / "erp" / "import" / "real.db").exists()  # the API's folder keeps no copy, whatever the end
    assert done.returncode == ends if ends is not None else done.returncode not in (0, UNTOUCHED)
    if ends == 0:
        assert calls[3].endswith(" --yes") and calls[4] == "up up -d api worker"
        assert REMOTE.splitlines()[-1].startswith("#")  # Git Bash drops the CR by itself, the server's bash does not
