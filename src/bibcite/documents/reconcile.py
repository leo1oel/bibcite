"""Adding a page or PDF to a .bib file that may hold it already.

What the file holds was often checked by a person, and the page may be read
worse today than it was then. So a value in the file is never changed or
dropped by adding the address again: an empty field is filled, a value that
differs from the page's is reported beside it, and the choice is left to
whoever reads the report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..bibfile import entry_arxiv_id, load_bib_file, upsert_entry, _write_db
from ..normalize import first_author_last_name, titles_similar
from .evidence import FACTS, Document
from .names import plain_key
from .owncite import address_key
from .tex import from_tex

# Where a file that names the document by other means keeps its address.
_ADDRESSES = ("url", "howpublished", "note")
# Filled when empty like the three facts, but never disputed: the published
# record and the preprint of one work rightly differ in them.
_IDENTITY = ("url", "howpublished", "institution", "doi")


@dataclass
class Reconciled:
    """What adding a document did to the file."""

    # "added", "exists" (nothing changed), "filled", "replaced", or
    # "no_match_to_replace".
    action: str
    key: str
    # The entry as the file now has it.
    entry: dict = field(default_factory=dict)
    # That entry before anything was added; empty for a document new to the file.
    before: dict = field(default_factory=dict)
    filled: list[str] = field(default_factory=list)
    # Facts for which the document says something else than the file.
    conflicts: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)


def _held(entry: dict, name: str) -> str:
    """The value the file has for a field. Braces around nothing, and a
    placeholder somebody left, are no value."""
    value = str(entry.get(name, "")).strip()
    return value if from_tex(value) else ""


def find_document(entries: list[dict], addresses: list[str], entry: dict) -> dict | None:
    """The entry of the file that cites this very document."""
    wanted = {address_key(a) for a in addresses} - {""}
    for held in entries:
        spelled = " ".join(str(held.get(name, "")) for name in _ADDRESSES)
        for address in re.findall(r"https?://[^\s{}]+", spelled):
            if address_key(address) in wanted:
                return held
    arxiv, doi = entry_arxiv_id(entry), entry.get("doi", "").lower()
    for held in entries:
        if arxiv and entry_arxiv_id(held) == arxiv:
            return held
        if doi and held.get("doi", "").lower() == doi:
            return held
    title, author = _words(entry.get("title", "")), entry.get("author", "")
    for held in entries:
        # A title alone may be shared by a paper and a post about it.
        if not title or _words(held.get("title", "")) != title:
            continue
        placed = any(_held(held, name) for name in ("url", "journal", "booktitle"))
        if not placed or not _held(held, "author"):
            return held
        if author and first_author_last_name(held["author"]) == first_author_last_name(author):
            return held
    return None


def _words(text: str) -> str:
    return plain_key(from_tex(text))


def _person(name: str) -> tuple[str, list[str]]:
    """(last name, given names), however the name is written."""
    if name.startswith("{") and name.endswith("}"):
        return _words(name), []
    if "," in name:
        last, given = name.split(",", 1)
        return _words(last), [_words(g) for g in from_tex(given).split() if _words(g)]
    parts = from_tex(name).split()
    return (plain_key(parts[-1]), [plain_key(g) for g in parts[:-1]]) if parts else ("", [])


def _same_person(a: str, b: str) -> bool:
    if _words(a) == _words(b):
        return True
    (last_a, given_a), (last_b, given_b) = _person(a), _person(b)
    if "".join([*given_a, last_a]) == "".join([*given_b, last_b]):
        return True
    # "J. Smith" is how some files write John Smith.
    return last_a == last_b and bool(given_a and given_b) and (
        given_a[0][:1] == given_b[0][:1] and 1 in (len(given_a[0]), len(given_b[0]))
    )


def _split_authors(value: str) -> list[str]:
    names, depth, start = [], 0, 0
    for m in re.finditer(r"[{}]|\s+and\s+", value):
        if m.group(0) == "{":
            depth += 1
        elif m.group(0) == "}":
            depth -= 1
        elif depth == 0:
            names.append(value[start : m.start()].strip())
            start = m.end()
    return [n for n in [*names, value[start:].strip()] if n]


def same_value(name: str, held: str, found: str) -> bool:
    """Whether two spellings of a field state the same thing."""
    if name == "year":
        return re.findall(r"\d{4}", held)[:1] == re.findall(r"\d{4}", found)[:1]
    if name != "author":
        return _words(held) == _words(found)
    ours, theirs = _split_authors(held), _split_authors(found)
    shortened = [names for names in (ours, theirs) if names[-1:] == ["others"]]
    if shortened:
        length = min(len(names) - 1 for names in shortened)
        ours, theirs = ours[:length], theirs[:length]
    return len(ours) == len(theirs) and all(map(_same_person, ours, theirs))


def _reconcile(held: dict, entry: dict, document: Document, overwrite: bool) -> Reconciled:
    """Bring an entry of the file up to what was read, in place.

    ``overwrite`` is the caller's explicit wish to take the document's values
    where they differ. Even then a field that could not be read keeps what
    the file has.
    """
    result = Reconciled("exists", held["ID"], held, before=dict(held))
    for name in FACTS:
        found = entry.get(name, "")
        if not found:
            continue
        ours = _held(held, name)
        if not ours:
            held[name] = found
            result.filled.append(name)
        elif same_value(name, ours, found) or document.facts[name].stand_in:
            continue
        elif overwrite:
            held[name] = found
            result.replaced.append(name)
        else:
            result.conflicts.append(name)
    if entry.get("eprint") and not entry_arxiv_id(held):
        held["eprint"], held["archiveprefix"] = entry["eprint"], entry["archiveprefix"]
        result.filled.append("eprint")
    for name in _IDENTITY:
        # howpublished exists to print the address under old styles; an entry
        # with a venue of its own prints that instead.
        if name == "howpublished" and (
            _held(held, "url") or _held(held, "journal") or _held(held, "booktitle")
        ):
            continue
        if name == "institution" and held.get("ENTRYTYPE") not in {"techreport", "report"}:
            continue
        if entry.get(name) and not _held(held, name):
            held[name] = entry[name]
            result.filled.append(name)
    if overwrite:
        result.action = "replaced"
    elif result.filled:
        result.action = "filled"
    return result


def add_document(
    path: Path,
    entry: dict,
    document: Document,
    asked: str,
    replace: bool = False,
    replace_key: str = "",
) -> Reconciled:
    """Write a document's entry into the file, or bring the entry that cites
    it already up to date. ``asked`` is the address the user gave, which may
    differ from the one the page answered at."""
    db = load_bib_file(path)
    entries = db.entries if db else []
    addresses = [document.url, asked]
    if replace_key:
        held = next((e for e in entries if e.get("ID") == replace_key), None)
        same = held is not None and (
            find_document([held], addresses, entry) is not None
            or titles_similar(held.get("title", ""), entry.get("title", ""))
        )
        # The user pointed this key at another document: nothing of the old
        # one may stay behind.
        held = held if same else None
    else:
        held = find_document(entries, addresses, entry)
    if held is None:
        action, key = upsert_entry(
            path, entry, replace=replace, replace_key=replace_key, match=False
        )
        return Reconciled(action, key, {**entry, "ID": key})
    result = _reconcile(held, entry, document, overwrite=replace or bool(replace_key))
    if result.filled or result.replaced:
        _write_db(path, db)
    return result


def entry_for_address(path: Path, address: str) -> dict | None:
    """The entry that cites an address which cannot be read now."""
    db = load_bib_file(path)
    return find_document(db.entries, [address], {}) if db else None
