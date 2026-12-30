"""Rules about cited web pages and PDFs that hold in every case, tried in
every case up to a stated bound.

Intent, from the change request:
- adding an address again never puts a worse value over one that is there:
  what cannot be read is kept, what differs is listed, not overwritten, and
  the caller can tell "not read", "read" and "conflict" apart;
- every field is either filled with its source or listed as missing with the
  places that were checked, and nothing is guessed.
"""

import itertools
import json

import pytest

from bibcite import resolve
from bibcite.bibfile import load_bib_file
from bibcite.cli import main
from bibcite.documents.evidence import Document, Found
from bibcite.documents.lookup import year_between

ADDRESS = "https://lab.example.org/notes/engines"
# For each fact: what the page gives, the same thing as a person may have
# written it, and something else.
VALUES = {
    "title": ("Notes on R&D Engines", r"{Notes} on {R}\&D engines", "Notes on Looms"),
    "author": ("Ada Lovelace and Mary Somerville", "Lovelace, A. and Somerville, Mary", "{Lab}"),
    "year": ("2024", "2024", "2023"),
}
WRITTEN = {**{name: v[0] for name, v in VALUES.items()}, "title": r"Notes on R\&D Engines"}
IN_FILE = ("nothing", "same", "other")
ON_PAGE = {
    "title": ("value",),
    "author": ("nothing", "site", "value"),
    "year": ("nothing", "value"),
}
SITE = "{Example Lab}"


def page(author: str, year: str) -> Document:
    document = Document(url=ADDRESS, site="Example Lab")
    document.fill("title", Found(VALUES["title"][0], "title tag", ADDRESS))
    if author != "nothing":
        site = author == "site"
        value = SITE if site else VALUES["author"][0]
        document.fill("author", Found(value, "byline", ADDRESS, stand_in=site))
    if year != "nothing":
        document.fill("year", Found(VALUES["year"][0], "date line", ADDRESS))
    for name in document.missing:
        document.note((name,), "text around the title", "not there", ADDRESS)
    return document


def test_adding_an_address_again_loses_nothing(monkeypatch, capsys, tmp_path):
    """All 162 pairs of a file's state and a page's state, each with and
    without --replace. The expected file is worked out from the rule, field
    by field, not by the code under test."""
    path = tmp_path / "refs.bib"
    states = itertools.product(
        IN_FILE, IN_FILE, IN_FILE, ON_PAGE["author"], ON_PAGE["year"], (False, True)
    )
    tried = 0
    for *held, author, year, replace in states:
        tried += 1
        file = {
            name: "" if state == "nothing" else VALUES[name][IN_FILE.index(state)]
            for name, state in zip(VALUES, held)
        }
        lines = "".join(f"  {name} = {{{value}}},\n" for name, value in file.items() if value)
        path.write_text(
            f"@article{{other, title = {{Looms}}, author = {{Jacquard, J.}}, year = {{1804}}}}\n\n"
            f"@misc{{mine,\n{lines}  url = {{{ADDRESS}/}},\n  note = {{Read twice}},\n"
            "  keywords = {evals}\n}\n"
        )
        monkeypatch.setattr(resolve, "read_document", lambda url, pdf: page(author, year))
        options = ["--replace"] if replace else []
        code = main(["add", "--no-tidy", str(path), ADDRESS, *options])
        report = json.loads(capsys.readouterr().out)
        after = {e["ID"]: e for e in load_bib_file(path).entries}

        case = (dict(zip(VALUES, held)), author, year, replace)
        assert code == 0 and report["key"] == "mine", case
        assert list(after) == ["other", "mine"], case
        assert after["other"]["title"] == "Looms" and len(after["other"]) == 5, case
        assert after["mine"]["note"] == "Read twice", case
        assert after["mine"]["keywords"] == "evals", case
        for name, state, shown in zip(VALUES, held, ("value", author, year)):
            field = report["evidence"]["fields"][name]
            now = after["mine"].get(name, "")
            conflict = name in [c["field"] for c in report["conflicts"]]
            if state == "nothing":
                expected = {"nothing": "", "site": SITE, "value": WRITTEN[name]}[shown]
                status = "not_read" if shown == "nothing" else "read"
            elif shown in ("nothing", "site"):
                expected, status = file[name], "not_read"
            elif state == "other" and not replace:
                expected, status = file[name], "conflict"
            else:
                expected = WRITTEN[name] if state == "other" else file[name]
                status = "read"
            assert (now, field["status"], conflict) == (expected, status, status == "conflict"), (
                name,
                case,
            )
            assert field.get("in_file", "") == file[name], (name, case)
            assert (name in report["missing"]) == (now == ""), (name, case)
            assert field.get("source") if status != "not_read" else field["checked"], (name, case)
    assert tried == 324


def test_a_year_is_inferred_only_when_nothing_else_is_possible():
    """Every choice of up to two dates before and two after a publication,
    out of the eight half-years from 2022 to 2025."""
    halves = [f"{year}-{month}" for year in range(2022, 2026) for month in ("03", "09")]
    choices = [c for n in range(3) for c in itertools.combinations(halves, n)]
    for before, after in itertools.product(choices, choices):
        possible = {
            half[:4]
            for half in halves
            if all(b <= half for b in before) and all(half <= a for a in after)
        }
        certain = possible.pop() if before and after and len(possible) == 1 else ""
        assert year_between(list(before), list(after)) == certain, (before, after)


@pytest.mark.parametrize(
    ("url", "needs"),
    [
        ("https://www.ricursive.com/ripple", {"year": "algolia"}),
        (
            "https://microsoft.ai/pdf/Frontier-Pre-training-at-Microsoft-AI.pdf",
            {"year": "sitemap"},
        ),
        (
            "https://kevinroose.substack.com/api/v1/file/7087c3ff-0f96-4e38-9e7e-1d0be092d61a.pdf",
            {"title": "/feed", "author": "/feed", "year": "/feed"},
        ),
    ],
)
def test_each_fact_has_a_source_or_a_list_of_places_checked(saved_web, capsys, url, needs):
    """The three documents that leave something out, with every combination of
    the public sources answering or gone."""
    sources = ("/feed", "sitemap", "algolia", "huggingface")
    everything = dict(saved_web.files)
    for gone in itertools.product((False, True), repeat=len(sources)):
        missing_sources = [s for s, is_gone in zip(sources, gone) if is_gone]
        saved_web.files = dict(everything)
        if missing_sources:
            saved_web.forget(*missing_sources)
        main(["get", "--json", url])
        report = json.loads(capsys.readouterr().out)
        expected = [n for n in ("title", "author", "year") if needs.get(n) in missing_sources]
        assert report["missing"] == expected, missing_sources
        for name in ("title", "author", "year"):
            field = report["evidence"]["fields"][name]
            if name in expected:
                assert field["status"] == "not_read" and "value" not in field
                assert field["checked"] and all(c["place"] and c["result"] for c in field["checked"])
                assert f"{name} = " not in report.get("bibtex", "")
            else:
                assert field["status"] == "read" and field["value"]
                assert field["source"] and field["url"] and field["from"]
