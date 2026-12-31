"""Telling people from organizations, and reading lists of authors."""

import re
import unicodedata
from urllib.parse import urlsplit

from ..normalize import AUTHOR_SEPARATOR
from .tex import to_tex

_ORG_WORDS = frozenset(
    """team teams lab labs laboratory laboratories research university institute
    institution inc llc ltd corp corporation company foundation group ai project
    community collective association committee consortium organization
    organisation college school department center centre blog staff editors
    editorial news press society agency ministry council podcast magazine
    journal network intelligence technologies systems software contributors
    authors studio google microsoft openai anthropic nvidia deepmind amazon
    alibaba bytedance tencent baidu huawei stanford berkeley princeton harvard
    oxford tsinghua peking""".split()
)
# Capitalized pairs that stand under a title and are no one's name.
_NOT_NAMES = frozenset(
    """report technical paper draft preprint version appendix supplementary
    material card model models system whitepaper introduction abstract overview
    learning summary contents city park valley francisco york angeles kong view
    alto states kingdom korea zealand science sciences engineering mathematics
    input output updated published""".split()
)
# "The Decade Ahead" under a title is a subtitle.
_OPENS_A_PHRASE = frozenset(
    "the our your this these those how why what when where who which toward towards about".split()
)
_ROLE_WORDS = re.compile(
    r"\b(?:chief|founder|co-?founder|scientist|officer|engineer|professor|"
    r"director|head|president|lead|editor|researcher|student|manager|writer|"
    r"reporter|ceo|cto|phd)\b",
    re.I,
)
_GENERIC_LABELS = frozenset(
    """github gitlab io com org net edu gov ai dev co uk cn blog blogs news www
    docs pages medium substack me app xyz info ac assets cdn static files
    media""".split()
)
_PARTICLES = frozenset(
    "de da di del della van von der den la las los le el al bin ibn ben du dos das ter ten zu af".split()
)
_CJK = re.compile(r"[\u3400-\u9fff\uac00-\ud7af\u3040-\u30ff]")
_CJK_NAME = re.compile(r"[\u3400-\u9fff\uac00-\ud7af]{2,4}|[\u3040-\u30ff\u3400-\u9fff]{2,8}")
_BYLINE = re.compile(
    r"^\s*(?:(?:written|posted|published)\s+by|by|authors?|words by|作者|撰文|文)\s*[:：|]?\s+",
    re.I,
)
# Marks that tie an author to a footnote or an affiliation: "Wang1,2", "He *".
_MARKS = re.compile(r"(?<=[^\W\d_])(?:[^\w.'’()-]|\s|\d)*[^\s\w.'’()&,;:-][\d,\s]*|(?<=[^\W\d_])\s*\d[\d,\s]*$")


def plain_key(text: str) -> str:
    """Letters and digits of any script, for comparing two spellings.

    ``norm_title`` keeps ASCII alone, which would reduce a Chinese title to
    whatever Latin word it happens to contain.
    """
    text = unicodedata.normalize("NFKD", text)
    return "".join(
        c for c in text.casefold() if c.isalnum() and not unicodedata.combining(c)
    )


_DEGREE = re.compile(r",?\s+(?:Ph\.?\s?D|M\.?D|M\.?Sc|B\.?Sc)\.?$", re.I)
_SITE_ENDING = re.compile(
    r"(?:['’]s)?\s+(?:personal\s+)?(?:blog|weblog|website|web\s?site|home\s?page|site)$", re.I
)


def host_label(url: str) -> str:
    """The part of a web address that names its owner: "worldlabs" in
    www.worldlabs.ai, "karpathy" in karpathy.github.io."""
    host = (urlsplit(url).hostname or "").lower()
    labels = [label for label in host.split(".") if label]
    named = [label for label in labels if label not in _GENERIC_LABELS]
    return named[0] if named else (labels[0] if labels else "")


def names_host(text: str, url: str) -> bool:
    """ "World Labs" on worldlabs.ai, "Ricursive Intelligence" on ricursive.com."""
    key = plain_key(text)
    labels = [plain_key(p) for p in (urlsplit(url).hostname or "").split(".")]
    return len(key) >= 3 and any(
        len(label) >= 3 and label not in _GENERIC_LABELS and (label in key or key in label)
        for label in labels
    )


def site_owner(site: str) -> str:
    """ "Andrej Karpathy blog" and "Simon Willison's Weblog" are named after
    whoever writes them."""
    return _SITE_ENDING.sub("", site.strip()) or site


def clean_name(name: str) -> str:
    name = re.sub(r"\S+@\S+", " ", name)
    name = _DEGREE.sub("", name.strip())
    if not _CJK.search(name):
        name = _MARKS.sub(" ", name)
    return " ".join(name.split()).strip(" ,;:·|-–—")


def is_organization(name: str, site: str = "") -> bool:
    # A personal site is named after its author, so a full personal name stays
    # a person even when the site carries it.
    if site and plain_key(name) == plain_key(site) and not is_person(name):
        return True
    words = re.findall(r"[^\W\d_]+", name)
    # "Ai" is a family name, "AI" is not.
    return any(w.lower() in _ORG_WORDS for w in words if w != "Ai")


# Nobody's family name, so safe to act on in an index's list of people, where
# the wider _ORG_WORDS would brace William Press and George Berkeley.
# Two patterns, not one with a scoped (?i:...), which older JavaScript engines
# cannot compile; rules.py hands both to other programs.
_TEAM_WORD = re.compile(
    r"(?:^|[^\w])(?:teams?|labs?|laboratory|collaboration|consortium|contributors|group|"
    r"organi[sz]ation|committee|foundation|university|institute|inc)\.?$",
    re.I,
)
# "Ai" is a family name, "AI" is not.
_AI_TEAM = re.compile(r"(?:^|[^\w])AI\.?$")


# A brace shows the name is grouped already, a comma that it is "Last, First".
_NEVER_BRACED_WITH = "{,"


def brace_collectives(authors: str) -> str:
    """An index's author field, with the teams and institutions in it braced."""
    return " and ".join(
        "{" + n + "}"
        if not any(c in n for c in _NEVER_BRACED_WITH)
        and (_TEAM_WORD.search(n) or _AI_TEAM.search(n))
        else n
        for n in re.split(AUTHOR_SEPARATOR, authors)
    )


def _shortens(name: str, site: str) -> bool:
    """ "Thinking Machines" on the site of Thinking Machines Lab."""
    owner = site_owner(site)
    words = name.casefold().split()
    return (
        len(words) >= 2
        and is_organization(owner)
        and owner.casefold().split()[: len(words)] == words
    )


def is_site_person(name: str, site: str, people: frozenset[str]) -> bool:
    """Whether the name of a site, standing in for its author, is one person's.

    "Thinking Machines" has the shape of a full name, so the shape is not
    enough: the site has to call itself somebody's blog, declare that person,
    or write an initial.
    """
    return is_person(name) and (
        name != site.strip()
        or plain_key(name) in people
        or re.search(r"(?<!\S)[^\W\d_]\.(?!\S)", name) is not None
    )


def is_person(name: str) -> bool:
    """Whether a piece of visible text reads as one person's full name."""
    if _CJK.search(name):
        return bool(_CJK_NAME.fullmatch(name))
    words = name.split()
    if not 2 <= len(words) <= 5 or len(name) > 60 or is_organization(name):
        return False
    if re.search(r"[\d@/:!?&\"“”()\[\]{}]", name) or _ROLE_WORDS.search(name):
        return False
    if words[0].lower() in _OPENS_A_PHRASE:
        return False
    if any(w.lower().strip(".,") in _NOT_NAMES for w in words):
        return False
    for word in words[1:-1]:
        if word.lower() in _PARTICLES:
            continue
        if not word[:1].isupper():
            return False
    return words[0][:1].isupper() and words[-1][:1].isupper()


def split_people(text: str) -> list[str]:
    """The names in a metadata value that may hold one or several."""
    text = " ".join(text.split())
    if ";" in text:
        parts = text.split(";")
    else:
        parts = [
            piece
            for chunk in re.split(r",?\s+(?:and|&)\s+|\s*[、，]\s*", text)
            for piece in _split_commas(chunk)
        ]
    return [name for name in (clean_name(p) for p in parts) if name]


def _split_commas(chunk: str) -> list[str]:
    parts = [p.strip() for p in chunk.split(",") if p.strip()]
    # "Held, Will" is one person written last name first; "Will Held, Larry
    # Dial" is two.
    if len(parts) == 2 and any(len(p.split()) == 1 for p in parts):
        if not is_organization(parts[1]) and not is_organization(parts[0]):
            return [chunk]
    return parts


def people_in_byline(text: str) -> list[str]:
    """The people at the start of a visible byline.

    What follows the names, such as a job title, an employer or a date, ends
    the list; a first word that is no name means there is no byline here.
    """
    body = _BYLINE.sub("", text)
    body = re.split(r"\s[|·•–—]\s|\s+(?:on|in|at|for|from)\s", body)[0]
    names: list[str] = []
    for part in re.split(r"\s*[,;、，]\s*(?:and\s+)?|\s+(?:and|&)\s+", body):
        name = clean_name(part).rstrip(".") if part else ""
        if not is_person(name):
            break
        names.append(name)
    return names


def starts_as_byline(text: str) -> bool:
    return bool(_BYLINE.match(text))


def braced(name: str) -> str:
    """An organization, so written that no style reads its last word as a
    surname."""
    return "{" + to_tex(name.strip("{} ")) + "}"


def bibtex_name(name: str, site: str = "", organizations: frozenset[str] = frozenset()) -> str:
    """A name shown on a page, as BibTeX wants it."""
    name = name.strip()
    if name.startswith("{") and name.endswith("}"):
        return name
    if (
        " " not in name
        or is_organization(name, site)
        or _shortens(name, site)
        or plain_key(name) in organizations
    ):
        return braced(name)
    return to_tex(name)


def bibtex_authors(raw: str, site: str = "", organizations: frozenset[str] = frozenset()) -> str:
    """The author field of a document's own BibTeX, with two common slips
    mended: names joined by commas, and an organization left unbraced."""
    raw = " ".join(raw.split())
    if not re.search(r"\sand\s", raw) and raw.count(",") >= 1 and "{" not in raw:
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if len(parts) >= 2 and all(len(p.split()) >= 2 for p in parts):
            raw = " and ".join(parts)
    names = re.split(r"\s+and\s+", raw)
    return " and ".join(
        "{" + n + "}"
        if "{" not in n
        and "," not in n
        and (is_organization(n) or _shortens(n, site) or plain_key(n) in organizations)
        else n
        for n in names
    )
