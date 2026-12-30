"""Looking elsewhere for what a document does not say about itself.

Only a public page that says something about this very document counts: the
site's feed, its home page, its announcement of a file. Each place is written
down with what it had, so that whoever reads the result knows what is left to
try. A year may also follow from dated records on both sides of the
publication; it is marked as inferred, and is given only when both sides fall
in the same year.
"""

from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import quote, urljoin, urlsplit

from .. import sources
from ..sources import PageUnreadable, SourceUnavailable
from .dates import find_dates, year_of
from .evidence import ELSEWHERE, INFERRED, Document, Found
from .fetch import LONGEST, Fetched, fetch, is_public_address
from .htmltree import Node, blocks, parse_html
from .names import bibtex_name, is_person, people_in_byline, plain_key
from .owncite import address_key, companion_title, same_title
from .pdf import FIRST_PAGE, PROPERTIES, UnreadablePdf, read_pdf
from .webpage import read_web_page

SECONDS = 18.0
_LONGEST = 16 * 1024 * 1024
_USUAL_FEEDS = ("/feed", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml")
_POSTS = re.compile(r"post|blog|news?\b|article|research|public|paper|page|report", re.I)
_WORK = (
    r"(?:memo|essay|paper|report|note|notes|document|manuscript|letter|talk|lecture|"
    r"white\s?paper|draft|article|thesis|post)"
)
_QUOTED = r"[“\"«‘]([^“”\"«»]{4,200})[”\"»’]"


@dataclass
class _Item:
    """One post in a feed."""

    title: str = ""
    url: str = ""
    date: str = ""
    author: str = ""
    html: str = ""


@dataclass
class _Search:
    document: Document
    deadline: float
    # Dates that bound the publication, as (ISO date, what happened, address).
    not_before: list[tuple[str, str, str]] = field(default_factory=list)
    not_after: list[tuple[str, str, str]] = field(default_factory=list)
    pages: dict[str, Fetched | None] = field(default_factory=dict)

    @property
    def wanted(self) -> tuple[str, ...]:
        return tuple(self.document.missing)

    def note(self, place: str, result: str, url: str = "") -> None:
        self.document.note(self.wanted, place, result, url)

    def get(
        self,
        url: str,
        place: str,
        quiet: bool = False,
        seconds: float = 8.0,
        limit: int = _LONGEST,
    ) -> Fetched | None:
        """A page, or None with the reason noted."""
        if url in self.pages:
            return self.pages[url]
        left = self.deadline - time.monotonic()
        if left <= 0:
            self.note(place, "not looked at: the time for looking elsewhere was used up", url)
            return None
        if not is_public_address(url):
            return None
        self.pages[url] = None
        try:
            self.pages[url] = fetch(url, min(seconds, left), limit, browser_first=False)
        except (PageUnreadable, SourceUnavailable) as e:
            if not quiet:
                self.note(place, f"could not be opened: {e}", url)
        return self.pages[url]

    def fill(self, name: str, value: str, source: str, url: str, words: str) -> None:
        if not value:
            return
        known = self.document.facts.get(name)
        if known and known.stand_in:
            del self.document.facts[name]
        self.document.fill(name, Found(value, source, url, ELSEWHERE, words[:200]))

    def names_document(self, title: str) -> bool:
        """Whether a title is this document's, or announces it by name:
        "Introducing MAI-Thinking-1" for "MAI-Thinking-1: Building a ..."."""
        own = self.document.value("title")
        head = plain_key(own.split(":", 1)[0])
        return bool(own) and (
            same_title(title, own)
            or companion_title(title, own)
            or (len(head) >= 8 and head in plain_key(title))
        )


# --- the record of an arXiv paper --------------------------------------------


def _arxiv_record(search: _Search) -> None:
    """A PDF stamped with an arXiv id is that paper, wherever it is hosted,
    and arXiv's record beats a reading of its first page."""
    document = search.document
    stamp = document.extras.get("eprint")
    if document.kind != "PDF" or not stamp:
        return
    address = f"https://arxiv.org/abs/{stamp.value}"
    place = f"arXiv's record of {stamp.value}"
    try:
        meta = sources._with_deadline(search.deadline, sources.arxiv_metadata, stamp.value)
    except Exception as e:
        search.note(place, f"could not be opened: {type(e).__name__}", address)
        return
    values = {
        "title": meta.title,
        "author": " and ".join(bibtex_name(a) for a in meta.authors),
        "year": meta.year,
    }
    for name, value in values.items():
        read = document.facts.get(name)
        if value and (not read or read.source.startswith((FIRST_PAGE, PROPERTIES, "arXiv"))):
            document.facts[name] = Found(value, place, address, ELSEWHERE)


# --- a paper and the page that presents it ------------------------------------


def _describes(page: Document, paper: Document) -> bool:
    """Whether a page gives the paper's title as its own title or one-line
    description."""
    title = paper.value("title")
    return any(same_title(title, said) for said in (page.value("title"), *page.summaries))


def _take(search: _Search, other: Document, source: str, url: str) -> None:
    """What the other half of one work states and this one does not."""
    for name in search.wanted:
        found = other.facts.get(name)
        if found and not found.stand_in:
            said = f"{source}, “{other.value('title')}”: {found.source}"
            search.fill(name, found.value, said, url, found.quote)


def _named_website(search: _Search) -> None:
    """The page a PDF prints as its website speaks for the file only when it
    links the file and bears its title."""
    document = search.document
    address = document.website
    if not address:
        return
    place = "the website the PDF names"
    fetched = search.get(address, place)
    if fetched is None or fetched.is_pdf:
        return
    page = read_web_page(address, fetched.text)
    linked = any(address_key(link.url) == address_key(document.url) for link in page.links)
    titled = search.names_document(page.value("title")) or _describes(page, document)
    if not linked or not titled:
        search.note(place, "does not present this file", address)
        return
    _take(search, page, place, address)
    if search.wanted:
        search.note(place, f"gives no {' or '.join(search.wanted)}", address)


def _linked_paper(search: _Search) -> None:
    """The paper a page links on its own site, when its title is what the page
    calls itself or it prints the page as its website."""
    document = search.document
    if document.kind != "web page":
        return
    site = address_key(document.url).split("/")[0]
    papers = dict.fromkeys(
        link.url.split("#")[0]
        for link in document.links
        if urlsplit(link.url).path.lower().endswith(".pdf")
        and address_key(link.url).split("/")[0] == site
    )
    place = "the paper the page links"
    for address in list(papers)[:2]:
        fetched = search.get(address, place, seconds=SECONDS, limit=LONGEST)
        if fetched is None or not fetched.is_pdf:
            continue
        try:
            paper = read_pdf(address, fetched.data)
        except UnreadablePdf:
            search.note(place, "could not be read", address)
            continue
        if not (
            _describes(document, paper)
            or address_key(paper.website) == address_key(document.url)
        ):
            search.note(place, "is not shown to be the same work", address)
            continue
        _take(search, paper, place, address)
        if not search.wanted:
            return


# --- the site's feed ---------------------------------------------------------


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _items(data: bytes) -> list[_Item] | None:
    """The posts of an RSS or Atom feed, or None when it is no feed."""
    # An entity declaration can blow up a small file; no feed needs one.
    if b"<!DOCTYPE" in data[:2048] or b"<!ENTITY" in data:
        return None
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    if _local(root.tag) not in {"rss", "feed", "rdf"}:
        return None
    found = []
    for node in root.iter():
        if _local(node.tag) not in {"item", "entry"}:
            continue
        item = _Item()
        for child in node:
            name, text = _local(child.tag), (child.text or "").strip()
            if name == "title":
                item.title = parse_html(text).text() if "<" in text or "&" in text else text
            elif name == "link":
                if child.get("rel", "alternate") == "alternate":
                    item.url = item.url or child.get("href", "") or text
            elif name in {"pubdate", "published", "date"}:
                item.date = item.date or text
            elif name in {"creator", "author"}:
                inner = next((c.text or "" for c in child if _local(c.tag) == "name"), text)
                item.author = item.author or re.sub(r"^\S+@\S+\s*\((.*)\)$", r"\1", inner.strip())
            elif name in {"description", "summary", "encoded", "content"}:
                item.html += "\n<div>" + (text or "".join(child.itertext())) + "</div>"
        found.append(item)
    return found


def _links_to(root: Node, base: str, url: str) -> list[Node]:
    wanted = address_key(url)
    return [
        a
        for a in root.find_all("a")
        if a.get("href") and address_key(urljoin(base, a.get("href"))) == wanted
    ]


def _feed(search: _Search) -> None:
    document = search.document
    home = urljoin(document.url, "/")
    place = "the site's feed"
    advertised = list(document.feeds)
    if not advertised:
        page = search.get(home, "the site's home page")
        if page and not page.is_pdf:
            advertised = read_web_page(home, page.text).feeds
    usual = [urljoin(home, path) for path in _USUAL_FEEDS] if not advertised else []
    for address in advertised[:2] or usual:
        fetched = search.get(address, place, quiet=address in usual)
        items = _items(fetched.data) if fetched else None
        if items is None:
            continue
        for item in items:
            root = parse_html(item.html)
            if address_key(urljoin(address, item.url)) == address_key(document.url):
                _own_post(search, item, address)
                return
            if _links_to(root, item.url or address, document.url):
                _publishing_post(search, item, root)
                return
        search.note(place, f"none of its {len(items)} posts is or links this document", address)
        return
    if usual:
        search.note(place, "the site has none at the usual addresses", home)


def _own_post(search: _Search, item: _Item, feed: str) -> None:
    source = "this post's entry in the site's feed"
    if year_of(item.date):
        search.fill("year", year_of(item.date), source, feed, item.date)
    if is_person(item.author):
        search.fill("author", item.author, source, feed, item.author)
    if item.title:
        search.fill("title", item.title, source, feed, item.title)


def _publishing_post(search: _Search, item: _Item, root: Node) -> None:
    """A post that carries the file. What it says beside the link is about the
    file; its own date and author are the post's."""
    url, file = item.url, search.document.url
    source = f"the post that publishes the file, “{item.title}”"
    shown = blocks(root)
    link = _links_to(root, url, file)[0]
    at = next(
        i
        for i, b in enumerate(shown)
        if any(link is n or link in n.ancestors() for _, n in b.pieces)
    )
    for block in reversed(shown[max(0, at - 4) : at + 1]):
        m = re.search(rf"{_QUOTED}[\s,]*\bby\s+(.+)", block.text)
        people = people_in_byline("by " + m.group(2)) if m else []
        if people:
            search.fill("title", m.group(1).strip(" ,."), source, url, block.text)
            search.fill("author", " and ".join(map(bibtex_name, people)), source, url, block.text)
            break
    for block in [*shown, *blocks(parse_html(item.title))]:
        found = _stated_year(block.text, search.document.value("title"))
        if found:
            search.fill("year", found[0], source, url, found[1])
            break
    posted = _iso(item.date)
    if posted:
        search.not_after.append((posted, f"published in the post “{item.title}”", url))
        if search.names_document(item.title):
            search.fill("year", posted[:4], f"date of {source}", url, item.date)
        elif "year" in search.wanted:
            search.document.clue("year", f"{source} is dated {posted}, which may be later: {url}")
    if "author" in search.wanted and item.author:
        search.document.clue("author", f"{source} is by {item.author}: {url}")


def _stated_year(text: str, title: str) -> tuple[str, str] | None:
    """The year a sentence gives to the work it names: “Big Blob of Compute,”
    a 2017 internal memo by ... ; “Title” (2017)."""
    own = plain_key(title)
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        for quoted in re.finditer(_QUOTED, sentence):
            name = plain_key(quoted.group(1))
            if len(name) < 8 or not own or name not in own:
                continue
            m = re.match(
                rf"[\s,]*(?:\(((?:19|20)\d{{2}})\)|(?:an?|the|his|her|their)\s+((?:19|20)\d{{2}})"
                rf"\s+(?:[\w-]+\s+){{0,3}}{_WORK}\b)",
                sentence[quoted.end() :],
            )
            if m:
                return m.group(1) or m.group(2), sentence
    return None


def _iso(text: str) -> str:
    found = find_dates(text)
    return f"{found[0].year}-{found[0].month:02}-{found[0].day or 1:02}" if found else ""


# --- pages of the site that list or announce it --------------------------------


def _listing(search: _Search) -> None:
    """A date beside the link to the document, on the home page or on the page
    one level above it."""
    document = search.document
    home = urljoin(document.url, "/")
    above = urljoin(document.url.split("?")[0].rstrip("/"), ".")
    for address in dict.fromkeys((home, above)):
        if address_key(address) == address_key(document.url):
            continue
        place = "the site's home page" if address == home else "the page above it on the site"
        fetched = search.get(address, place)
        if fetched is None or fetched.is_pdf:
            continue
        links = _links_to(parse_html(fetched.text), address, document.url)
        if not links:
            search.note(place, "does not link this document", address)
            continue
        found = next(filter(None, map(_date_beside, links)), None)
        if found:
            search.fill("year", found[0], f"date beside its link on {place}", address, found[1])
            return
        search.note(place, "links this document without a date", address)
        text = max((link.text() for link in links), key=len)
        if "title" in search.wanted and text:
            document.clue("title", f"{place} links it as “{text[:160]}”")


def _date_beside(link: Node) -> tuple[str, str] | None:
    """The date in the smallest part of the page that holds the link and any
    date at all, if there is only one it could be."""
    for part in [link, *link.ancestors()]:
        text = part.text()
        if len(text) > 400:
            return None
        years = {found.year for found in find_dates(text)}
        if years:
            return (str(years.pop()), text) if len(years) == 1 else None
    return None


def _addresses(data: bytes) -> tuple[bool, list[str]]:
    """(whether this is an index of sitemaps, the addresses it lists)."""
    text = data.decode("utf-8", "replace")
    found = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", text)
    return "<sitemapindex" in text[:4096], [u.replace("&amp;", "&") for u in found]


def _site_addresses(search: _Search, place: str) -> Iterator[str]:
    home = urljoin(search.document.url, "/")
    robots = search.get(urljoin(home, "/robots.txt"), place, quiet=True)
    stated = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots.text) if robots else []
    pending = stated[:3] or [urljoin(home, "/sitemap.xml")]
    opened = 0
    while pending and opened < 6:
        address = pending.pop(0)
        fetched = search.get(address, place, quiet=True)
        opened += 1
        if not fetched:
            continue
        is_index, found = _addresses(fetched.data)
        if is_index:
            pending += sorted(found, key=lambda u: not _POSTS.search(urlsplit(u).path))[:4]
        else:
            yield from found


def _announcement(search: _Search) -> None:
    """The site's page that presents a file and links it."""
    document = search.document
    title = document.value("title")
    if document.kind != "PDF" or not title or "year" not in search.wanted:
        return
    place = "the site's pages about this title (from its sitemap)"
    words = {w for w in re.findall(r"[^\W_]+", title.lower()) if len(w) > 2 or w.isdigit()}
    ranked = []
    for address in dict.fromkeys(_site_addresses(search, place)):
        slug = urlsplit(address).path.rstrip("/").rsplit("/", 1)[-1].lower()
        shared = words & set(re.findall(r"[^\W_]+", slug))
        head = plain_key(title.split(":", 1)[0])
        if len(shared) * 5 >= len(words) * 3 or (len(head) >= 8 and head in plain_key(slug)):
            ranked.append((-len(shared), address))
    for _, address in sorted(ranked)[:3]:
        fetched = search.get(address, place)
        if fetched is None or fetched.is_pdf:
            continue
        page = read_web_page(address, fetched.text)
        year = page.facts.get("year")
        links = any(address_key(link.url) == address_key(document.url) for link in page.links)
        if links and year and search.names_document(page.value("title")):
            source = f"the page that announces it, “{page.value('title')}”: {year.source}"
            search.fill("year", year.value, source, address, year.quote)
            return
        search.note(place, "does not link this file" if not links else "gives no date", address)
    if not ranked:
        search.note(place, "no page by that name", urljoin(document.url, "/"))


# --- a year between two dated records ------------------------------------------


def _model_pages(search: _Search) -> list[tuple[str, str]]:
    """(api address, page) of the models or data sets that share the
    document's name and that it links to."""
    title = plain_key(search.document.value("title"))
    found = {}
    for link in search.document.links:
        m = re.match(
            r"https?://huggingface\.co/(datasets/)?([\w.-]+)/([\w.-]+)/?(?:$|[?#])", link.url
        )
        if m and len(plain_key(m.group(3))) >= 5 and plain_key(m.group(3)) in title:
            kind = "datasets" if m.group(1) else "models"
            found[f"https://huggingface.co/api/{kind}/{m.group(2)}/{m.group(3)}"] = link.url
    return list(found.items())[:2]


def _json(fetched: Fetched | None) -> dict:
    try:
        data = json.loads(fetched.data) if fetched else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _dated_records(search: _Search) -> None:
    """Published after the newest thing it builds on, and before the first
    public mention of it."""
    document = search.document
    if "year" not in search.wanted:
        return
    if document.cited_arxiv:
        newest = document.cited_arxiv[-1]
        search.not_before.append(
            (
                f"20{newest[:2]}-{newest[2:4]}",
                f"it cites arXiv:{newest}",
                f"https://arxiv.org/abs/{newest}",
            )
        )
    for api, page in _model_pages(search):
        made = _iso(str(_json(search.get(api, "Hugging Face")).get("createdAt", "")))
        if made:
            search.not_before.append((made, "the model or data set it presents was put online", page))
    _first_mention(search)
    place = "dated records before and after its publication"
    if not search.not_before or not search.not_after:
        for date, what, url in search.not_before + search.not_after:
            document.clue("year", f"{date}: {what} ({url})")
        search.note(place, "too few to settle the year")
        return
    after, before = max(search.not_before), min(search.not_after)
    said = f"{after[0]}: {after[1]} ({after[2]}); {before[0]}: {before[1]} ({before[2]})"
    year = year_between([d for d, _, _ in search.not_before], [d for d, _, _ in search.not_after])
    if year:
        document.fill("year", Found(year, place, before[2], INFERRED, said))
    else:
        document.clue("year", said)
        search.note(place, "they do not fall in one year")


def year_between(not_before: list[str], not_after: list[str]) -> str:
    """The one year that dates on both sides leave open, or ""."""
    if not not_before or not not_after:
        return ""
    after, before = max(not_before), min(not_after)
    # Dates may lack a day, so they are compared as far as both go.
    if after[: len(before)] > before[: len(after)] or after[:4] != before[:4]:
        return ""
    return after[:4]


def _first_mention(search: _Search) -> None:
    parts = urlsplit(search.document.url)
    # The query may hold something private, and other people's links lack it.
    bare = f"{parts.scheme}://{parts.netloc}{parts.path}"
    place = "Hacker News, first submission of this address"
    query = "&".join(
        (
            "restrictSearchableAttributes=url",
            "tags=story",
            "hitsPerPage=100",
            f"query={quote(bare, safe='')}",
        )
    )
    found = _json(search.get(f"https://hn.algolia.com/api/v1/search_by_date?{query}", place))
    hits = found.get("hits")
    dates = sorted(
        (_iso(str(hit.get("created_at", ""))), str(hit.get("objectID", "")))
        for hit in (hits if isinstance(hits, list) else [])
        if isinstance(hit, dict) and address_key(str(hit.get("url") or "")) == address_key(bare)
    )
    dates = [d for d in dates if d[0]]
    if dates:
        first, number = dates[0]
        page = f"https://news.ycombinator.com/item?id={number}"
        search.not_after.append((first, "first submitted to Hacker News", page))
    elif isinstance(hits, list):
        search.note(place, "never submitted", f"https://news.ycombinator.com/from?site={parts.netloc}")


def look_up(document: Document) -> None:
    """Fill what is missing from public pages about this document."""
    search = _Search(document, time.monotonic() + SECONDS)
    _arxiv_record(search)
    author = document.facts.get("author")
    if not document.missing:
        # A feed the page itself points to may name who wrote it; nothing
        # else is worth the wait for a page that names nobody.
        if author and author.stand_in and document.feeds:
            _feed(search)
        return
    for step in (_named_website, _feed, _linked_paper, _listing, _announcement, _dated_records):
        step(search)
        if not document.missing:
            return
