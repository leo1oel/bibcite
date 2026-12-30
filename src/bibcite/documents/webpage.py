"""Reading a web page's description of itself.

Blogs, documentation and standards pages are in no academic index, so the page
is the only source. It may describe itself in several places that disagree;
each reader below returns what one place says, and ``read_web_page`` ranks
them: a citation the page prints for itself and scholarly tags first, then
structured metadata, then the words around the title.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import unquote, urljoin, urlsplit

from .dates import find_dates, year_in_path, year_of
from .evidence import INFERRED, Document, Found, Link
from .htmltree import Block, Node, blocks, parse_html
from .names import (
    bibtex_authors,
    bibtex_name,
    braced,
    clean_name,
    is_organization,
    is_person,
    is_site_person,
    names_host,
    people_in_byline,
    plain_key,
    site_owner,
    split_people,
    starts_as_byline,
)
from .owncite import (
    address_key,
    arxiv_ids,
    citation_arxiv_id,
    find_bibtex,
    own_citation,
    same_title,
)

METADATA = "page metadata (meta tags, JSON-LD, front matter)"
OWN_CITATION = "the page's own BibTeX"
AROUND_TITLE = "text around the title"

_ARTICLE_TYPES = re.compile(r"article|posting|report|webpage|episode|creativework|paper", re.I)
_ASIDE = frozenset({"nav", "footer", "aside"})
_SEPARATOR = re.compile(r"\s+(?:[|·•»–—-]|--+)\s+|\s*[|»]\s*|\s*::\s*")
_CALL = re.compile(
    r"\s*(?:try|get|read|learn|sign|log|download|watch|listen|view|join|start|visit|contact|"
    r"explore|share|follow|subscribe|open|discover|request|book)\s",
    re.I,
)
_STALE = re.compile(r"(?:updated|modified|edited|revised|accessed|更新)\W*(?:on|at|于)?\W*$", re.I)


@dataclass
class _Page:
    root: Node
    url: str
    metas: list[tuple[str, str]]
    records: list[dict]
    blocks: list[Block]
    titles: list[str] = field(default_factory=list)
    site: str = ""

    def meta(self, *names: str) -> tuple[str, str]:
        """(name, content) of the first tag present, in order of ``names``."""
        for name in names:
            for key, content in self.metas:
                if key == name:
                    return name, content
        return "", ""

    def meta_all(self, name: str) -> list[str]:
        return [content for key, content in self.metas if key == name]


def _metas(root: Node) -> list[tuple[str, str]]:
    found = []
    for node in root.find_all("meta"):
        name = (node.get("name") or node.get("property") or node.get("itemprop")).lower()
        content = " ".join(node.get("content").split())
        if name and content:
            found.append((name, content))
    return found


def _records(root: Node) -> list[dict]:
    """JSON-LD nodes and article front matter, the page's own node first."""
    found: list[dict] = []
    for node in root.find_all("script"):
        if "json" not in node.get("type").lower():
            continue
        try:
            data = json.loads(node.raw_text())
        except (ValueError, RecursionError):
            continue
        pending = data if isinstance(data, list) else [data]
        for item in pending:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            found.extend(g for g in graph if isinstance(g, dict)) if isinstance(
                graph, list
            ) else found.append(item)
            main = item.get("mainEntity")
            if isinstance(main, dict):
                found.append(main)
    return found


def _types(record: dict) -> str:
    kind = record.get("@type", "")
    return " ".join(map(str, kind)) if isinstance(kind, list) else str(kind)


def _is_front_matter(record: dict) -> bool:
    return isinstance(record.get("authors"), list) and "title" in record


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _own_records(page: _Page) -> list[dict]:
    """Records about this page rather than about a post it links to."""
    here = address_key(page.url)

    def about_this(record: dict) -> bool:
        if _is_front_matter(record):
            return True
        if not _ARTICLE_TYPES.search(_types(record)):
            return False
        addresses = [record.get("url"), record.get("@id"), record.get("mainEntityOfPage")]
        addresses = [a.get("@id") if isinstance(a, dict) else a for a in addresses]
        named = [address_key(a) for a in addresses if isinstance(a, str) and a]
        titles = [_text(record.get("headline")), _text(record.get("name"))]
        return (
            here in named
            or any(same_title(title, t) for title in titles for t in page.titles)
            or not any(named)
        )

    own = [r for r in page.records if about_this(r)]
    # A WebPage node describes the page in general; an article node next to it
    # describes the text.
    return sorted(own, key=lambda r: "webpage" in _types(r).lower())


# --- title -----------------------------------------------------------------


_SECTION_NAMES = frozenset({"blog", "home", "news", "research", "articles", "posts", "writing"})


def _strip_site(title: str, page: _Page, headings: list[str], loose: bool) -> tuple[str, str]:
    """(title without the site name a template added, that name)."""
    rest, extra = _strip_once(title, page, headings, loose)
    # "Post | Blog | Company" wraps the title twice.
    again, inner = _strip_once(rest, page, headings, False) if extra else (rest, "")
    if inner and extra.lower() in _SECTION_NAMES:
        extra = inner
    return again, "" if extra.lower() in _SECTION_NAMES else extra


def _strip_once(title: str, page: _Page, headings: list[str], loose: bool) -> tuple[str, str]:
    cuts = list(_SEPARATOR.finditer(title))
    if not cuts:
        return title, ""
    names = [page.site, *page.meta_all("author"), *page.meta_all("application-name")]
    for cut, head_first in ((cuts[-1], True), (cuts[0], False)):
        left, right = title[: cut.start()].strip(), title[cut.end() :].strip()
        rest, extra = (left, right) if head_first else (right, left)
        if not rest or not extra:
            continue
        known = any(same_title(extra, n) for n in names if n) or names_host(extra, page.url)
        if known or any(same_title(rest, h) for h in headings):
            return rest, extra
    cut = cuts[-1]
    rest, extra = title[: cut.start()].strip(), title[cut.end() :].strip()
    if loose and rest and len(extra) <= 40 and not any(same_title(title, h) for h in headings):
        return rest, extra
    return title, ""


def _headings(page: _Page) -> list[str]:
    return [
        text
        for node in page.root.find_all("h1")
        if not any(a.tag in _ASIDE for a in node.ancestors()) and (text := node.text())
    ]


def _record_title(record: dict, shown: list[str]) -> str:
    """The title a record gives, if the page shows it too. Some sites put the
    article's one-line description in ``headline``."""
    if _is_front_matter(record):
        return _text(record.get("title"))
    if not _ARTICLE_TYPES.search(_types(record)):
        return ""
    keys = [plain_key(s) for s in shown if s]
    for name in ("headline", "name"):
        title = _text(record.get(name))
        key = plain_key(title.rstrip("….. "))
        if key and any(key in k for k in keys):
            return title
    return ""


def _draws_no_text(page: _Page) -> bool:
    """A page whose words only appear once a browser has run its scripts."""
    if not any(page.root.find_all("script")):
        return False
    shown = 0
    for block in page.blocks:
        if any(n.tag in {"head", "title"} for n in [block.node, *block.node.ancestors()]):
            continue
        shown += len(block.text)
        # Stopping early matters: on a page of unclosed elements each block is
        # deeper than the last.
        if shown >= 100:
            return False
    return True


def _read_title(page: _Page) -> Found | None:
    headings = _headings(page)
    head = next(
        (
            n
            for n in page.root.find_all("title")
            if not any(a.tag == "svg" for a in n.ancestors())
        ),
        None,
    )
    tag = " ".join(head.raw_text().split()) if head else ""
    shown = [tag, *headings, page.meta("og:title")[1], page.meta("twitter:title")[1]]
    record_titles = [_record_title(r, shown) for r in page.records]
    candidates: list[tuple[str, str, bool]] = []
    name, content = page.meta("citation_title", "dc.title", "dcterms.title")
    if content:
        candidates.append((content, f"{name} meta tag", False))
    candidates += [(t, "article record (JSON-LD or front matter)", False) for t in record_titles]
    name, content = page.meta("og:title", "twitter:title")
    if content:
        candidates.append((content, f"{name} meta tag", False))
    if tag:
        candidates.append((tag, "<title> tag", True))
    candidates += [(h, "main heading", False) for h in headings]
    for text, source, loose in candidates:
        if not text:
            continue
        # Some generators cut the headline of their JSON-LD to a fixed length.
        longer = [
            t
            for t, _, _ in candidates
            if len(t) > len(text) + 3 and plain_key(t).startswith(plain_key(text))
        ]
        if text.endswith(("…", "...")) and longer:
            continue
        title, _ = _strip_site(text, page, headings, loose)
        for other, _, _ in candidates if not page.site else ():
            rest, extra = _strip_site(other, page, [*headings, title], False)
            if extra and (names_host(extra, page.url) or same_title(rest, title)):
                page.site = extra
                break
        return Found(title, source, page.url)
    return None


# --- site ------------------------------------------------------------------


def _read_site(page: _Page) -> str:
    _, name = page.meta("og:site_name")
    if name:
        return name
    for record in page.records:
        publisher = record.get("publisher")
        if isinstance(publisher, dict) and _text(publisher.get("name")):
            return _text(publisher["name"])
    _, name = page.meta("application-name", "apple-mobile-web-app-title")
    if name:
        return name
    root = urljoin(page.url, "/")
    for node in page.root.find_all("a"):
        if node.get("href") and urljoin(page.url, node.get("href")) == root:
            text = node.text()
            if 0 < len(text) <= 40 and names_host(text, page.url):
                return text
    return ""


# --- author ----------------------------------------------------------------


def _people_from_record(value: object) -> tuple[list[str], list[str]]:
    """(people, organizations) of a JSON-LD ``author`` or front matter list."""
    people: list[str] = []
    organizations: list[str] = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            name = item.get("name") or item.get("author") or ""
            names = [_text(n) for n in name] if isinstance(name, list) else [_text(name)]
            kind = _types(item)
        else:
            names, kind = [_text(item)], ""
        for name in names:
            if not name or name.startswith(("http:", "https:", "@")):
                continue
            for part in split_people(name):
                org = "organization" in kind.lower() or (
                    is_organization(part) and not is_person(part)
                )
                (organizations if org else people).append(part)
    return people, organizations


def _declared(page: _Page) -> tuple[frozenset[str], frozenset[str]]:
    """(organizations, people) the page's structured data names as such."""
    organizations: set[str] = set()
    people: set[str] = set()
    pending: list[object] = list(page.records)
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending += item
        if not isinstance(item, dict):
            continue
        pending += item.values()
        kind, name = _types(item).lower(), plain_key(_text(item.get("name")))
        if name and "person" in kind:
            people.add(name)
        elif name and "organization" in kind:
            organizations.add(name)
    # Some blog templates publish a person's own site as an Organization.
    return frozenset(organizations - people), frozenset(people)


def _found_names(names: Iterable[str], source: str, page: _Page, quote: str = "") -> Found | None:
    unique: list[str] = []
    organizations = _declared(page)[0]
    for name in names:
        written = bibtex_name(name, page.site, organizations)
        if name and written not in unique:
            unique.append(written)
    return Found(" and ".join(unique), source, page.url, quote=quote) if unique else None


def _is_author_mark(node: Node) -> bool:
    marks = re.split(r"[\s_-]+", node.classes)
    return any(m in {"author", "authors", "byline", "contributors"} for m in marks)


def _names_under(node: Node) -> list[str]:
    """Names in an element a template marks as holding the authors."""
    items = [n for n in node.find_all("li", "a") if not n.get("href").startswith("mailto:")]
    items = [n for n in items if not any(a in items and a.tag == "li" for a in n.ancestors())]
    names = []
    for item in items or [node]:
        text = " ".join(
            piece
            for piece, owner in _pieces(item)
            if owner.tag != "sup" and not owner.get("href").startswith("mailto:")
        )
        if items:
            name = clean_name(text)
            if is_person(name):
                names.append(name)
        else:
            names += people_in_byline(text)
    return names or people_in_byline(node.text())


def _pieces(node: Node) -> list[tuple[str, Node]]:
    return [piece for block in blocks(node) for piece in block.pieces]


def _is_author_link(node: Node, page: _Page) -> bool:
    """A person's name links to their own page, a topic to a listing here, and
    "Try Muse" or "Read Paper" to a product or a file."""
    target = urljoin(page.url, node.get("href"))
    parts = urlsplit(target)
    if "utm_campaign=" in parts.query or _CALL.match(node.text()):
        return False
    if parts.scheme == "mailto":
        return True
    if parts.hostname != urlsplit(page.url).hostname:
        return parts.scheme in {"http", "https"}
    return bool(re.search(r"/(?:authors?|people|team|users?|members?|about)(?:/|$)|/@", parts.path))


def _heading_index(page: _Page) -> int:
    """Position of the block that shows the page's title, or -1."""
    first = -1
    for i, block in enumerate(page.blocks):
        chain = [block.node, *block.node.ancestors()]
        if any(n.tag in _ASIDE or n.tag == "head" for n in chain):
            continue
        in_h1 = any(n.tag == "h1" for n in chain)
        if any(same_title(block.text, t) for t in page.titles):
            return i
        if in_h1 and first < 0:
            first = i
    return first


def _in_aside(block: Block) -> bool:
    return any(n.tag in _ASIDE for n in [block.node, *block.node.ancestors()])


def _around_title(page: _Page, below: int = 14) -> list[tuple[int, Block]]:
    """The short lines a template puts above and below the title: a date, a
    byline, tags. Body text ends the search."""
    here = _heading_index(page)
    if here < 0:
        return []
    zone: list[tuple[int, Block]] = []
    for step, reach in ((1, below), (-1, 3)):
        paragraphs = 0
        for distance in range(1, reach + 1):
            i = here + step * distance
            if not 0 <= i < len(page.blocks):
                break
            block = page.blocks[i]
            if any(n.tag == "head" for n in block.node.ancestors()) or _in_aside(block):
                continue
            paragraphs += len(block.text) > 240
            if paragraphs > 1:
                break
            zone.append((distance, block))
    return sorted(zone, key=lambda pair: pair[0])


def _visible_byline(page: _Page) -> Found | None:
    zone = _around_title(page)
    near = {id(n) for _, b in zone for _, owner in b.pieces for n in [owner, *owner.ancestors()]}
    marked = [
        n
        for n in page.root.walk()
        if _is_author_mark(n) and not any(a.tag in _ASIDE for a in n.ancestors())
    ]
    # Outside the title's surroundings an author mark may belong to a comment
    # or to a teaser of another post, unless it is the page's only one.
    for node in [n for n in marked if id(n) in near] or marked[:1] * (len(marked) == 1):
        names = _names_under(node)
        if names:
            return _found_names(names, "byline marked as author on the page", page, node.text()[:160])
    # "By Ada Lovelace" says what it is, so it may stand below a table of
    # contents or a list of topics, where other names would be guesses.
    for _, block in _around_title(page, below=30):
        if len(block.text) <= 200 and starts_as_byline(block.text):
            names = people_in_byline(block.text)
            if names:
                return _found_names(names, "byline next to the title", page, block.text[:160])
    for distance, block in zone:
        linked = [
            (clean_name(node.text()), node)
            for node in dict.fromkeys(owner for _, owner in block.pieces if owner.tag == "a")
        ]
        people = [name for name, node in linked if is_person(name) and _is_author_link(node, page)]
        listed = people_in_byline(block.text)
        if distance <= 3 and people and len(people) * 2 >= len(linked) and listed:
            names = listed if set(people) <= set(listed) else people
            return _found_names(names, "names linked next to the title", page, block.text[:160])
    return None


def _read_author(page: _Page, own: dict | None, companion: dict | None) -> Found | None:
    tags = [n for t in page.meta_all("citation_author") for n in _highwire_names(t)]
    if tags:
        return _found_names(tags, "citation_author meta tags", page)
    if own and own.get("author"):
        written = bibtex_authors(own["author"], page.site, _declared(page)[0])
        return Found(written, OWN_CITATION, page.url)
    organizations: list[tuple[list[str], str]] = []
    for record in _own_records(page):
        front = _is_front_matter(record)
        source = "article front matter" if front else "JSON-LD article record"
        people, orgs = _people_from_record(record.get("authors" if front else "author"))
        if people:
            return _found_names(people, source, page)
        if orgs:
            organizations.append((orgs, source))
    for name in ("dc.creator", "author", "article:author", "parsely-author", "sailthru.author"):
        values = [
            v for v in page.meta_all(name) if not re.match(r"https?://|@|www\.", v, re.I)
        ]
        names = [n for v in values for n in split_people(v)]
        people = [n for n in names if not is_organization(n, page.site)]
        if people:
            return _found_names(names, f"{name} meta tag", page)
        if names:
            organizations.append((names, f"{name} meta tag"))
    byline = _visible_byline(page)
    if byline:
        return byline
    if companion and companion.get("author"):
        return Found(
            bibtex_authors(companion["author"], page.site, _declared(page)[0]),
            "BibTeX on the page for the paper of the same name",
            page.url,
        )
    if organizations:
        names, source = organizations[0]
        return _found_names([braced(n) for n in names], source, page)
    return None


def _highwire_names(value: str) -> list[str]:
    """One tag holds one person, whose name may be written last name first."""
    if value.count(",") == 1 and ";" not in value and " and " not in value:
        last, first = (p.strip() for p in value.split(","))
        if not (is_person(last) and is_person(first)):
            return [f"{last}, {first}"]
    return split_people(value)


# --- date ------------------------------------------------------------------


def _date_near_title(page: _Page) -> Found | None:
    around = [block for _, block in _around_title(page)]
    place = "date shown next to the title"
    if _heading_index(page) < 0:
        # The title may be a picture; then a date that opens the text counts.
        around = [
            b
            for b in page.blocks
            if not _in_aside(b) and not any(n.tag == "head" for n in b.node.ancestors())
        ][:4]
        place = "date that opens the text"
    for block in around:
        # A linked date is the date of what it links to.
        text = "".join(
            piece if not _links_elsewhere(owner, page) else " " for piece, owner in block.pieces
        )
        text = Block(block.node, [(text, block.node)]).text
        for found in find_dates(text[:300]):
            before = text[: found.start]
            if place.startswith("date that opens") and before.strip():
                break
            if found.month and not _STALE.search(before) and len(before) <= 120:
                return Found(str(found.year), place, page.url, quote=found.text)
    return None


def _links_elsewhere(node: Node, page: _Page) -> bool:
    for n in [node, *node.ancestors()]:
        if n.tag == "a" and n.get("href"):
            return address_key(urljoin(page.url, n.get("href"))) != address_key(page.url)
    return False


def _only_time_element(page: _Page) -> Found | None:
    dated = {}
    for node in page.root.find_all("time"):
        if any(a.tag in _ASIDE for a in node.ancestors()) or _links_elsewhere(node, page):
            continue
        year = year_of(node.get("datetime") or node.text())
        if year:
            dated[node.get("datetime") or node.text()] = year
    if len(dated) == 1:
        text, year = dated.popitem()
        return Found(year, "the page's only <time> element", page.url, quote=text)
    return None


def _arxiv_copy_year(page: _Page) -> Found | None:
    """A copy of an arXiv record, such as alphaXiv's, dates itself by the
    latest version; the work is from the year of its first, which opens the id."""
    _, stated = page.meta("citation_arxiv_id")
    m = re.fullmatch(r"(\d{2})(?:0[1-9]|1[0-2])\.\d{4,5}", re.sub(r"v\d+$", "", stated))
    if not m or m.group(0) not in urlsplit(page.url).path:
        return None
    return Found(
        "20" + m.group(1), "arXiv id in the page's own address", page.url, INFERRED,
        quote=m.group(0),
    )


def _read_year(page: _Page, own: dict | None) -> Found | None:
    copy = _arxiv_copy_year(page)
    if copy:
        return copy
    scholarly = (
        "citation_publication_date",
        "citation_date",
        "citation_online_date",
        "dc.date",
        "dc.date.issued",
        "dcterms.date",
        "dcterms.issued",
        "dcterms.created",
    )
    name, content = page.meta(*scholarly)
    if year_of(content):
        return Found(year_of(content), f"{name} meta tag", page.url, quote=content)
    if own:
        stated = own.get("year", "") or own.get("date", "")
        if year_of(stated):
            return Found(year_of(stated), OWN_CITATION, page.url, quote=stated)
    for record in _own_records(page):
        front = _is_front_matter(record)
        for key in ("published", "date") if front else ("datePublished", "dateCreated"):
            stated = _text(record.get(key))
            if year_of(stated):
                source = "article front matter" if front else f"JSON-LD {key}"
                return Found(year_of(stated), source, page.url, quote=stated)
    name, content = page.meta(
        "article:published_time",
        "og:article:published_time",
        "article:published",
        "datepublished",
        "parsely-pub-date",
        "sailthru.date",
        "publish_date",
        "pubdate",
        "date",
    )
    if year_of(content):
        return Found(year_of(content), f"{name} meta tag", page.url, quote=content)
    for reader in (_date_near_title, _only_time_element):
        found = reader(page)
        if found:
            return found
    path = unquote(urlsplit(page.url).path)
    if year_in_path(path):
        return Found(
            year_in_path(path), "date in the page's own address", page.url, INFERRED, quote=path
        )
    return None


# --- the whole page ----------------------------------------------------------


def _visible_source(root: Node) -> str:
    """The page's words with their own line breaks, for printed BibTeX."""
    return "\n".join(
        "".join(piece for piece, _ in block.pieces) for block in blocks(root)
    )


def read_web_page(url: str, text: str) -> Document:
    root = parse_html(text)
    page = _Page(root, url, _metas(root), _records(root), blocks(root))
    document = Document(url=url)
    page.site = _read_site(page)
    title = _read_title(page)
    if title and title.source == "<title> tag" and _draws_no_text(page):
        # Such a title is the one the site gives every page of the app.
        document.note(
            ("title",),
            "<title> tag",
            f"“{title.value}”, on a page that shows no text without running scripts",
            url,
        )
        title = None
    page.titles = [t for t in [title.value if title else "", *_headings(page)] if t]
    document.fill("title", title)
    printed = _visible_source(root)
    own, companion = own_citation(find_bibtex(printed), page.titles, url)
    document.fill("author", _read_author(page, own, companion))
    document.fill("year", _read_year(page, own))
    document.site = page.site
    document.summaries = [
        value
        for name in ("description", "og:description", "twitter:description")
        for value in page.meta_all(name)
    ]
    _read_extras(document, page, own, companion)

    document.links = [
        Link(urljoin(url, n.get("href")), n.text())
        for n in root.find_all("a")
        if n.get("href") and not n.get("href").startswith(("#", "mailto:", "javascript:"))
    ]
    document.feeds = [
        urljoin(url, n.get("href"))
        for n in root.find_all("link")
        if "alternate" in n.get("rel").lower() and re.search(r"rss|atom", n.get("type"), re.I)
    ]
    document.cited_arxiv = arxiv_ids(" ".join(link.url for link in document.links) + printed)
    for name in document.missing:
        document.note((name,), METADATA, "not there", url)
        document.note((name,), OWN_CITATION, "gives none" if own else "not there", url)
        document.note((name,), AROUND_TITLE, "not there", url)
    if "year" in document.missing:
        document.note(("year",), "the page's address", "no date in it", url)
    if "author" in document.missing:
        for _, block in _around_title(page)[:3]:
            if 0 < len(block.text) <= 160:
                document.clue("author", f"next to the title: “{block.text}”")
        _site_as_author(document, page)
    return document


def _site_as_author(document: Document, page: _Page) -> None:
    """Nobody is named: the site that publishes the page is its corporate
    author. A name guessed from the web address alone is not written."""
    if not page.site:
        return
    owner = site_owner(page.site)
    document.fill(
        "author",
        Found(
            owner if is_site_person(owner, page.site, _declared(page)[1]) else braced(owner),
            "the site's name; the page names no author",
            page.url,
            stand_in=True,
        ),
    )


def _read_extras(
    document: Document, page: _Page, own: dict | None, companion: dict | None
) -> None:
    _, doi = page.meta("citation_doi", "dc.identifier.doi", "prism.doi")
    doi_source = "citation_doi meta tag"
    if not doi and own:
        doi, doi_source = own.get("doi", ""), OWN_CITATION
    m = re.search(r"10\.\d{4,9}/\S+", doi)
    if m and not m.group(0).lower().startswith("10.48550/"):
        document.extras["doi"] = Found(m.group(0), doi_source, page.url)
    _, arxiv = page.meta("citation_arxiv_id")
    if re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", arxiv):
        document.extras["eprint"] = Found(
            re.sub(r"v\d+$", "", arxiv), "citation_arxiv_id meta tag", page.url
        )
    elif own and citation_arxiv_id(own):
        document.extras["eprint"] = Found(citation_arxiv_id(own), OWN_CITATION, page.url)
    elif companion and citation_arxiv_id(companion):
        document.clue(
            "related_paper", f"arXiv:{citation_arxiv_id(companion)} “{companion['title']}”"
        )
