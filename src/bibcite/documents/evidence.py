"""What is known about one document, and where each value was read.

A citation is only as good as its source, so no value travels without one:
``Found`` keeps the place beside the value, and ``Document`` keeps every place
that was checked, including the ones that had nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Written in the document itself.
ORIGINAL = "original"
# Stated by another public page about this document.
ELSEWHERE = "elsewhere"
# Worked out from dated public records, or from the web address.
INFERRED = "inferred"

FACTS = ("title", "author", "year")


@dataclass
class Found:
    """One value, ready to be written into BibTeX, and its source."""

    value: str
    source: str
    url: str = ""
    origin: str = ORIGINAL
    quote: str = ""
    # Better than an empty field, but no statement about it: the site's name
    # where no author is named. It never disputes a value somebody else gave.
    stand_in: bool = False


@dataclass
class Checked:
    """A place that was looked at for a field, and what came of it."""

    place: str
    result: str
    url: str = ""

    def as_dict(self) -> dict:
        found = {"place": self.place, "result": self.result}
        if self.url:
            found["url"] = self.url
        return found


@dataclass
class Link:
    url: str
    text: str = ""


@dataclass
class Document:
    """A web page or PDF, described by what it says about itself."""

    url: str
    kind: str = "web page"
    facts: dict[str, Found] = field(default_factory=dict)
    # Identity and record fields beyond the three facts: eprint, doi,
    # institution. Written only when the document states them.
    extras: dict[str, Found] = field(default_factory=dict)
    entry_type: str = "misc"
    site: str = ""
    checked: dict[str, list[Checked]] = field(default_factory=dict)
    # Hints a person can follow, never written into the entry.
    clues: dict[str, list[str]] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    # A web page's one-line descriptions of itself, which may be the title of
    # the paper it presents.
    summaries: list[str] = field(default_factory=list)
    feeds: list[str] = field(default_factory=list)
    # arXiv ids of work the document cites, oldest first: it is no older than
    # the last of them.
    cited_arxiv: list[str] = field(default_factory=list)
    # The address a PDF prints as the website of its work.
    website: str = ""

    def value(self, name: str) -> str:
        found = self.facts.get(name) or self.extras.get(name)
        return found.value if found else ""

    @property
    def missing(self) -> list[str]:
        return [name for name in FACTS if name not in self.facts]

    def fill(self, name: str, found: Found | None) -> bool:
        """Set a fact that is still empty. True when it was."""
        if found is None or not found.value or name in self.facts:
            return False
        self.facts[name] = found
        return True

    def note(self, names: tuple[str, ...], place: str, result: str, url: str = "") -> None:
        for name in names:
            self.checked.setdefault(name, []).append(Checked(place, result, url))

    def clue(self, name: str, text: str) -> None:
        if text and text not in self.clues.setdefault(name, []):
            self.clues[name].append(text)
