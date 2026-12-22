"""deploy/move-local-db.ps1 (the owner's local ERP → the shop server) and the question it asks first, dry: the server, ssh, scp,
erp.sh and the local ERP are stand-ins in a temporary folder. The server is asked whether its data may be replaced before
anything is stopped, and every line of the remote script is reached."""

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
QUESTION = re.search(r"/erp\.sh run --rm api python (.+)\"", TEXT)[1]
REMOTE = re.search(r"\$remote = @'\r?\n(.*?)\r?\n'@", TEXT, re.DOTALL)[1].replace("\r", "")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = (str(GIT_BASH) if GIT_BASH.exists() else None) if os.name == "nt" else shutil.which("bash")
SWITCHING_OFF = "== Выключаю автообновление и локальную ERP"
OUTSIDE = re.compile(r"(?<![\w.:/])/(?!dev/null)\S+")  # an absolute path, /dev/null aside
NOW = datetime(2026, 12, 22, 9, 0)


def test_the_server_is_asked_before_anything_is_stopped():
    steps = (QUESTION, "auto-update-local.ps1') -Uninstall", "'erp.stop') (Get-Date", "& scp @ssh", "./erp.sh backup-now",
             "trap './erp.sh up -d api worker", "./erp.sh stop api worker", "sqlite_to_postgres.py --sqlite")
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


@pytest.mark.parametrize(("issued", "kit", "answer"), [
    ({}, "draft", None),  # drafts hold nothing, like in «Удалить проект…»
    ({"status": TechcardStatus.ISSUED.value, "revision": 1, "issued_at": NOW}, None, "выданных ЭТК 1, ревизий ЭТК 0, выпусков ТД 0"),
    ({}, "signing", "выданных ЭТК 0, ревизий ЭТК 0, выпусков ТД 1"),
], ids=["drafts", "issued-etk-without-its-revision-row", "kit-from-a-draft-etk"])
def test_the_question_is_answered_by_the_rule_of_the_project_delete(tmp_path, monkeypatch, capsys, copy_script, issued, kit, answer):
    """SQLite stands in for the server: the question only reads."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'server.db').as_posix()}"
    engine = create_engine(url)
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
    engine.dispose()
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    if answer is None:
        assert copy_script.main() == 0
        assert capsys.readouterr().out == "На сервере нет выданных документов — его данные можно заменить.\n"
    else:
        with pytest.raises(SystemExit) as refused:  # a text here is exit code 1, and the text goes to stderr
            copy_script.main()
        assert refused.value.code == (f"На сервере есть документы, которые хранят 5 лет: {answer}. "
                                      "Замена данных стёрла бы их — ничего не записано.")


# ── The script around it ─────────────────────────────────────────────────


def _stub(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _move(tmp_path: Path, server_says: int) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    """The script itself, a stand-in local ERP and stand-ins for ssh and scp that answer `server_says`."""
    demo, bin_dir, log = tmp_path / "demo", tmp_path / "bin", tmp_path / "calls.log"
    for folder in (demo / "backend", demo / "scripts", bin_dir):
        folder.mkdir(parents=True, exist_ok=True)
    (demo / "backend" / "real.db").write_bytes(b"")
    (demo / "scripts" / "auto-update-local.ps1").write_text(
        "param([switch]$Uninstall)\nSet-Content (Join-Path $PSScriptRoot 'uninstalled') 'x'\n", encoding="utf-8")
    for name in ("ssh", "scp"):
        if os.name == "nt":
            (bin_dir / f"{name}.cmd").write_text(f'@echo off\r\necho {name} %*>> "%CALLS%"\r\nexit /b {server_says}\r\n', encoding="ascii")
        else:
            _stub(bin_dir / name, f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\nexit {server_says}\n')
    # Even past the stand-ins nothing could be reached: loopback, no such user, no key.
    arguments = ["-Server", "127.0.0.1", "-User", "nobody", "-Key", str(tmp_path / "no-key"), "-Demo", str(demo), "-Port", "1"]
    if "$SourceZone" in TEXT:  # #1567
        arguments += ["-SourceZone", "Europe/Berlin"]
    done = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *arguments],
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "CALLS": str(log)}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    return done, log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else [], demo


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
def test_a_refusing_server_leaves_the_local_erp_running(tmp_path):
    done, calls, demo = _move(tmp_path, server_says=1)
    assert done.returncode != 0 and SWITCHING_OFF not in done.stdout
    assert len(calls) == 1 and calls[0].startswith("ssh ") and QUESTION in calls[0], (calls, done.stderr)
    assert not (demo / "scripts" / "uninstalled").exists()  # auto-update is still on
    assert [path.name for path in (demo / "backend").iterdir()] == ["real.db"]  # no erp.stop, no snapshot


@pytest.mark.skipif(POWERSHELL is None, reason="нужен PowerShell")
def test_a_free_server_lets_the_move_go_on(tmp_path):
    (tmp_path / "demo" / "backend" / "erp.stop").mkdir(parents=True)  # erp.stop cannot be written: the move ends right there
    done, calls, demo = _move(tmp_path, server_says=0)
    assert done.returncode != 0 and SWITCHING_OFF in done.stdout, done.stderr
    assert len(calls) == 1 and (os.name != "nt" or (demo / "scripts" / "uninstalled").exists())  # `powershell` is Windows only


@pytest.mark.skipif(BASH is None, reason="нужен bash")
@pytest.mark.parametrize("transfer", [0, 1], ids=["transferred", "refused"])
def test_the_remote_script_reaches_the_transfer_and_always_starts_the_server_again(tmp_path, transfer):
    """Piped to `bash -s` as PowerShell pipes it (CRLF at the end), over an erp.sh that reads stdin as compose does."""
    for folder in ("opt/erp/import", "opt/erp/app/deploy", "tmp"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "tmp" / "real.db").write_bytes(b"db")
    _stub(tmp_path / "opt" / "erp" / "app" / "deploy" / "erp.sh",
          f'#!/bin/sh\ncat > /dev/null\necho "$*" >> calls.log\ncase "$*" in *sqlite_to_postgres.py*) exit {transfer} ;; esac\n')
    remote = REMOTE.replace("/opt/erp", "opt/erp").replace("/tmp/real.db", "tmp/real.db")  # its paths, inside tmp_path
    # CI may run on the shop's own server: past tmp_path the script names only the container's paths, handed to erp.sh.
    assert all(path.startswith("/app/") for path in OUTSIDE.findall(remote))
    done = subprocess.run([BASH, "-s"], input=f"chown() {{ :; }}\n{remote}\r\n".encode(), cwd=tmp_path, capture_output=True, timeout=120)

    calls = (tmp_path / "opt" / "erp" / "app" / "deploy" / "calls.log").read_bytes().decode().split("\n")
    assert [" ".join(call.split(" ")[:2]) for call in calls] == ["backup-now", "stop api", "run --rm", "run --rm", "up -d", ""], done.stderr
    assert calls[2].endswith("alembic upgrade head") and "sqlite_to_postgres.py --sqlite" in calls[3] and calls[3].endswith(" --yes")
    assert (done.returncode == 0) is (transfer == 0)
    assert REMOTE.splitlines()[-1].startswith("#")  # Git Bash drops the CR by itself, the server's bash does not
