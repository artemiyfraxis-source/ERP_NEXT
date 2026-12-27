"""deploy/requirements.hashed.txt = the pins of backend/requirements.lock.txt plus the SHA-256 of their files on PyPI. The
server image installs from it (Dockerfile, `pip install --require-hashes`): a package whose file is not one of these is
refused. After any change of the lock:

    python deploy/hash-requirements.py            # rewrites the file (reads pypi.org, needs only the standard library)

Listed are the wheels the image can use (CPython 3.12, Linux, x86-64 and ARM64); a package without one gets its source
archive. test/deploy/images.test.sh fails while the pins of the two files differ."""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent
LOCK = DEPLOY.parent / "backend" / "requirements.lock.txt"
TARGET = DEPLOY / "requirements.hashed.txt"
HEADER = ("# Written by `python deploy/hash-requirements.py` from backend/requirements.lock.txt — do not edit by hand.\n"
          "# The server image installs from this file only: pip install --require-hashes (Dockerfile).\n")
WHEEL = re.compile(r"-(?P<python>[^-]+)-(?P<abi>[^-]+)-(?P<platform>[^-]+)\.whl$")


def fits(filename: str) -> bool:
    found = WHEEL.search(filename)
    if not found:
        return False
    pythons, abis = found["python"].split("."), found["abi"].split(".")
    if "cp312" in abis:
        python = True
    elif "abi3" in abis:
        python = any(re.fullmatch(r"cp3(\d|1[0-2])", tag) for tag in pythons)
    else:
        python = "none" in abis and any(tag in {"py3", "cp312", "py312"} for tag in pythons)
    platforms = found["platform"].split(".")
    return python and any(tag == "any" or re.fullmatch(r"manylinux\w*_(x86_64|aarch64)", tag) for tag in platforms)


def hashes(name: str, version: str) -> list[str]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as answer:
        files = json.load(answer)["urls"]
    chosen = [item for item in files if item["packagetype"] == "bdist_wheel" and fits(item["filename"])] \
        or [item for item in files if item["packagetype"] == "sdist"]
    if not chosen:
        raise SystemExit(f"{name}=={version}: на PyPI нет файла для образа")
    return sorted({item["digests"]["sha256"] for item in chosen})


def main() -> None:
    text = HEADER
    pins = [line.strip() for line in LOCK.read_text(encoding="utf-8").splitlines() if line.strip()]
    for pin in pins:
        name, separator, version = pin.partition("==")
        if not separator:
            raise SystemExit(f"{LOCK.name}: строка без версии: {pin}")
        text += pin + "".join(f" \\\n    --hash=sha256:{value}" for value in hashes(name, version)) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"{TARGET.name}: пакетов {len(pins)}")


if __name__ == "__main__":
    main()
