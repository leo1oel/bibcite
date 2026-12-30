"""Braces around the names of organizations."""

from itertools import product

from bibcite.documents.names import braced
from bibcite.documents.tex import to_tex
from bibcite.normalize import make_key
from bibcite.resolve import _arxiv_only_entry, _finalize
from bibcite.sources import ArxivMeta


# Asked for: every organization written as an author is braced, and no person
# is. The names are arXiv's record of 2312.11805, cut short.
def test_a_team_in_an_index_record_is_braced_and_the_key_stays():
    meta = ArxivMeta(
        arxiv_id="2312.11805",
        title="Gemini: A Family of Highly Capable Multimodal Models",
        authors=["Gemini Team", "Rohan Anil", "Andrew M. Dai"],
        year="2023",
        abs_url="https://arxiv.org/abs/2312.11805",
    )
    entry = _finalize(_arxiv_only_entry(meta), meta)
    assert entry["author"] == "{Gemini Team} and Rohan Anil and Andrew M. Dai"
    assert entry["ID"] == "team2023gemini"


# Words that real names are made of, with those a key or a list could trip on.
WORDS = ["Thinking", "Machines", "Team", "and", "&", "Inc.", "Jr", "Højmark", "DeepSeek-AI", "机器之心", "Acme,", "R&D"]


# Asked for: bracing a name does not change the citation key. Every name of up
# to four of these words, alone and before a second author.
def test_braces_never_change_the_key():
    for size in range(1, 5):
        for words in product(WORDS, repeat=size):
            name = " ".join(words).strip(" ,")
            for rest in ("", " and Ada Lovelace"):
                plain = make_key(to_tex(name) + rest, "2026", "Looms")
                assert make_key(braced(name) + rest, "2026", "Looms") == plain, name + rest
