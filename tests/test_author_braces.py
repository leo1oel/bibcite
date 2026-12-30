"""Braces around the names of organizations."""

from itertools import product

from bibcite.documents.names import braced
from bibcite.normalize import make_key
from bibcite.resolve import _arxiv_only_entry, _finalize
from bibcite.sources import ArxivMeta


# Asked for: every organization written as an author is braced, and no person
# is; its key spells the whole name. The names are arXiv's record of
# 2312.11805, cut short.
def test_a_team_in_an_index_record_is_braced_and_keyed_by_its_whole_name():
    meta = ArxivMeta(
        arxiv_id="2312.11805",
        title="Gemini: A Family of Highly Capable Multimodal Models",
        authors=["Gemini Team", "Rohan Anil", "Andrew M. Dai"],
        year="2023",
        abs_url="https://arxiv.org/abs/2312.11805",
    )
    entry = _finalize(_arxiv_only_entry(meta), meta)
    assert entry["author"] == "{Gemini Team} and Rohan Anil and Andrew M. Dai"
    assert entry["ID"] == "geminiteam2023gemini"


# Words that real names are made of, with those a key or a list could trip on,
# each with the letters it puts in a key.
WORDS = {
    "Thinking": "thinking",
    "Machines": "machines",
    "Team": "team",
    "and": "and",
    "&": "",
    "Inc.": "inc",
    "Jr": "jr",
    "Højmark": "hojmark",
    "DeepSeek-AI": "deepseekai",
    "机器之心": "",
    "Acme,": "acme",
    "R&D": "rd",
}


# Asked for: a braced organization is keyed by its whole name. Every name of up to four of these words, alone and before a second author.
def test_a_braced_name_is_spelled_whole_in_the_key():
    for size in range(1, 5):
        for words in product(WORDS, repeat=size):
            # An "and" between words parts two authors.
            if "and" in words[1:-1]:
                continue
            author = braced(" ".join(words).strip(" ,"))
            spelled = "".join(WORDS[w] for w in words) or "anon"
            for rest in ("", " and Ada Lovelace"):
                key = make_key(author + rest, "2026", "Looms")
                assert key == f"{spelled}2026looms", author + rest


# Asked for: only one brace group around the whole first author is an
# organization.
def test_braces_that_do_not_enclose_the_whole_name_key_as_a_person():
    assert make_key("{Bill and Melinda Gates Foundation}", "2026", "Looms") == "bill2026looms"
    assert make_key("{Ada} {Lovelace}", "2026", "Looms") == "lovelace2026looms"
    assert make_key(r"{\O}rsted Hans", "2026", "Looms") == "hans2026looms"
