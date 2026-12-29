"""The citation a document prints for itself."""

import re
from datetime import date

from ..bibfile import entry_arxiv_id
from .names import plain_key

_TYPES = (
    "article|misc|online|techreport|report|inproceedings|conference|book|manual|"
    "unpublished|phdthesis|mastersthesis|software|electronic|www|preprint|blog"
)
_ENTRY = re.compile(rf"@\s*({_TYPES})\s*\{{", re.I)
_FIELD = re.compile(r"([A-Za-z][\w-]*)\s*=\s*")
_LONGEST_ENTRY = 30_000


def _closing(text: str, start: int, limit: int) -> int:
    """Index of the brace that closes the one at ``start``, or -1."""
    depth = 0
    for i in range(start, min(len(text), limit)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _fields(body: str) -> dict[str, str]:
    """Fields of one entry, read leniently: a printed citation loses commas
    and gains line breaks that a strict parser rejects."""
    fields: dict[str, str] = {}
    pos = 0
    while m := _FIELD.search(body, pos):
        start = m.end()
        if body[start : start + 1] == "{":
            end = _closing(body, start, len(body))
            if end < 0:
                break
            value, pos = body[start + 1 : end], end + 1
        elif body[start : start + 1] == '"':
            end = body.find('"', start + 1)
            if end < 0:
                break
            value, pos = body[start + 1 : end], end + 1
        else:
            bare = re.match(r"[^,\n}]*", body[start:])
            value, pos = bare.group(0), start + bare.end()
        fields.setdefault(m.group(1).lower(), " ".join(value.split()))
    return fields


def find_bibtex(text: str) -> list[dict[str, str]]:
    """Every BibTeX entry printed in a text."""
    entries = []
    pos = 0
    while m := _ENTRY.search(text, pos):
        opening = m.end() - 1
        end = _closing(text, opening, opening + _LONGEST_ENTRY)
        if end < 0:
            pos = m.end()
            continue
        fields = _fields(text[opening + 1 : end])
        if fields:
            fields["ENTRYTYPE"] = m.group(1).lower()
            entries.append(fields)
        pos = end + 1
    return entries


def address_key(url: str) -> str:
    """One page has many spellings of its address: with and without www, a
    final slash, an anchor or a campaign tag."""
    url = re.sub(r"^\\url\{(.*)\}$", r"\1", url.strip())
    m = re.match(r"^(?:https?:)?//(?:www\.)?([^/?#]+)([^?#]*)(\?[^#]*)?", url, re.I)
    if not m:
        return ""
    host, path, query = m.group(1).lower(), m.group(2), m.group(3) or ""
    kept = [
        p
        for p in query.lstrip("?").split("&")
        if p and not re.match(r"(?:utm_\w+|ref|fbclid|gclid)=", p)
    ]
    path = re.sub(r"/index\.html?$", "/", path)
    return host + path.rstrip("/") + ("?" + "&".join(kept) if kept else "")


def same_title(a: str, b: str) -> bool:
    return bool(plain_key(a)) and plain_key(a) == plain_key(b)


def _title_head(title: str) -> str:
    return title.split(":", 1)[0] if ":" in title else ""


def companion_title(a: str, b: str) -> bool:
    """ "Plato's Key" and "Plato's Key: The Shared Geometry of ...": a post and
    the paper it introduces, two works under one name."""
    return same_title(_title_head(a), b) or same_title(a, _title_head(b))


def own_citation(
    entries: list[dict[str, str]], titles: list[str], url: str
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """(citation of this document, citation of its companion work)."""
    here = address_key(url)
    for entry in entries:
        title = entry.get("title", "")
        address = entry.get("url", "") or entry.get("howpublished", "")
        if any(same_title(title, t) for t in titles) or (
            here and address_key(address) == here
        ):
            return entry, None
    for entry in entries:
        if any(companion_title(entry.get("title", ""), t) for t in titles if t):
            return None, entry
    return None, None


def citation_arxiv_id(entry: dict[str, str]) -> str:
    found = entry_arxiv_id(entry)
    if found:
        return found
    m = re.fullmatch(r"abs/(\d{4}\.\d{4,5})(?:v\d+)?", entry.get("volume", "").strip())
    return m.group(1) if m else ""


def arxiv_ids(text: str) -> list[str]:
    """arXiv ids a text cites, oldest first."""
    found = re.findall(
        r"arxiv(?:\.org/(?:abs|pdf|html)/|\s*:\s*)(\d{2}(?:0[1-9]|1[0-2])\.\d{4,5})(?!\d)",
        text,
        re.I,
    )
    now = date.today().strftime("%y%m")
    return sorted({i for i in found if "0704" <= i[:4] <= now})
