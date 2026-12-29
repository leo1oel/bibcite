"""A small HTML tree that reads any page in time linear in its length.

Pages arrive as single lines of several hundred thousand characters, on which a
regular expression with a lazy ``.*?`` backtracks for tens of seconds, so the
page is parsed once and every reader walks the result.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser

VOID = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
# Their text is code or drawing, never words a reader sees.
SILENT = frozenset("script style svg noscript template iframe math".split())
INLINE = frozenset(
    "a abbr b bdi cite code em font i kbd mark q s small span strong sub sup time u var".split()
)
# HTML lets these be left open; the next one closes the last.
SELF_CLOSING = {
    "li": {"ul", "ol", "menu"},
    "p": {"div", "section", "article", "main", "body", "li", "td", "blockquote"},
    "dt": {"dl"},
    "dd": {"dl"},
    "tr": {"table", "tbody", "thead"},
    "td": {"tr"},
    "th": {"tr"},
    "option": {"select"},
}


@dataclass(eq=False)
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    parent: Node | None = None
    children: list[Node | str] = field(default_factory=list)

    def get(self, name: str) -> str:
        return self.attrs.get(name, "")

    def ancestors(self) -> Iterator[Node]:
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def walk(self) -> Iterator[Node]:
        """This node and everything under it, in document order."""
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(c for c in reversed(node.children) if isinstance(c, Node))

    def find_all(self, *tags: str) -> Iterator[Node]:
        return (n for n in self.walk() if n.tag in tags)

    def raw_text(self) -> str:
        """Text exactly as written, for scripts and preformatted blocks."""
        parts: list[str] = []
        stack: list[Node | str] = [self]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                parts.append(item)
            elif item.tag == "br":
                parts.append("\n")
            else:
                stack.extend(reversed(item.children))
        return "".join(parts)

    def text(self) -> str:
        """The words a reader sees, on one line."""
        return " ".join(block.text for block in blocks(self))

    @property
    def classes(self) -> str:
        """Class, id and test hooks, which templates name after their content."""
        return " ".join(
            self.get(name) for name in ("class", "id", "itemprop", "rel", "aria-label")
        ).lower()


@dataclass
class Block:
    """One run of visible text between block-level boundaries."""

    node: Node
    pieces: list[tuple[str, Node]] = field(default_factory=list)

    @property
    def text(self) -> str:
        joined = ""
        for piece, _ in self.pieces:
            # Neighbouring elements often have no space between them and are
            # set apart by style alone: "Dec 8, 2026" beside "Research". A
            # word split for styling ("W" + "orld") continues in lower case.
            if (
                joined
                and piece[:1].isalnum()
                and piece[:1] == piece[:1].upper()
                and (joined[-1].islower() or joined[-1].isdigit())
            ):
                joined += " "
            joined += piece
        return re.sub(r"\s+([,.;:!?)\]])", r"\1", " ".join(joined.split()))


def blocks(root: Node) -> list[Block]:
    found: list[Block] = []
    current: Block | None = None
    # The flag says whether the element is being entered: leaving a block
    # element ends the run of text as much as entering one does.
    stack: list[tuple[Node | str, Node, bool]] = [(root, root, True)]
    while stack:
        item, owner, entering = stack.pop()
        if isinstance(item, str):
            if current is None:
                if not item.strip():
                    continue
                current = Block(owner)
                found.append(current)
            current.pieces.append((item, owner))
            continue
        if item.tag in SILENT or "hidden" in item.attrs:
            continue
        if item.tag not in INLINE:
            current = None
        if not entering:
            continue
        stack.append((item, owner, False))
        stack.extend((child, item, True) for child in reversed(item.children))
    return found


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.node = self.root
        self.open: Counter[str] = Counter()

    def _leave(self, node: Node) -> None:
        """Close every element up to and including ``node``."""
        while True:
            closing = self.node
            self.open[closing.tag] -= 1
            self.node = closing.parent or self.root
            if closing is node or closing.parent is None:
                return

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        boundary = SELF_CLOSING.get(tag)
        if boundary and self.open[tag]:
            node = self.node
            while node.parent is not None and node.tag not in boundary:
                if node.tag == tag:
                    self._leave(node)
                    break
                node = node.parent
        child = Node(tag, {k: v or "" for k, v in reversed(attrs)}, self.node)
        self.node.children.append(child)
        if tag not in VOID:
            self.node = child
            self.open[tag] += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Browsers ignore the slash on ordinary HTML tags; only drawings use it.
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.open["svg"]:
            self._leave(self.node)

    def handle_endtag(self, tag: str) -> None:
        # Checked first so that a stray end tag costs nothing on a deep page.
        if not self.open[tag]:
            return
        node = self.node
        while node.tag != tag and node.parent is not None:
            node = node.parent
        self._leave(node)

    def handle_data(self, data: str) -> None:
        self.node.children.append(data)


def parse_html(text: str) -> Node:
    builder = _Builder()
    builder.feed(text)
    builder.close()
    return builder.root
