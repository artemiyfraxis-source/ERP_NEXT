"""Makes `fixtures/pdf-font-matrix.json`: what `main`'s readers make of every file of `test_pdf_font_matrix.py` — a fingerprint
of the fields per reader, which readers' answers have the remark, and the pages it names.

The files and the fingerprinting are this branch's, the readers — the ones of the directory given. In the repository root:

    git archive origin/main backend | tar -x -C <an empty directory>
    backend/.venv/Scripts/python backend/tests/make_pdf_goldens.py <the directory>/backend

After a DELIBERATE change of a reading give it the changed code instead (`make_pdf_goldens.py backend`) and commit the new
file with the change: `git diff` of it lists the files read otherwise, and the PR says why."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
GOLDEN = HERE / "tests" / "fixtures" / "pdf-font-matrix.json"


def main(readers: Path) -> None:
    sys.path[:] = [str(readers), *(path for path in sys.path if path and Path(path).resolve() != HERE / "tests")]
    import app

    assert [Path(path).resolve() for path in app.__path__] == [readers / "app"], app.__path__
    sys.path[0] = str(HERE)  # `tests` — this branch's; `app` is loaded already and keeps its place
    from tests.pdf_font_cases import group_files, groups
    from app.shared.pdf_text import undecoded_pages
    from tests.pdf_readings import READERS, fingerprint, plain, read, remarks

    made = {}
    for group in groups():
        for name, content in group_files(group).items():
            answers = [plain(read(content, reader)) for reader in READERS]
            made[name] = " ".join((*map(fingerprint, answers), "".join("+" if remarks(answer) else "-" for answer in answers),
                                   ",".join(map(str, undecoded_pages(content))) or "none"))
    GOLDEN.write_text(json.dumps(made, ensure_ascii=False, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(len(made), "files,", len(made) * len(READERS), "readings by", app.__path__)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
