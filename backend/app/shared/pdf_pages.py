"""How many pages an uploaded PDF has, without reading them."""

from __future__ import annotations

STEPS_MAX = 50_000  # nodes and references of a page tree looked at; the longest real document has hundreds


def more_pages_than(reader, limit: int) -> bool:
    """Whether a PDF (pypdf's reader) has more than `limit` pages: its page tree is walked only until that is known,
    the pages themselves are not read. A branch met twice is walked once; a tree too tangled to count is over any
    limit."""
    seen: dict[int, object] = {}
    waiting, pages = [reader.root_object["/Pages"]], 0
    for _step in range(STEPS_MAX):
        if not waiting:
            return False
        node = waiting.pop().get_object()
        if not isinstance(node, dict):
            continue
        if node.get("/Type") == "/Page" or "/Kids" not in node:
            pages += 1
            if pages > limit:
                return True
        elif id(node) not in seen:
            seen[id(node)] = node
            kids = node["/Kids"].get_object()
            waiting.extend(kids if isinstance(kids, list) else ())
    return True
