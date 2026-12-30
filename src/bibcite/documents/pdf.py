"""Reading a PDF's description of itself: its first page, its properties and
the citation it prints for itself."""

from __future__ import annotations

import io
import logging
import re
import time
from dataclasses import dataclass, field

from .dates import find_dates, year_of
from .evidence import Document, Found
from .names import (
    bibtex_authors,
    bibtex_name,
    braced,
    clean_name,
    is_organization,
    is_person,
    names_host,
    plain_key,
    split_people,
)
from .owncite import arxiv_ids, citation_arxiv_id, find_bibtex, own_citation

FIRST_PAGE = "first page of the PDF"
PROPERTIES = "PDF properties"
# Reading the text of a long report takes about a second per hundred pages; a
# file full of drawings can take far longer.
READING_SECONDS = 10.0

_STAMP = re.compile(r"arXiv:(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
_FILE_NAME = re.compile(
    r"\.(?:docx?|tex|dvi|pdf|indd|pages|pptx?|rtf)$|^(?:microsoft word|untitled|title|"
    r"document\d*|template|scan|img)\b|^\S*\d\S*$",
    re.I,
)
_SEPARATE = re.compile(r"\s*[·•|]\s*")
_PUBLISHED_LINE = re.compile(
    r"^(?:\d+\s*)?(?:Proceedings of|Published (?:as|in|at|by)|\d+(?:st|nd|rd|th) (?:\w+ ){0,4}(?:Conference|Workshop|"
    r"Symposium)|Copyright|©).{0,140}?\b((?:19|20)\d{2})\b",
    re.I,
)
_WEBSITE = re.compile(
    r"\b(?:website|project (?:page|website|site)|homepage|blog)\s*[:：]\s*(https?://[^\s,;]+)", re.I
)
# What kind of document it is, which templates print where an author would
# stand and write into the file's properties: "MirroS Technical Report".
_DOCUMENT_LABEL = re.compile(
    r"\b(?:report|preprint|white\s?paper|working paper|system card|model card)\b", re.I
)
_BODY_STARTS = re.compile(r"^(?:\d+\.?\s+)?(?:abstract|summary|introduction|contents|keywords)\b", re.I)


# Old PDFs name no letters for the joined forms of "fi" and its like, and the
# text comes out with the font's own code for them (8r and OT1 encodings).
_JOINED = str.maketrans({"\x02": "fi", "\x03": "fl", "\x0e": "ffi", "\x0f": "ffl"})
_UNREADABLE = re.compile(r"[\x00-\x08\x0e-\x1f\ufffd]")


class UnreadablePdf(Exception):
    """The file is no PDF this reader can open."""


@dataclass
class _Line:
    """Upright text on one height, in the order the file draws it."""

    y: float
    size: float
    font: str
    parts: list[tuple[str, float]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join("".join(text for text, _ in self.parts).translate(_JOINED).split())


def _drawn_lines(page) -> tuple[list[_Line], str]:
    """(upright lines, text printed sideways).

    File order is kept because figures carry coordinates of their own, which
    would sort their labels into the title.
    """
    lines: list[_Line] = []
    sideways: list[str] = []

    def visit(text, cm, tm, font, size):
        if not text.strip():
            return
        across = tm[0] * cm[0] + tm[1] * cm[2]
        turned = tm[0] * cm[1] + tm[1] * cm[3]
        if abs(turned) > abs(across):
            sideways.append(text)
            return
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        height = abs(size * (tm[2] * cm[1] + tm[3] * cm[3]))
        name = str((font or {}).get("/BaseFont", ""))
        last = lines[-1] if lines else None
        if last and abs(last.y - y) <= 0.5 * max(last.size, height):
            last.parts.append((text, height))
            if height > last.size:
                last.y, last.size, last.font = y, height, name
        else:
            lines.append(_Line(y, height, name, [(text, height)]))

    page.extract_text(visitor_text=visit)
    return lines, " ".join(sideways)


def _rows(page) -> list[list[str]]:
    """The page as printed, each row cut where it leaves a wide space, which
    is how an author line separates its names."""
    try:
        text = page.extract_text(
            extraction_mode="layout", layout_mode_strip_rotated=True
        )
    except Exception:
        return []
    text = text.translate(_JOINED)
    return [re.split(r"\s{2,}", row.strip()) for row in text.splitlines() if row.strip()]


def _shown_title(lines: list[_Line]) -> str:
    """The title: the first text on the page in clearly larger letters."""
    body = next((i for i, ln in enumerate(lines) if _BODY_STARTS.match(ln.text)), len(lines))
    top = [ln for ln in lines[: body or len(lines)][:40] if sum(map(str.isalpha, ln.text)) >= 4]
    if not top or len(lines) < 2:
        return ""
    weights: dict[float, int] = {}
    for line in lines:
        weights[round(line.size, 1)] = weights.get(round(line.size, 1), 0) + len(line.text)
    usual = max(weights, key=weights.__getitem__)
    largest = max(line.size for line in top)
    if largest < 1.15 * usual:
        return ""
    first = next(i for i, line in enumerate(top) if line.size >= largest - 0.3)
    parts = []
    for line in top[first:]:
        if line.size < largest - 0.6:
            break
        parts.append(line)
    title = re.sub(r"(?<=\w)-\s(?=[a-z])", "", " ".join(line.text for line in parts))
    # Small capitals are drawn as large and small letters: "A N I MAGE IS
    # W ORTH". The words cannot be put back together reliably.
    if len(re.findall(r"\b[A-Z] [A-Z]{2,}", title)) >= 2 or _UNREADABLE.search(title):
        return ""
    return title


def _header(rows: list[list[str]], title: str) -> list[list[str]]:
    """Rows between the title and the text: authors, affiliations, a date."""
    key = plain_key(title)
    inside = [i for i, row in enumerate(rows[:30]) if 4 <= len(plain_key("".join(row))) and plain_key("".join(row)) in key]
    if not inside:
        return []
    header = []
    for row in rows[inside[-1] + 1 :][:40]:
        text = " ".join(row)
        if _BODY_STARTS.match(text) or _is_prose(row):
            break
        header.append(row)
    return header


def _people(cell: str) -> list[str]:
    names = split_people(cell)
    return names if names and all(is_person(n) for n in names) else []


def _people_under_title(header: list[list[str]], lines: list[_Line]) -> list[str]:
    """The author list, or nothing when it cannot be told apart from what is
    printed around it: half a list is worse than none."""

    def style(cell: str) -> tuple[float, str]:
        name = plain_key((_people(cell) or [clean_name(cell)])[0])
        for line in lines[:80]:
            if name and name in plain_key(line.text):
                return round(line.size, 1), line.font
        return 0.0, ""

    first = next((i for i, row in enumerate(header[:3]) if all(map(_people, row))), None)
    if first is None:
        return []
    look = style(header[first][0])
    names: list[str] = []
    affiliations = 0
    for row in header[first:]:
        for cell in row:
            if style(cell) != look:
                continue
            people = _people(cell)
            if people:
                if affiliations:
                    return []
                names += people
            elif _is_unsplit_list(cell):
                return []
            else:
                affiliations += 1
    return names if len(set(names)) == len(names) else []


def _is_unsplit_list(cell: str) -> bool:
    """Several names with nothing between them but single spaces."""
    words = clean_name(cell).split()
    return (
        len(words) >= 4
        and all(w[:1].isupper() for w in words)
        and not is_organization(cell)
        and not re.search(r"[\d@{]", cell)
    )


def _is_prose(row: list[str]) -> bool:
    words = " ".join(row).split()
    small = sum(w[:1].islower() for w in words)
    return any(len(w) > 30 and "@" not in w for w in words) or (
        len(words) >= 6 and small * 2 > len(words)
    )


def _properties(reader) -> dict[str, str]:
    try:
        info = reader.metadata or {}
        return {
            key: " ".join(str(info.get(f"/{key}") or "").split())
            for key in ("Title", "Author", "CreationDate")
        }
    except Exception:
        return {}


def _all_text(reader, first: str, deadline: float) -> tuple[str, int]:
    texts, count = [first], 1
    for page in list(reader.pages)[1:]:
        if time.monotonic() > deadline:
            break
        try:
            texts.append(page.extract_text())
        except Exception:
            texts.append("")
        count += 1
    return "\n".join(texts), count


def _read_author(
    document: Document, stated: str, header: list[list[str]], lines: list[_Line], on_page: str
) -> Found | None:
    place = f"{FIRST_PAGE}, under the title"
    names = _people_under_title(header, lines)
    if names:
        shown = " ".join(" ".join(row) for row in header[:2])
        return Found(" and ".join(names), place, document.url, quote=shown[:160])
    people = split_people(stated)
    # Office programs fill in whoever owns the computer, so a person counts
    # only when the first page names them too.
    label = _DOCUMENT_LABEL.search(stated)
    if people and not label and (
        is_organization(stated) or all(plain_key(p) in on_page for p in people)
    ):
        if len(people) == 1 or all(is_person(p) or is_organization(p) for p in people):
            return Found(
                " and ".join(bibtex_name(p) for p in people), PROPERTIES, document.url, quote=stated
            )
    under = [" ".join(row) for row in header[:3]]
    if under:
        only = clean_name(under[0])
        if (
            len(only) <= 60
            and not find_dates(only)
            and not re.search(r"[,@]", only)
            and not _DOCUMENT_LABEL.search(only)
        ):
            if is_organization(only) or names_host(only, document.url):
                return Found(braced(only), place, document.url, quote=only)
    for text in under:
        document.clue("author", f"under the title: “{text[:160]}”")
    if stated:
        why = "which names a kind of document" if label else "who is not on the first page"
        document.clue("author", f"PDF properties name “{stated}”, {why}")
    return None


def _read_year(document: Document, rows: list[list[str]], arxiv: str) -> Found | None:
    texts = [" ".join(row) for row in rows]
    cells = [cell for row in rows for cell in row]
    for text in cells + texts:
        # "Date: December 2026 · Blog: https://..." is several lines set as one.
        for part, found in ((p, d) for p in _SEPARATE.split(text) for d in find_dates(p)):
            rest = (part[: found.start] + part[found.end :]).strip(" .,;:()|·")
            # "Last updated · May 2024" says in one part what the next one is.
            if found.month and len(rest) <= 12 and not re.search(r"updated|revised|access", text, re.I):
                return Found(
                    str(found.year), f"{FIRST_PAGE}, a line of its own", document.url,
                    quote=found.text,
                )
    for text in texts:
        m = _PUBLISHED_LINE.search(text)
        if m and not re.search(r"submitted|under review|preprint", text, re.I):
            return Found(
                m.group(1), f"{FIRST_PAGE}, its publication line", document.url, quote=text[:160]
            )
    if arxiv:
        # An arXiv id opens with the year and month of the first version.
        return Found("20" + arxiv[:2], "arXiv stamp on the first page", document.url, quote=arxiv)
    return None


def read_pdf(url: str, data: bytes) -> Document:
    from pypdf import PdfReader

    # Damaged fonts are common and harmless here; pypdf reports each one.
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    deadline = time.monotonic() + READING_SECONDS
    document = Document(url=url, kind="PDF")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        pages = len(reader.pages)
        lines, sideways = _drawn_lines(reader.pages[0])
    except Exception as e:
        raise UnreadablePdf(f"{type(e).__name__}: {e}") from e

    stated = _properties(reader)
    first = "\n".join(line.text for line in lines)
    on_page = plain_key(first)
    rows = _rows(reader.pages[0])
    text, read = _all_text(reader, first, deadline)

    shown = _shown_title(lines)
    title = stated.get("Title", "")
    if title and not _FILE_NAME.search(title) and (
        plain_key(title) in on_page or (not on_page and len(title.split()) >= 3)
    ):
        document.fill("title", Found(title, PROPERTIES, url))
    elif shown:
        document.fill("title", Found(shown, f"{FIRST_PAGE}, its largest text", url))
    elif title:
        document.clue("title", f"PDF properties say “{title}”")

    stamp = _STAMP.search(sideways) or _STAMP.search(first[:200])
    arxiv = stamp.group(1) if stamp else ""
    own, _ = own_citation(find_bibtex(text), [t for t in (document.value("title"), shown) if t], url)
    printed = f"BibTeX printed in the PDF ({read} of {pages} pages read)"
    if own:
        if own.get("author"):
            document.fill("author", Found(bibtex_authors(own["author"]), printed, url))
        when = own.get("year", "") or own.get("date", "")
        if year_of(when):
            document.fill("year", Found(year_of(when), printed, url, quote=when))
        if own["ENTRYTYPE"] in {"techreport", "report"} and own.get("institution"):
            document.entry_type = "techreport"
            document.extras["institution"] = Found(own["institution"], printed, url)
        arxiv = arxiv or citation_arxiv_id(own)
    header = _header(rows, shown or document.value("title"))
    if "author" in document.missing:
        document.fill("author", _read_author(document, stated.get("Author", ""), header, lines, on_page))
    if "year" in document.missing:
        document.fill("year", _read_year(document, rows, arxiv))
    if arxiv:
        document.extras["eprint"] = Found(arxiv, "arXiv id in the PDF", url)

    website = _WEBSITE.search(first)
    document.website = website.group(1).rstrip(".)") if website else ""
    document.cited_arxiv = [i for i in arxiv_ids(text) if i != arxiv]
    made = re.match(r"D:(\d{4})(\d{2})?", stated.get("CreationDate", ""))
    no_text = "the page is a picture without text" if not on_page else "not there"
    for name in document.missing:
        document.note((name,), FIRST_PAGE, no_text, url)
        document.note((name,), printed, "gives none" if own else "not there", url)
        document.note((name,), PROPERTIES, "not there" if name != "year" else "no publication date", url)
    if "year" in document.missing:
        if made:
            document.clue(
                "year",
                f"the file was made in {'-'.join(filter(None, made.groups()))}; files are often made again "
                "after publication",
            )
        mentioned = sorted((d.year, d.month, d.text) for d in find_dates(text) if d.month)
        if mentioned:
            document.clue("year", f"the latest date its text mentions is {' '.join(mentioned[-1][2].split())}")
    return document
