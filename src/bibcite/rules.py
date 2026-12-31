"""The citation key and preprint rules as one JSON document, for programs that
must agree with bibcite without running it on their entries (``bibcite rules``).

The key, team and preprint lists and patterns are the objects bibcite's own code
uses. The steps and examples are what a reader in another language needs beyond
them. tests/test_rules.py holds the values and examples to what bibcite does;
nothing checks the English of the steps.
"""

import sys
import unicodedata

from . import __version__, normalize
from .bibfile import _LINK_RE
from .documents import names

# Raised when a field changes meaning or goes away, so that a reader written for
# the older shape can refuse the file instead of misreading it.
FORMAT = 1

# What Python's \w, \s and ignored case mean, for engines where they differ.
_WORD = r"\p{L}\p{N}_"
_SPACE = r"\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
_I_VARIANTS = "\u0130\u0131"
_PATTERN_STEPS = [
    "Patterns are written for Python's re. They use \\w and \\s only inside [...]: before compiling one, put word in place of \\w and space in place of \\s. In JavaScript, compile with the u flag.",
    "Python's $ also matches before one final newline. Where $ means only the very end, drop one newline from the end of a text, if it has one, before testing it against a pattern, and keep the text itself as it was. In Python, test the text as it is.",
    "Where case is ignored, first read each character of i_variants as i, as Python does.",
    "Whitespace in the steps below, for splitting and trimming, means the characters in space.",
]

_KEY_STEPS = [
    "Take the field values without their outer braces or quotes. Use missing_author for an empty or absent author and missing_year for an empty or absent year.",
    "Split the trimmed author at author_separator, ignoring case, and take the first part.",
    "That part is one organization when it starts with '{' and the brace closing that one, counting every brace, escaped ones too, is its last character. Its name is the whole part, spelled.",
    "Otherwise split the trimmed author at person_separator, ignoring case, take the first part, trim it, then strip braces from both its ends. Spell what precedes its first comma, or without a comma its last whitespace-separated word.",
    "To spell a string: apply Unicode NFKD, replace each character found in letters, lowercase the ASCII letters and keep only a-z, 0-9 and _.",
    "An empty name is empty_name.",
    "The word is the first of the lowercased title's whitespace-separated words that, spelled, is neither empty nor in stopwords; else the first that is not empty; else empty_title.",
]

_ORGANIZATION_STEPS = [
    "This applies to an author list from an index such as arXiv, before the citation key is made. It does not apply to an entry somebody wrote.",
    "Split the authors at separator, matching case. Wrap a part in braces when team_word_pattern, ignoring case, or ai_pattern, matching case, matches it and it holds none of the characters in never_braced_with. Join the parts with ' and '.",
]

_PREPRINT_STEPS = [
    "A text names a preprint server when venue_pattern, ignoring case, matches anywhere in it.",
    "To ask whether the publication fields of an entry name a server, join its journal, booktitle and howpublished with spaces and remove every match of link_pattern first, so that a link to a server is not read as the venue. The preprint_venue examples answer this question. check and upgrade also count an entry as a preprint by its identifiers, links and type, which this file does not cover.",
    "To clean an entry's fields, test each value as it stands, links included: when journal or booktitle is set and names no server, drop a howpublished that names one, unless pubstate is preprint.",
]

_EXAMPLES = {
    # (author, year, title, key)
    "citation_key": [
        ("Ashish Vaswani and Noam Shazeer", "2017", "Attention Is All You Need", "vaswani2017attention"),
        ("Vaswani, Ashish and Shazeer, Noam", "2017", "Attention Is All You Need", "vaswani2017attention"),
        ("{Thinking Machines}", "2026", "Taming Reward Seeking", "thinkingmachines2026taming"),
        ("{World Labs}", "2025", "RTFM: A Real-Time Frame Model", "worldlabs2025rtfm"),
        ("{Gemini Team} and Rohan Anil", "2023", "Gemini: A Family of Highly Capable Multimodal Models", "geminiteam2023gemini"),
        ("Gemini Team and Rohan Anil", "2023", "Gemini: A Family of Highly Capable Multimodal Models", "team2023gemini"),
        ("{DeepSeek-AI}", "2024", "DeepSeek-V3 Technical Report", "deepseekai2024deepseekv3"),
        ("{Bill and Melinda Gates Foundation}", "2026", "Annual Letter", "bill2026annual"),
        ("{Ada} {Lovelace}", "1843", "Notes", "lovelace1843notes"),
        ("Søren Højmark", "2024", "The ß-Test", "hojmark2024sstest"),
        ("Aapo Hyvärinen", "2000", "Independent Component Analysis", "hyvarinen2000independent"),
        ("机器之心", "2026", "A Report", "anon2026report"),
        ("Alan Turing", "1950", "To Be or Not to Be", "turing1950to"),
        ("", "", "", "anonymousXXXXpaper"),
        ("Ada Lovelace\x1cand Alan Turing", "1950", "Notes", "lovelace1950notes"),
    ],
    # (authors as an index lists them, authors as bibcite writes them)
    "organization": [
        ("Gemini Team and Rohan Anil", "{Gemini Team} and Rohan Anil"),
        ("DeepSeek-AI and Aixin Liu", "{DeepSeek-AI} and Aixin Liu"),
        ("William Press and George Berkeley", "William Press and George Berkeley"),
        ("Google, Inc.", "Google, Inc."),
        ("Gemini Team\n", "{Gemini Team\n}"),
        ("Gemini Team\n\n", "Gemini Team\n\n"),
        ("M\u00e9AI and Ada Lovelace", "M\u00e9AI and Ada Lovelace"),
    ],
    # (venue, names a preprint server)
    "preprint_venue": [
        ("arXiv preprint arXiv:1706.03762", True),
        ("CoRR abs/2401.12345", True),
        ("PsyArXiv", True),
        ("SSRN Electronic Journal", True),
        ("Research Square preprint", True),
        ("Corr. Sci.", False),
        ("Corrosion Science", False),
        ("Advances in Neural Information Processing Systems", False),
        (r"\url{https://arxiv.org/abs/1706.03762}", False),
        ("https://arxiv.org/abs/1706.03762", False),
        ("https://example.org\x1carXiv", True),
        ("Corr\u00e9lation", False),
        ("Corr\u0301", True),
        ("CoRR\n", True),
        ("arX\u0131v:1706.03762", True),
    ],
}


def _letters() -> dict[str, str]:
    """Every character NFKD leaves alone that ``fold_ascii`` spells in ASCII,
    as this Python's Unicode database knows them."""
    return {
        c: spelled
        for c in map(chr, range(128, sys.maxunicode + 1))
        if (spelled := normalize._plain_letter(c)) != c
        and unicodedata.normalize("NFKD", c) == c
    }


def rules() -> dict:
    return {
        "format": FORMAT,
        "bibcite": __version__,
        # letters can gain entries on a Python with a newer database.
        "unicode": unicodedata.unidata_version,
        "patterns": {
            "steps": _PATTERN_STEPS,
            "word": _WORD,
            "space": _SPACE,
            "i_variants": _I_VARIANTS,
        },
        "citation_key": {
            "steps": _KEY_STEPS,
            "template": normalize.KEY_TEMPLATE,
            "author_separator": normalize.AUTHOR_SEPARATOR,
            "person_separator": normalize.PERSON_SEPARATOR,
            "missing_author": normalize.NO_AUTHOR,
            "missing_year": normalize.NO_YEAR,
            "empty_name": normalize.NO_NAME,
            "empty_title": normalize.NO_TITLE_WORD,
            "stopwords": sorted(normalize.ENGLISH_STOPWORDS),
            "letters": _letters(),
        },
        "organization": {
            "steps": _ORGANIZATION_STEPS,
            "separator": normalize.AUTHOR_SEPARATOR,
            "team_word_pattern": names._TEAM_WORD.pattern,
            "ai_pattern": names._AI_TEAM.pattern,
            "never_braced_with": names._NEVER_BRACED_WITH,
        },
        "preprint": {
            "steps": _PREPRINT_STEPS,
            "venue_pattern": normalize.PREPRINT_VENUE_PATTERN,
            "link_pattern": _LINK_RE.pattern,
        },
        "examples": {
            "citation_key": [
                dict(zip(("author", "year", "title", "key"), case))
                for case in _EXAMPLES["citation_key"]
            ],
            "organization": [
                dict(zip(("authors", "braced"), case)) for case in _EXAMPLES["organization"]
            ],
            "preprint_venue": [
                dict(zip(("venue", "preprint"), case)) for case in _EXAMPLES["preprint_venue"]
            ],
        },
    }
