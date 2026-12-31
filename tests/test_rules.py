"""The rules file other programs read in place of copying bibcite's rules.

Asked for: one generated file states the citation key rules and the preprint
list with input and result examples, so another program can read it, and
bibcite's own results do not change. ``Reader`` below is such a program: it
knows the file and its written steps, and none of bibcite's code.
"""

import json
import random
import re
import sys
import unicodedata

import pytest

from bibcite.cli import main
from bibcite.documents.names import brace_collectives
from bibcite.normalize import make_key, names_preprint_server


class Reader:
    def __init__(self, rules):
        self.key_rules = rules["citation_key"]
        self.organization = rules["organization"]
        self.preprint = rules["preprint"]

    def spell(self, text):
        letters = self.key_rules["letters"]
        folded = "".join(letters.get(c, c) for c in unicodedata.normalize("NFKD", text))
        lowered = "".join(c.lower() if c.isascii() else c for c in folded)
        return re.sub(r"[^a-z0-9_]", "", lowered)

    def key(self, author, year, title):
        r = self.key_rules
        author = (author or r["missing_author"]).strip()
        first = re.split(r["author_separator"], author, flags=re.I)[0]
        if first.startswith("{") and self._end_of_group(first) == len(first) - 1:
            name = first
        else:
            first = re.split(r["person_separator"], author, flags=re.I)[0].strip().strip("{}")
            words = first.split()
            name = first.split(",")[0] if "," in first else (words[-1] if words else "")
        spelled = [s for s in map(self.spell, title.lower().split()) if s]
        meaningful = [s for s in spelled if s not in r["stopwords"]]
        return r["template"].format(
            name=self.spell(name) or r["empty_name"],
            year=year or r["missing_year"],
            word=(meaningful or spelled or [r["empty_title"]])[0],
        )

    @staticmethod
    def _end_of_group(text):
        depth = 0
        for i, c in enumerate(text):
            depth += {"{": 1, "}": -1}.get(c, 0)
            if c == "}" and depth == 0:
                return i
        return -1

    def braced(self, authors):
        r = self.organization
        return " and ".join(
            "{" + n + "}"
            if re.search(r["team_pattern"], n) and not set(n) & set(r["never_braced_with"])
            else n
            for n in re.split(r["separator"], authors)
        )

    def names_preprint(self, venue):
        venue = re.sub(self.preprint["link_pattern"], "", venue)
        return bool(re.search(self.preprint["venue_pattern"], venue, re.I))


@pytest.fixture
def document(capsys):
    assert main(["rules"]) == 0
    return json.loads(capsys.readouterr().out)


def test_every_example_is_what_bibcite_and_a_reader_of_the_file_give(document):
    reader, examples = Reader(document), document["examples"]
    for case in examples["citation_key"]:
        given = (case["author"], case["year"], case["title"])
        assert reader.key(*given) == case["key"], case
        author = case["author"] or "anonymous"
        assert make_key(author, case["year"] or "XXXX", case["title"]) == case["key"], case
    for case in examples["organization"]:
        assert reader.braced(case["authors"]) == case["braced"], case
        assert brace_collectives(case["authors"]) == case["braced"], case
    for case in examples["preprint_venue"]:
        assert reader.names_preprint(case["venue"]) is case["preprint"], case
        # bibcite takes links out of a venue before it asks.
        venue = re.sub(document["preprint"]["link_pattern"], "", case["venue"])
        assert names_preprint_server(venue) is case["preprint"], case


def test_the_reader_spells_every_character_as_bibcite_does(document):
    reader = Reader(document)
    wrong = []
    for code in range(sys.maxunicode + 1):
        if 0xD800 <= code <= 0xDFFF:
            continue
        c = chr(code)
        author, title = f"Ab{c}cd", f"x{c}y study"
        if reader.key(author, "2026", title) != make_key(author, "2026", title):
            wrong.append(hex(code))
    assert wrong == []


# Pieces of real author fields and titles, with those the steps turn on.
PIECES = [
    "Ashish", "Vaswani", "Højmark", "Hyvärinen", "Łukasz", "Weiß", "机器之心", "DeepSeek-AI",
    "Gemini", "Team", "team", "Lab", "AI", "OpenAI", "Inc.", "Jr", "R&D", "the", "To", "of",
    "and", "And", "AND", "&", ",", ",", "{", "{", "}", "}", "}", r"{\O}", r'\"o', ":", "-", "_", "2",
]


def _text(random_):
    words = random_.choices(PIECES, k=random_.randint(0, 7))
    return "".join(w + random_.choice([" ", " ", " ", "", "\n"]) for w in words)


def test_the_reader_keys_and_braces_as_bibcite_does(document):
    reader = Reader(document)
    random_ = random.Random(20261231)
    for _ in range(20000):
        author, year, title = _text(random_), random_.choice(["2026", ""]), _text(random_)
        expected = make_key(author or "anonymous", year or "XXXX", title)
        assert reader.key(author, year, title) == expected, (author, year, title)
        assert reader.braced(author) == brace_collectives(author), author


VENUE_PIECES = [
    "arXiv", "ARXIV", "PsyArXiv", "bioRxiv", "medRxiv", "ChemRxiv", "SSRN", "preprint",
    "CoRR", "Corr", "Corrosion", "Science", "Nature", ".", " ", " ", "\n", "-", "/",
    r"\url{", "https://", "www.", "arxiv.org/abs/1706.03762", "{", "}",
]


def test_the_reader_finds_preprint_venues_as_bibcite_does(document):
    reader = Reader(document)
    random_ = random.Random(20261231)
    for _ in range(20000):
        venue = "".join(random_.choices(VENUE_PIECES, k=random_.randint(0, 5)))
        stripped = re.sub(document["preprint"]["link_pattern"], "", venue)
        assert reader.names_preprint(venue) is names_preprint_server(stripped), venue
