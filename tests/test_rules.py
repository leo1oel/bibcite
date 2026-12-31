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

from bibcite.bibfile import _names_preprint
from bibcite.cli import main
from bibcite.documents.names import brace_collectives
from bibcite.normalize import make_key


class Reader:
    def __init__(self, rules):
        self.patterns = rules["patterns"]
        self.key_rules = rules["citation_key"]
        self.organization = rules["organization"]
        self.preprint = rules["preprint"]

    def compiled(self, pattern, flags=0):
        # Python's own \w is what `word` stands for, so it stays.
        return re.compile(pattern.replace(r"\s", self.patterns["space"]), flags)

    def read(self, text, ignoring_case=False):
        """The text as a pattern is tested against it."""
        if ignoring_case:
            text = text.translate({ord(c): "i" for c in self.patterns["i_variants"]})
        # Python's $ already passes over a final newline, so none is dropped.
        return text

    def split(self, pattern, text, flags=0):
        return self.compiled(pattern, flags).split(text)

    def spell(self, text):
        letters = self.key_rules["letters"]
        folded = "".join(letters.get(c, c) for c in unicodedata.normalize("NFKD", text))
        lowered = "".join(c.lower() if c.isascii() else c for c in folded)
        return re.sub(r"[^a-z0-9_]", "", lowered)

    def key(self, author, year, title):
        r = self.key_rules
        author = (author or r["missing_author"]).strip()
        first = self.split(r["author_separator"], author, re.I)[0]
        if first.startswith("{") and self._end_of_group(first) == len(first) - 1:
            name = first
        else:
            first = self.split(r["person_separator"], author, re.I)[0].strip().strip("{}")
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
            if (
                self.compiled(r["team_word_pattern"], re.I).search(self.read(n, ignoring_case=True))
                or self.compiled(r["ai_pattern"]).search(self.read(n))
            )
            and not set(n) & set(r["never_braced_with"])
            else n
            for n in self.split(r["separator"], authors)
        )

    def names_preprint(self, venue):
        venue = self.compiled(self.preprint["link_pattern"]).sub("", venue)
        pattern = self.compiled(self.preprint["venue_pattern"], re.I)
        return bool(pattern.search(self.read(venue, ignoring_case=True)))


@pytest.fixture
def document(capsys):
    assert main(["rules"]) == 0
    return json.loads(capsys.readouterr().out)


def test_every_example_is_what_bibcite_and_a_reader_of_the_file_give(document):
    reader, examples = Reader(document), document["examples"]
    for section in ("patterns", "citation_key", "organization", "preprint"):
        assert document[section]["steps"], section
    for name in ("citation_key", "organization", "preprint_venue"):
        assert examples[name], name
    # Asked for: the examples include the whole-organization-name rule.
    assert ("{Thinking Machines}", "thinkingmachines2026taming") in {
        (case["author"], case["key"]) for case in examples["citation_key"]
    }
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
        assert _names_preprint({"howpublished": case["venue"]}) is case["preprint"], case


# The reader takes Python's \w for the file's `word`, so what another engine is
# told to put there is held to it here, character by character.
def test_the_file_states_what_pythons_classes_hold(document):
    assert document["patterns"]["word"] == r"\p{L}\p{N}_"
    every = "".join(map(chr, range(sys.maxunicode + 1)))
    letters_and_numbers = [c for c in every if c == "_" or unicodedata.category(c)[0] in "LN"]
    assert re.findall(r"[\w]", every) == letters_and_numbers
    assert re.findall(f"[{document['patterns']['space']}]", every) == re.findall(r"[\s]", every)
    read_as_i = [c for c in every if c not in "iI" and re.fullmatch("i", c, re.I)]
    assert read_as_i == list(document["patterns"]["i_variants"])


# Asked for: a reader gets bibcite's answers. Every character, at each place
# where a pattern turns on what kind of character stands there.
def test_the_reader_answers_alike_next_to_every_character(document):
    reader = Reader(document)
    wrong = []
    for code in range(sys.maxunicode + 1):
        c = chr(code)
        for venue in (f"{c}corr", f"corr{c}", f"arx{c}v", f"{c}srn", f"www.x{c}arxiv"):
            if reader.names_preprint(venue) is not _names_preprint({"journal": venue}):
                wrong.append(venue)
        for name in (f"x{c}AI", f"{c}nc", f"x Lab{c}", f"A{c}and B Team"):
            if reader.braced(name) != brace_collectives(name):
                wrong.append(name)
        author = f"Ada Byron{c}and Alan Turing"
        if reader.key(author, "2026", "Looms") != make_key(author, "2026", "Looms"):
            wrong.append(author)
    assert wrong == []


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
        assert reader.names_preprint(venue) is _names_preprint({"journal": venue}), venue
