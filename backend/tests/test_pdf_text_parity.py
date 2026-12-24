"""The scanners of `pdf_text` against the expressions they came from (24.12.2026): on any input, a broken one too, they give
the same — only faster on a long one. The old ones stand here as they were; a reading changed on purpose changes both."""

from __future__ import annotations

import random
import re

import pytest

from app.shared import pdf_text as reader

_OBJECT = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj", re.S)
_REF = re.compile(rb"(\d+)\s+\d+\s+R")
_NAMED_REF = re.compile(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R")


def old_objects(data: bytes) -> dict[int, bytes]:
    return {int(match.group(1)): match.group(3) for match in _OBJECT.finditer(data)}


def old_content_refs(page: bytes) -> list[int]:
    match = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", reader._head(page))
    return [int(ref) for ref in _REF.findall(match.group(1))] if match else []


def old_font_names(body: bytes, objects: dict[int, bytes]) -> dict[bytes, int]:
    head = reader._head(body)
    resources = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", head)
    if resources:
        head = reader._head(objects.get(int(resources.group(1)), b""))
    font = re.search(rb"/Font\s*(<<.*?>>|(\d+)\s+\d+\s+R)", head, re.S)
    if not font:
        return {}
    table = reader._head(objects.get(int(font.group(2)), b"")) if font.group(2) else font.group(1)
    return {name: int(ref) for name, ref in _NAMED_REF.findall(table)}


def old_fonts_of_the_file(objects: dict[int, bytes]) -> dict[bytes, int]:
    names: dict[bytes, int] = {}
    for body in objects.values():
        names.update(old_font_names(body, objects))
    return names


def old_cmap(stream: bytes) -> tuple[int, dict[int, str]]:
    budget, width = reader._Budget(), 2
    space = re.search(rb"begincodespacerange\s*<([0-9A-Fa-f]+)>", stream)
    if space:
        width = max(1, len(space.group(1)) // 2)
    table: dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", stream, re.S):
        values = reader._HEX.findall(block)
        for source, target in zip(values[::2], values[1::2]):
            table[reader._int(source)] = reader._utf16(target)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", stream, re.S):
        for low, high, target in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", block):
            start, stop = reader._int(low), reader._int(high)
            budget.spend_codes(min(max(stop - start, 0), 0xFFFF) + 1)
            if target.startswith(b"["):
                for offset, item in enumerate(reader._HEX.findall(target)):
                    table[start + offset] = reader._utf16(item)
                continue
            base = reader._hex_bytes(target[1:-1])
            first, size = int.from_bytes(base, "big"), len(base)
            for offset in range(min(stop - start, 0xFFFF) + 1):
                shifted = ((first + offset) % (1 << (8 * size))).to_bytes(size, "big") if base else b""
                table[start + offset] = shifted.decode("utf-16-be", "ignore")
    return width, table


SPACES = (b"", b" ", b"\n", b"\r", b"\r\n", b"\t", b"\x00", b"\x0c", b"\x0b", b"  ")
COMMON = (b"[", b"]", b"<<", b">>", b"(>>)", b"(])", b"% [ ] >>\n", b"x", b"/", b"7", b"12345678901")
WORDS = {
    "objects": (*COMMON, b"1 0 obj", b"2 0 obj", b"2", b"0", b"obj", b"objx", b"endobj", b"endobjx", b"xendobj", b"endob", b"stream", b"endstream"),
    "contents": (*COMMON, b"/Contents", b"/Contents[", b"4 0 R", b"5 0 R", b"4", b"0", b"R", b"/MediaBox [0 0 9 9]", b"stream"),
    "fonts": (*COMMON, b"/Font", b"/Font<<", b"/FontX", b"/F1 5 0 R", b"/F2 6 0 R", b"/F1", b"7 0 R", b"8 0 R", b"/Resources 7 0 R", b"/Resources 8 0 R", b"stream"),
    "map": (*COMMON, b"beginbfchar", b"endbfchar", b"beginbfrange", b"beginbfrange", b"endbfrange", b"endbfrange", b"begincodespacerange", b"<01>",
            b"<02>", b"<0031>", b"<0032>", b"<01> <02> [", b"<01><03><0041>", b"<", b">", b"<00 31>", b"<>"),
}
FRAMES = {"objects": (b"1 0 obj ", b" endobj"), "contents": (b"/Contents [", b"]"), "fonts": (b"/Font <<", b">>"),
          "map": (b"beginbfrange <01> <04> ", b" endbfrange")}
CASES = 20_000  # of every kind


def written(kind: str, chance: random.Random) -> bytes:
    """Words and spaces put together at random; often without a space between, often cut in the middle of the last word; every other time
    inside what the scanner looks for."""
    out = b"".join(chance.choice(WORDS[kind]) + chance.choice(SPACES) for _ in range(chance.randint(1, 14)))
    if chance.random() < 0.5:
        out = out.join(FRAMES[kind])
    return out[:len(out) - chance.randint(0, 6)] if chance.random() < 0.2 else out


def outcome(call, *about):
    try:
        return call(*about)
    except Exception as error:  # noqa: BLE001 — the same refusal is the same reading
        return type(error).__name__


@pytest.mark.parametrize("kind", WORDS)
def test_the_scanners_give_what_the_old_expressions_gave(kind):
    chance = random.Random(1224)
    met = 0
    for _ in range(CASES):
        text = written(kind, chance)
        if kind == "objects":
            # …in the order of the file: the pages are read in it, and the last object names a font of the whole file.
            old = outcome(lambda data: list(old_objects(data).items()), text)
            new = outcome(lambda data: list(reader._objects(data, reader._Budget()).items()), text)
        elif kind == "contents":
            old, new = outcome(old_content_refs, text), outcome(reader._content_refs, text)
        elif kind == "map":
            old, new = outcome(old_cmap, text), outcome(lambda data: reader._cmap(data, reader._Budget()), text)
        else:
            objects = {number: written(kind, chance) for number in chance.sample(range(4, 9), 3)}
            old = outcome(old_font_names, text, objects), outcome(old_fonts_of_the_file, {**objects, 1: text})
            tables: dict = {}
            new = (outcome(reader._font_names, text, objects, tables),
                   outcome(lambda every: reader._fonts(every, reader._Budget())["*"], {**objects, 1: text}))
            assert outcome(reader._font_names, text, objects, tables) == new[0], "remembered as read"
        assert new == old, text
        met += old not in ({}, [], (2, {}), ({}, {}))
    assert met > CASES / 10, "the inputs say something, not only nothing"


def test_a_bracket_inside_an_array_is_read_as_it_was():
    for page, refs in ((b"/Contents [[4 0 R]]", [4]), (b"/Contents [4 0 R /MediaBox [0 0 9 9] 5 0 R", [4]), (b"/Contents [ % [\n4 0 R 5 0 R]", [4, 5])):
        assert reader._content_refs(page) == old_content_refs(page) == refs
    stream = b"beginbfrange <01> <02> [<0031> <0032> [<0033>] endbfrange"
    assert reader._cmap(stream, reader._Budget()) == old_cmap(stream) == (2, {1: "1", 2: "2", 3: "3"})


def test_a_long_object_number_is_read_as_it_was():
    assert reader._objects(b"12345678901 0 obj a endobj", reader._Budget()) == old_objects(b"12345678901 0 obj a endobj") == {12345678901: b" a "}
