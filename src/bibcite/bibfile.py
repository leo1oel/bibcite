"""Reading/writing .bib files, deduplication, and the bibtex-tidy runner."""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase
from bibtexparser.bparser import BibTexParser
from bibtexparser.bwriter import BibTexWriter

from .normalize import names_preprint_server, norm_title, preprint_server_name

# The exact bibtex-tidy invocation requested by the user; keep in sync with
# their LaTeX workflow. NOTE: no --generate-keys — bibcite owns key
# generation (make_key ASCII-folds names, so Hyvärinen -> hyvarinen2000...,
# where tidy would emit hyv_arinen2000...), and stable keys keep existing
# \cite{} commands valid.
TIDY_ARGS = [
    "--modify",
    "--omit=pages,publisher,primaryclass,timestamp,biburl,bibsource,abstract,month,series,volume,editor,note,date,number,address,issn,isbn",
    "--curly",
    "--blank-lines",
    "--trailing-commas",
    "--sort=-year",
    "--duplicates=citation",
    "--merge=first",
    "--sort-fields=author,title,booktitle,journal,year,url,pdf",
    "--strip-enclosing-braces",
    "--tidy-comments",
]

NOISE_FIELDS = ("timestamp", "biburl", "bibsource", "crossref", "month")

def clean_publication_fields(entry: dict) -> None:
    """Keep identity fields; discard classification and obsolete preprint text.

    Unknown venue macros are left alone rather than guessing their meaning.
    Web-page publishing descriptions and genuine preprint entries are retained.
    """
    entry.pop("primaryclass", None)
    if str(entry.get("pubstate", "")).strip("{}").lower() == "preprint":
        return
    venues = [entry.get(name, "") for name in ("journal", "booktitle")]
    published = any(
        isinstance(v, str) and v.strip() and not names_preprint_server(v) for v in venues
    )
    description = entry.get("howpublished", "")
    if published and isinstance(description, str) and names_preprint_server(description):
        entry.pop("howpublished", None)

# BibTeX month macros. bibtexparser's common_strings only defines jan..dec;
# CrossRef's transform endpoint emits bare full names (month=June), which
# otherwise KeyError during string interpolation.
MONTH_STRINGS = {
    m[:3]: m.capitalize()
    for m in (
        "january february march april may june july august september "
        "october november december"
    ).split()
} | {
    m: m.capitalize()
    for m in (
        "january february march april may june july august september "
        "october november december"
    ).split()
}

ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")

_LINK_RE = re.compile(r"(?:\\url\{|https?://|www\.)[^\s{}]+\}?")
_PREPRINT_HOSTS = {
    "arxiv.org": "arXiv", "biorxiv.org": "bioRxiv", "medrxiv.org": "medRxiv",
    "chemrxiv.org": "ChemRxiv", "ssrn.com": "SSRN",
}
# bioRxiv and medRxiv share one DOI prefix, so it cannot tell them apart.
_PREPRINT_DOIS = {
    "10.48550/": "arXiv", "10.1101/": "bioRxiv/medRxiv",
    "10.2139/ssrn": "SSRN", "10.26434/": "ChemRxiv",
}
_UNPUBLISHABLE_TYPES = {
    "book", "booklet", "electronic", "manual", "mastersthesis", "online",
    "phdthesis", "report", "techreport", "www",
}


def _log(msg: str):
    print(msg, file=sys.stderr)


def _parser() -> BibTexParser:
    p = BibTexParser(common_strings=True)
    p.ignore_nonstandard_types = False
    p.bib_database.strings.update(MONTH_STRINGS)
    return p


def parse_bib(text: str) -> BibDatabase:
    try:
        return bibtexparser.loads(text, parser=_parser())
    except Exception as e:
        # Undefined @string macros raise bare KeyError('macro'); rewrap so
        # callers see a real message and KeyError never masquerades as a
        # LookupError "not found" upstream.
        raise ValueError(f"BibTeX parse failed: {type(e).__name__}: {e}") from e


def parse_bibtex_entry(text: str) -> dict:
    """First entry of a bibtex string as a dict (fields + ID + ENTRYTYPE)."""
    db = parse_bib(text)
    if not db.entries:
        raise ValueError("No BibTeX entry could be parsed")
    entry = dict(db.entries[0])
    for f in NOISE_FIELDS:
        entry.pop(f, None)
    return entry


def entry_to_bibtex(entry: dict) -> str:
    db = BibDatabase()
    db.entries = [{k: str(v) for k, v in entry.items() if v}]
    writer = BibTexWriter()
    writer.indent = "  "
    return bibtexparser.dumps(db, writer).strip() + "\n"


def entry_arxiv_id(entry: dict) -> str:
    """Extract an arXiv id from eprint/url/journal/note fields, if any."""
    for f in ("eprint", "url", "journal", "note", "doi"):
        v = entry.get(f, "")
        if "arxiv" in v.lower() or f == "eprint":
            m = ARXIV_ID_RE.search(v)
            if m:
                return m.group(1)
    return ""


def has_published_venue(entry: dict) -> bool:
    """A journal or booktitle that is not itself a preprint server.

    howpublished is free text, so it can only disqualify a venue, never be one.
    """
    if _names_preprint(entry):
        return False
    return bool(entry.get("journal") or entry.get("booktitle"))


def is_preprint(entry: dict) -> bool:
    """Whether ``check`` and ``upgrade`` should look for a published version.

    Narrower than ``not has_published_venue``: a web page, report, book or
    thesis has no journal to wait for. It counts only when something names a
    preprint. An entry with neither a venue, a link nor such a type still
    counts, since it may be a paper typed in without its venue.
    """
    if _names_preprint(entry):
        return True
    if has_published_venue(entry):
        return False
    if _server_by_identifier(entry):
        return True
    return not _links(entry) and str(entry.get("ENTRYTYPE", "")).lower() not in _UNPUBLISHABLE_TYPES


def preprint_server(entry: dict) -> str:
    """The server a preprint entry points to, or "" when it names none."""
    return preprint_server_name(_venue_text(entry)) or _server_by_identifier(entry)


def _venue_text(entry: dict) -> str:
    venue = " ".join(
        str(entry.get(f, "")) for f in ("journal", "booktitle", "howpublished")
    )
    return _LINK_RE.sub("", venue)


def _names_preprint(entry: dict) -> bool:
    return names_preprint_server(_venue_text(entry))


def _server_by_identifier(entry: dict) -> str:
    """The server shown by an arXiv id, a link or a DOI, or ""."""
    # entry_arxiv_id reads any url that merely mentions arxiv, such as a blog
    # post about it, so links are judged by their host instead.
    pointers = {k: _LINK_RE.sub("", str(v)) for k, v in entry.items() if k != "url"}
    if (
        entry_arxiv_id(pointers)
        or str(entry.get("archiveprefix", entry.get("eprinttype", ""))).lower() == "arxiv"
    ):
        return "arXiv"
    for link in _links(entry):
        if server := _server_of_link(link):
            return server
    doi = str(entry.get("doi", "")).lower()
    return next((s for prefix, s in _PREPRINT_DOIS.items() if doi.startswith(prefix)), "")


def _links(entry: dict) -> list[str]:
    url = str(entry.get("url", "")).strip()
    text = " ".join(str(entry.get(f, "")) for f in ("howpublished", "note"))
    return ([url] if url else []) + _LINK_RE.findall(text)


def _server_of_link(link: str) -> str:
    address = link.removeprefix("\\url{").strip("{}")
    try:
        host = urlsplit(address if "//" in address else f"//{address}").hostname or ""
    except ValueError:  # an unbalanced "[" in a hand-typed address
        return ""
    return next(
        (s for h, s in _PREPRINT_HOSTS.items() if host == h or host.endswith(f".{h}")), ""
    )


def load_bib_file(path: Path) -> BibDatabase | None:
    """Parse an existing .bib file; None when it cannot be parsed (we then
    degrade to append-only mode)."""
    if not path.exists() or not path.read_text().strip():
        return BibDatabase()
    try:
        return parse_bib(path.read_text())
    except Exception as e:
        _log(f"[bibcite] warning: could not parse {path} ({e}); appending without dedup")
        return None


def find_existing(
    db: BibDatabase,
    title: str,
    arxiv_id: str = "",
    doi: str = "",
    author: str = "",
) -> dict | None:
    from .normalize import first_author_last_name, titles_similar

    ref = norm_title(title)
    for entry in db.entries:
        if arxiv_id and entry_arxiv_id(entry) == arxiv_id:
            return entry
        if doi:
            d = doi.lower()
            # Older entries may lack a doi field but carry it in the url.
            if entry.get("doi", "").lower() == d or d in entry.get("url", "").lower():
                return entry
        if ref and norm_title(entry.get("title", "")) == ref:
            return entry
    # Fuzzy pass: title drift (arXiv vs camera-ready) with the same first
    # author is the same paper — catch it BEFORE writing a duplicate pair.
    if title and author:
        last = first_author_last_name(author)
        for entry in db.entries:
            if not entry.get("author"):
                continue
            if first_author_last_name(entry["author"]) != last:
                continue
            if titles_similar(title, entry.get("title", "")):
                return entry
    return None


def _free_key(db: BibDatabase, key: str) -> str:
    """``key``, or a variant of it when another entry has it: LaTeX reads only
    one of two entries under one key, so the other would silently vanish."""
    taken = {e.get("ID", "").lower() for e in db.entries}
    variants = [key, *(key + letter for letter in "bcdefghijklmnopqrstuvwxyz")]
    free = next((k for k in variants if k.lower() not in taken), "")
    return free or f"{key}{len(taken)}"


def upsert_entry(
    path: Path,
    entry: dict,
    replace: bool = False,
    replace_key: str = "",
    match: bool = True,
) -> tuple[str, str]:
    """Insert or upgrade ``entry`` in ``path``.

    Returns (action, key), action in "added" | "upgraded" | "exists" |
    "replaced" | "no_match_to_replace". With ``replace``, an existing
    matching entry is overwritten; ``replace_key`` targets a specific entry
    by citation key (for when title drift defeats the automatic match). The
    existing key is always kept so \\cite{} commands stay valid. A replace
    that matches nothing is an ERROR, not a silent add — that is how
    duplicate entries sneak into a file. ``match`` is False when the caller has
    already looked for the entry by better means than its title.
    """
    db = load_bib_file(path)
    if db is None:  # unparseable file: append blindly
        if replace or replace_key:
            return "no_match_to_replace", replace_key or entry["ID"]
        with path.open("a") as f:
            f.write("\n" + entry_to_bibtex(entry))
        return "added", entry["ID"]

    if replace_key:
        existing = next((e for e in db.entries if e.get("ID") == replace_key), None)
    elif not match:
        existing = None
    else:
        existing = find_existing(
            db,
            entry.get("title", ""),
            entry_arxiv_id(entry),
            entry.get("doi", ""),
            entry.get("author", ""),
        )

    if existing is not None:
        upgrade = not has_published_venue(existing) and has_published_venue(entry)
        if replace or replace_key or upgrade:
            key = existing["ID"]
            existing.clear()
            existing.update({k: str(v) for k, v in entry.items() if v})
            existing["ID"] = key  # keep the key the user may already \cite
            _write_db(path, db)
            return ("replaced" if (replace or replace_key) else "upgraded"), key
        return "exists", existing["ID"]

    if replace or replace_key:
        return "no_match_to_replace", replace_key or entry["ID"]

    key = _free_key(db, entry["ID"])
    db.entries.append({k: str(v) for k, v in {**entry, "ID": key}.items() if v})
    _write_db(path, db)
    return "added", key


def remove_entry(path: Path, key: str) -> bool:
    """Delete the entry with citation key ``key``. True if something was
    removed."""
    db = load_bib_file(path)
    if db is None:
        return False
    before = len(db.entries)
    db.entries = [e for e in db.entries if e.get("ID") != key]
    if len(db.entries) == before:
        return False
    _write_db(path, db)
    return True


def _write_db(path: Path, db: BibDatabase):
    # Never write our injected month macros back out as @string blocks (they
    # exist only so parsing month=June doesn't crash); this also scrubs any
    # that leaked into a file before this guard existed. User-defined
    # @strings are untouched.
    for k in MONTH_STRINGS:
        db.strings.pop(k, None)
    writer = BibTexWriter()
    writer.indent = "  "
    writer.order_entries_by = None  # preserve file order; tidy re-sorts anyway
    path.write_text(bibtexparser.dumps(db, writer))


# ---------------------------------------------------------------------------
# bibtex-tidy
# ---------------------------------------------------------------------------

def tidy_command() -> list[str] | None:
    exe = shutil.which("bibtex-tidy")
    if exe:
        return [exe]
    if shutil.which("npx"):
        return ["npx", "--yes", "bibtex-tidy"]
    return None


_MONTH_STRING_BLOCK = re.compile(
    r"@string\s*\{\s*(?:" + "|".join(MONTH_STRINGS) + r")\s*=",
    re.IGNORECASE,
)


def _scrub_month_strings(path: Path):
    """Remove orphan month @string blocks left by the pre-0.4 leak.
    bibtex-tidy itself preserves @strings, so tidy alone never cleans them."""
    try:
        if not _MONTH_STRING_BLOCK.search(path.read_text()):
            return
        db = load_bib_file(path)
        if db is not None:
            _write_db(path, db)  # _write_db drops the injected month macros
            _log("[bibcite] scrubbed leftover month @string blocks")
    except Exception as e:
        _log(f"[bibcite] month-string scrub skipped: {e}")


# One brace pair around the whole value: an organization, not a list of names.
_ORGANIZATION = re.compile(r"\{((?:[^{}]|\{[^{}]*\})*)\}")


def _organizations(db: BibDatabase) -> dict[str, str]:
    """{key: name} for the entries whose whole author is one organization."""
    found = {}
    for entry in db.entries:
        author = entry.get("author")
        whole = _ORGANIZATION.fullmatch(author.strip()) if isinstance(author, str) else None
        if whole:
            found[entry["ID"]] = " ".join(whole.group(1).split())
    return found


def _protect_organizations(path: Path, organizations: dict[str, str]) -> None:
    """Put back the braces that --strip-enclosing-braces takes from a corporate
    author along with those around titles: without them BibTeX reads "World
    Labs" as a person and prints "W. Labs"."""
    key, lines = "", path.read_text().split("\n")
    for i, line in enumerate(lines):
        if opening := re.match(r"@\w+\{(.+),$", line):
            key = opening.group(1).strip()
        elif stated := re.fullmatch(r"(\s*author\s*=\s*)\{(.*)\}(,?)", line):
            if " ".join(stated.group(2).split()) == organizations.get(key):
                lines[i] = f"{stated.group(1)}{{{{{stated.group(2)}}}}}{stated.group(3)}"
    path.write_text("\n".join(lines))


def run_tidy(path: Path) -> bool:
    _scrub_month_strings(path)
    cmd = tidy_command()
    if cmd is None:
        _log(
            "[bibcite] cannot run bibtex-tidy: neither bibtex-tidy nor npx was found; "
            "install Node.js/npm"
        )
        return False
    # Preserve user macros/concatenations while applying the same field policy
    # used by resolution and upgrade previews. Let tidy handle formatting.
    try:
        parser = _parser()
        parser.interpolate_strings = False
        db = bibtexparser.loads(path.read_text(), parser=parser)
        changed = False
        for entry in db.entries:
            before = dict(entry)
            clean_publication_fields(entry)
            changed = changed or entry != before
        if changed:
            _write_db(path, db)
        organizations = _organizations(db)
    except Exception as error:
        _log(f"[bibcite] cannot clean bibliography fields: {error}")
        return False
    proc = subprocess.run(
        cmd + [str(path)] + TIDY_ARGS, capture_output=True, text=True
    )
    if proc.returncode != 0:
        _log(f"[bibcite] bibtex-tidy failed:\n{proc.stderr.strip()}")
        return False
    if organizations:
        _protect_organizations(path, organizations)
    _log(f"[bibcite] bibtex-tidy: {proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else 'ok'}")
    return True


def key_after_tidy(path: Path, title: str, fallback_key: str) -> str:
    """bibtex-tidy --generate-keys rewrites keys; re-read the file to report
    the final key for the entry with this title."""
    db = load_bib_file(path)
    if db is None:
        return fallback_key
    if any(entry.get("ID") == fallback_key for entry in db.entries):
        return fallback_key
    ref = norm_title(title)
    for entry in db.entries:
        if norm_title(entry.get("title", "")) == ref:
            return entry["ID"]
    return fallback_key
