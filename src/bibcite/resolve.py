"""Query classification and entry building.

resolve(query) turns "1706.03762" / an arXiv URL / a DOI / a free-form title
into a normalized BibTeX entry dict, with the venue canonicalized against the
vendored strings.bib table.
"""

import re
import sys
from dataclasses import dataclass

from .bibfile import NOISE_FIELDS, clean_publication_fields, parse_bibtex_entry
from .documents import Document, read_document
from .documents.names import brace_collectives, host_label
from .documents.tex import to_tex
from .normalize import (
    clean_title,
    first_author_last_name,
    fix_author_caps,
    fix_pages,
    make_key,
    NO_AUTHOR,
    NO_YEAR,
)
from .sources import (
    ArxivMeta,
    Match,
    acl_anthology_by_doi,
    arxiv_metadata,
    biorxiv_published_doi,
    doi_org_by_doi,
    jmlr_number_pages,
    crossref_by_doi,
    PageUnreadable,
    SourceUnavailable,
    BIORXIV_DOI,
    find_published,
    is_trusted,
    unverified_note,
)
from .venues import canonicalize


class NotFound(Exception):
    """No source could resolve the query — asking for a better identifier is
    the right next step."""


class Undescribed(NotFound):
    """The page or PDF opened, but no title could be found for it anywhere.
    ``document`` says what was checked."""

    def __init__(self, message: str, document: Document):
        super().__init__(message)
        self.document = document


class SourcesUnavailable(Exception):
    """Resolution failed because sources were down/rate-limited, NOT because
    the paper doesn't exist. Retrying later is the right next step."""

ARXIV_NEW = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5})(v\d+)?$", re.I)
ARXIV_OLD = re.compile(r"^(?:arxiv:)?([a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$", re.I)
ARXIV_URL = re.compile(
    r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})",
    re.I,
)
BIORXIV_URL = re.compile(
    r"(?:bio|med)rxiv\.org/content/(?:early/\d{4}/\d{2}/\d{2}/)?(10\.1101/[\d.]+?)(?:v\d+)?(?:\.full|\.abstract|\.pdf)?(?:[/?#]|$)",
    re.I,
)
DOI_URL = re.compile(r"doi\.org/(10\.\S+)", re.I)
WEB_URL = re.compile(r"^https?://\S+$", re.I)
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
ARXIV_DOI = re.compile(
    r"^10\.48550/arxiv\."
    r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})"
    r"(?:v\d+)?$",
    re.I,
)


def _log(msg: str):
    print(msg, file=sys.stderr)


def classify(query: str) -> tuple[str, str]:
    q = query.strip().rstrip(".")
    m = ARXIV_URL.search(q)
    if m:
        return "arxiv", m.group(1)
    m = ARXIV_NEW.match(q) or ARXIV_OLD.match(q)
    if m:
        return "arxiv", m.group(1)
    m = BIORXIV_URL.search(q)
    if m:
        return "doi", m.group(1)
    m = DOI_URL.search(q)
    if m:
        doi = m.group(1)
        arxiv = ARXIV_DOI.match(doi)
        return ("arxiv", arxiv.group(1)) if arxiv else ("doi", doi)
    m = ARXIV_DOI.match(q)
    if m:
        return "arxiv", m.group(1)
    if DOI_RE.match(q):
        return "doi", q
    # A URL that is not arXiv and not a DOI is a page: a blog post, a standard,
    # a documentation page. Nothing indexes those, so searching for it as a
    # title only ever returns "no match anywhere" — the page itself is the
    # source.
    if WEB_URL.match(q):
        return "webpage", q
    return "title", query.strip()


@dataclass
class Resolved:
    entry: dict  # bibtexparser-style: fields + ID + ENTRYTYPE
    source: str  # where the publication info came from
    venue: str  # final venue string ("" if preprint)
    published: bool
    # For preprint fallbacks: was the publication check trustworthy?
    # "complete"   — every core source answered; the paper really has no
    #                published version (as of now)
    # "incomplete" — core sources were rate-limited/down; retry later before
    #                believing the preprint status
    check: str = "complete"
    # Non-empty when a published version was found only on an untrusted
    # source (Semantic Scholar, OpenAlex): the user must verify year and venue.
    needs_review: str = ""
    # For a web page or PDF: every value with its source, and what is missing.
    document: Document | None = None

    @property
    def bibtex(self) -> str:
        from .bibfile import entry_to_bibtex

        return entry_to_bibtex(self.entry)


def guess_entry_type(venue: str) -> str:
    """Entry type for a venue that is NOT in the canonical table.

    Sources without bibtex only give us a venue string; a conference-sounding
    name must become @inproceedings, not a sloppy @article.
    """
    v = venue.lower()
    # NOTE: "proceedings" alone is NOT conclusive — PNAS and Proceedings of
    # the IEEE are journals. Real conference names carry one of these words.
    conference_words = ("conference", "workshop", "symposium", "meeting", "congress")
    return "inproceedings" if any(w in v for w in conference_words) else "article"


def _entry_from_match(match: Match, meta: ArxivMeta | None) -> dict:
    """Best available entry for a published match: parse the source's bibtex
    when there is one, else construct from structured fields."""
    entry: dict = {}
    if match.bibtex:
        try:
            entry = parse_bibtex_entry(match.bibtex)
        except Exception as e:
            # Bad source bibtex must degrade to field construction, never
            # abort the resolution.
            _log(f"[{match.source}] could not parse its BibTeX ({e}); building from fields")
            entry = {}
    if not entry:
        authors = match.authors or (meta.authors if meta else [])
        entry_type = guess_entry_type(match.venue)
        entry = {
            "ENTRYTYPE": entry_type,
            "author": " and ".join(authors),
            "title": match.title or (meta.title if meta else ""),
            ("booktitle" if entry_type == "inproceedings" else "journal"): match.venue,
            "year": match.year or (meta.year if meta else ""),
        }
    for f in NOISE_FIELDS:
        entry.pop(f, None)

    entry["title"] = clean_title(entry.get("title", ""))
    if entry.get("author"):
        entry["author"] = fix_author_caps(entry["author"])
    if match.doi and not entry.get("doi"):
        entry["doi"] = match.doi

    # Canonicalize the venue against the strings.bib table.
    raw_venue = match.venue or entry.get("booktitle", "") or entry.get("journal", "")
    year = entry.get("year", "") or match.year
    canonical = canonicalize(raw_venue, year) or canonicalize(
        entry.get("booktitle", "") or entry.get("journal", ""), year
    )
    if canonical:
        entry.pop("booktitle", None)
        entry.pop("journal", None)
        entry["ENTRYTYPE"] = canonical.entry_type
        entry[canonical.bib_field] = canonical.name
        venue_str = canonical.name
        _log(f"[venues] '{raw_venue}' -> {canonical.macro} ({canonical.name})")
    else:
        venue_str = raw_venue
        _log(f"[venues] no canonical mapping for '{raw_venue}' (kept as-is)")

    if canonical and canonical.macro == "JMLR":
        _apply_jmlr_pages(entry, match.url)

    entry["__venue"] = venue_str
    return entry


JMLR_ARTICLE_PAGES = re.compile(r"^(\d+):(\d+)\s*[-–]+\s*\1:(\d+)$")


def _apply_jmlr_pages(entry: dict, url: str) -> None:
    """JMLR numbers its papers, not its pages: write number = 140,
    pages = 1--67 as jmlr.org's .bib does, never DBLP's "140:1--140:67"."""
    try:
        found = jmlr_number_pages(url, entry.get("title", "")) if url else None
    except Exception as e:
        _log(f"[jmlr] could not read jmlr.org's BibTeX ({e}); using the record as is")
        found = None
    if found:
        entry["number"], entry["pages"] = found
        _log(f"[jmlr] number/pages from jmlr.org: {found[0]} / {found[1]}")
        return
    # Offline, the article-number form still carries the same two facts.
    m = JMLR_ARTICLE_PAGES.match(entry.get("pages", "").strip())
    if m and not entry.get("number"):
        entry["number"] = m.group(1)
        entry["pages"] = f"{m.group(2)}--{m.group(3)}"


def _finalize(entry: dict, meta: ArxivMeta | None) -> dict:
    """URL / eprint fields, key, cleanup."""
    if meta and meta.arxiv_id:
        entry["url"] = meta.abs_url  # prefer the arXiv link for access
        entry["eprint"] = meta.arxiv_id
        entry["archiveprefix"] = "arXiv"
    elif entry.get("doi"):
        url = entry.get("url", "")
        # Modernize legacy resolver links (http://dx.doi.org/...) and fill in
        # a missing url from the DOI.
        if not url or "dx.doi.org" in url:
            entry["url"] = f"https://doi.org/{entry['doi']}"
    if entry.get("pages"):
        entry["pages"] = fix_pages(entry["pages"])
    if entry.get("author"):
        entry["author"] = brace_collectives(entry["author"])
    author = entry.get("author", "") or NO_AUTHOR
    year = entry.get("year", "") or NO_YEAR
    entry["ID"] = make_key(author, year, entry.get("title", ""))
    entry.pop("__venue", None)
    clean_publication_fields(entry)
    return entry


def _arxiv_only_entry(meta: ArxivMeta) -> dict:
    """Unpublished preprint: @misc per arXiv's own recommendation — never
    @article with a fake journal. howpublished keeps the arXiv pointer
    visible under classic BibTeX styles that ignore eprint fields."""
    return {
        "ENTRYTYPE": "misc",
        "author": " and ".join(meta.authors),
        "title": meta.title,
        "howpublished": f"arXiv preprint arXiv:{meta.arxiv_id}",
        "year": meta.year,
    }


def _web_entry(document: Document) -> dict:
    """A page cited as @misc, the one type every conference .bst understands.

    @online is biblatex-only; a NeurIPS or IEEE style would drop the entry
    entirely. howpublished carries the link for the same reason the arXiv
    preprint entry uses it: classic styles print it and ignore `url`. No access
    date, because the tidy step omits `note` from every entry in the file.
    """
    entry = {
        "ENTRYTYPE": document.entry_type,
        "title": to_tex(document.value("title")),
        "author": document.value("author"),
        "year": document.value("year"),
        "howpublished": f"\\url{{{document.url}}}",
        "url": document.url,
        "institution": to_tex(document.value("institution")),
        "doi": document.value("doi"),
    }
    arxiv = document.value("eprint")
    if arxiv:
        entry["eprint"], entry["archiveprefix"] = arxiv, "arXiv"
        entry["howpublished"] = f"arXiv preprint arXiv:{arxiv}"
    return {name: value for name, value in entry.items() if value}


def _cite_document(url: str, pdf: bytes | None = None) -> Resolved:
    try:
        document = read_document(url, pdf)
    except PageUnreadable as e:
        raise NotFound(
            f"could not read {url}: {e} — cite it with --bibtex, or use its DOI if it has one"
        ) from e
    except SourceUnavailable as e:
        raise SourcesUnavailable(f"could not read {url}: {e}") from e
    if not document.value("title"):
        raise Undescribed(f"No title found for {url}", document)
    title, year = document.value("title"), document.value("year")
    _log(f"[web] {title}" + (f" ({year})" if year else ""))
    entry = _finalize(_web_entry(document), None)
    if not entry.get("author"):
        # The address names the entry, not its author: a key is only a handle.
        entry["ID"] = make_key(host_label(document.url) or NO_AUTHOR, year or NO_YEAR, title)
    venue = document.site or host_label(document.url)
    return Resolved(entry, "webpage", venue, False, document=document)


def _from_match(
    match: Match, meta: ArxivMeta | None, require_published: bool
) -> Resolved:
    """Build the result for a verified-by-title match, trusting its year and
    venue only when the source is authoritative.

    An untrusted match on a paper with an arXiv record is written as the
    preprint, flagged for review. Callers that demanded a published version
    (require_published) or papers with no arXiv record get the published
    entry, still flagged, since there is nothing better to write.
    """
    if is_trusted(match):
        entry = _entry_from_match(match, meta)
        venue = entry.pop("__venue", match.venue)
        return Resolved(_finalize(entry, meta), match.source, venue, True)
    note = unverified_note(match)
    _log(f"[bibcite] {note}")
    if meta and not require_published:
        return Resolved(
            _finalize(_arxiv_only_entry(meta), meta),
            "arxiv",
            "",
            False,
            "incomplete",
            needs_review=note,
        )
    entry = _entry_from_match(match, meta)
    venue = entry.pop("__venue", match.venue)
    return Resolved(
        _finalize(entry, meta), match.source, venue, True, needs_review=note
    )


def resolve(
    query: str, require_published: bool = False, pdf: bytes | None = None
) -> Resolved:
    """``pdf`` is a downloaded copy of the PDF at the address in ``query``."""
    kind, value = classify(query)
    _log(f"[bibcite] query understood as {kind}: {value}")

    if pdf is not None and kind != "webpage":
        raise ValueError(
            f"a downloaded PDF goes with its web address, and this query is read as {kind}"
        )

    if kind == "arxiv":
        try:
            meta = arxiv_metadata(value)
        except ValueError:
            raise
        except Exception as e:
            _log(f"[arxiv] API unavailable ({e}); trying fallback metadata sources")
            from .sources import arxiv_abs_metadata, s2_arxiv_metadata

            meta = None
            for fallback in (s2_arxiv_metadata, arxiv_abs_metadata):
                try:
                    meta = fallback(value)
                except Exception as fe:
                    _log(f"[arxiv-fallback] {fallback.__name__}: {fe}")
                if meta is not None:
                    break
            if meta is None:
                raise SourcesUnavailable(
                    f"Could not fetch metadata for arXiv:{value} "
                    "(arXiv API, Semantic Scholar, and arxiv.org all unavailable)"
                )
        _log(f"[arxiv] {meta.title} ({meta.year})")
        hint = first_author_last_name(meta.authors[0]) if meta.authors else ""
        match, status = find_published(meta.title, meta.year, meta.arxiv_id, hint)
        if match:
            return _from_match(match, meta, require_published)
        if require_published:
            if status == "unavailable":
                raise SourcesUnavailable(
                    f"Could not check publication status for arXiv:{value} (sources down)"
                )
            raise NotFound(f"No published version found for arXiv:{value}")
        check = "complete" if status == "not_found" else "incomplete"
        if check == "incomplete":
            _log(
                "[bibcite] preprint fallback with INCOMPLETE publication check "
                "(core sources were unavailable) — retry later"
            )
        else:
            _log("[bibcite] no published version found; using arXiv preprint entry")
        entry = _arxiv_only_entry(meta)
        return Resolved(_finalize(entry, meta), "arxiv", "", False, check)

    if kind == "webpage":
        return _cite_document(value, pdf)

    if kind == "doi":
        if BIORXIV_DOI.match(value):
            try:
                published = biorxiv_published_doi(value)
            except Exception as e:
                _log(f"[biorxiv] could not check for a published version ({e})")
                published = ""
            if published:
                _log(f"[biorxiv] {value} was published as {published}")
                value = published
        match = None
        try:
            match = acl_anthology_by_doi(value)
        except Exception as e:
            _log(f"[acl-anthology] unavailable ({e}); falling back to CrossRef")
        if match is None or not match.title:
            match = crossref_by_doi(value)
        if not match or not match.title:
            try:
                match = doi_org_by_doi(value)
            except Exception as e:
                _log(f"[doi.org] unavailable ({e})")
                match = None
        if not match or not match.title:
            raise NotFound(f"DOI not found on Crossref or doi.org: {value}")
        entry = _entry_from_match(match, None)
        venue = entry.pop("__venue", match.venue)
        return Resolved(_finalize(entry, None), match.source, venue, True)

    # Free-form title: locate it on arXiv first — the authors sharpen the
    # DBLP query (generic titles drown in DBLP's ranking) and we gain the
    # eprint/url fields; papers not on arXiv still go through the cascade.
    meta = _arxiv_search_title(value)
    if meta:
        _log(f"[arxiv] found on arXiv: {meta.arxiv_id} ({meta.year})")
    else:
        meta = _openalex_meta(value)  # arXiv API throttled/paper not found
        if meta:
            _log(f"[openalex] metadata: arXiv {meta.arxiv_id or '?'} ({meta.year})")
    hint = first_author_last_name(meta.authors[0]) if meta and meta.authors else ""
    match, status = find_published(
        meta.title if meta else value,
        meta.year if meta else "",
        meta.arxiv_id if meta else "",
        hint,
    )
    if match:
        return _from_match(match, meta, require_published)
    if meta and meta.arxiv_id:
        if require_published:
            raise NotFound(f"Only an arXiv preprint was found for: {value}")
        check = "complete" if status == "not_found" else "incomplete"
        if check == "incomplete":
            _log(
                "[bibcite] preprint fallback with INCOMPLETE publication check "
                "(core sources were unavailable) — retry later"
            )
        else:
            _log("[bibcite] no published version found; using arXiv preprint entry")
        entry = _arxiv_only_entry(meta)
        return Resolved(_finalize(entry, meta), "arxiv", "", False, check)
    if status == "unavailable":
        raise SourcesUnavailable(
            f"All sources were rate-limited or down while resolving: {value}"
        )
    raise NotFound(f"No match found anywhere for: {value}")


def _openalex_meta(title: str) -> ArxivMeta | None:
    """Author/year/arXiv-id metadata via OpenAlex when the arXiv API is down."""
    from .sources import openalex_arxiv_id, openalex_authors, openalex_search

    try:
        work = openalex_search(title)
    except Exception as e:
        _log(f"[openalex] unavailable: {e}")
        return None
    if not work:
        return None
    aid = openalex_arxiv_id(work)
    return ArxivMeta(
        arxiv_id=aid,
        title=clean_title(work.get("title") or title),
        authors=openalex_authors(work),
        year=str(work.get("publication_year") or ""),
        abs_url=f"https://arxiv.org/abs/{aid}" if aid else "",
    )


def _arxiv_search_title(title: str) -> ArxivMeta | None:
    from .normalize import norm_title
    from .sources import ATOM, ARXIV_NS, arxiv_api_get

    try:
        r = arxiv_api_get({"search_query": f'ti:"{title}"', "max_results": 5})
    except Exception as e:
        _log(f"[arxiv-search] unavailable: {e}")
        return None
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(r.text)
        for e in root.findall(f"{ATOM}entry"):
            t = clean_title(e.findtext(f"{ATOM}title") or "")
            if norm_title(t) != norm_title(title):
                continue
            aid = (e.findtext(f"{ATOM}id") or "").split("/abs/")[-1]
            aid = re.sub(r"v\d+$", "", aid)
            primary = e.find(f"{ARXIV_NS}primary_category")
            return ArxivMeta(
                arxiv_id=aid,
                title=t,
                authors=[
                    a.findtext(f"{ATOM}name").strip()
                    for a in e.findall(f"{ATOM}author")
                    if (a.findtext(f"{ATOM}name") or "").strip()
                ],
                year=(e.findtext(f"{ATOM}published") or "")[:4],
                abs_url=f"https://arxiv.org/abs/{aid}",
                primary_class=primary.get("term") if primary is not None else "",
            )
    except Exception as e:
        _log(f"[arxiv-search] error: {e}")
    return None
