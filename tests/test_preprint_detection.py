"""``check`` and ``upgrade`` report preprints, not everything without a venue."""

import json

import httpx
import pytest

from bibcite import cli, sources

# Each is (type, fields) for an entry that names no preprint.
NOT_PREPRINTS = {
    "blog": ("misc", r"howpublished={\url{https://www.dwarkesh.com/p/x}}, url={https://www.dwarkesh.com/p/x}"),
    "report": ("techreport", "url={https://example.org/report.pdf}, institution={Lab}"),
    "report-without-link": ("techreport", "institution={Lab}"),
    "link-in-note": ("misc", r"note={\url{https://example.org/post}}"),
    "address-mentions-preprint": ("misc", r"howpublished={\url{https://example.org/why-preprint}}"),
    "address-mentions-arxiv": ("misc", "url={https://example.org/arxiv-2301.12345-explained}"),
    "lookalike-host": ("misc", "url={https://notarxiv.org/abs/x}"),
    "thesis": ("phdthesis", "school={MIT}"),
    "book": ("book", "publisher={MIT Press}"),
    "corrosion-journal": ("article", "journal={Corrosion Science}"),
    "corrosion-journal-abbreviated": ("article", "journal={Corr. Sci.}"),
}

# Each is (type, fields, what the check notice calls it).
PREPRINTS = {
    "arxiv-eprint": ("misc", "eprint={2301.12345}, archiveprefix={arXiv}", "arXiv preprint"),
    "arxiv-old-id": ("misc", "eprint={hep-th/9901001}, archiveprefix={arXiv}", "arXiv preprint"),
    "arxiv-url": ("misc", "url={https://arxiv.org/abs/2301.12345}", "arXiv preprint"),
    "arxiv-link-in-howpublished": ("misc", r"howpublished={\url{arxiv.org/abs/2301.12345}}", "arXiv preprint"),
    "arxiv-doi": ("misc", "doi={10.48550/arXiv.2301.12345}", "arXiv preprint"),
    "arxiv-note": ("misc", "note={arXiv:2301.12345}", "arXiv preprint"),
    "arxiv-journal": ("article", "journal={arXiv preprint arXiv:2301.12345}", "arXiv preprint"),
    "arxiv-report": ("techreport", "eprint={2301.12345}, url={https://example.org/r.pdf}", "arXiv preprint"),
    "biorxiv-url": ("misc", "url={https://www.biorxiv.org/content/x}", "bioRxiv preprint"),
    "biorxiv-doi": ("misc", "doi={10.1101/2020.01.01.123456}, url={https://doi.org/10.1101/2020.01.01.123456}", "bioRxiv/medRxiv preprint"),
    "no-venue-no-link": ("misc", "howpublished={}", "preprint"),
    "biorxiv-journal": ("article", "journal={bioRxiv}", "bioRxiv preprint"),
    "medrxiv-journal": ("article", "journal={medRxiv}", "medRxiv preprint"),
    "chemrxiv-journal": ("article", "journal={ChemRxiv}", "ChemRxiv preprint"),
    "ssrn-journal": ("article", "journal={Available at SSRN 4123456}", "SSRN preprint"),
    "psyarxiv-journal": ("article", "journal={PsyArXiv}", "PsyArXiv preprint"),
    "corr-journal": ("article", "journal={CoRR}", "arXiv preprint"),
    "medrxiv-url": ("misc", "url={https://www.medrxiv.org/content/x}", "medRxiv preprint"),
    "ssrn-doi": ("misc", "doi={10.2139/ssrn.4123456}", "SSRN preprint"),
    "chemrxiv-doi": ("misc", "doi={10.26434/chemrxiv-2024-abcde}", "ChemRxiv preprint"),
}


def _bib(tmp_path, entry_type, fields):
    bib = tmp_path / "refs.bib"
    bib.write_text(f"@{entry_type}{{k, title={{T}}, author={{Ann Bee}}, year={{2026}}, {fields}}}\n")
    return bib


def _run(tmp_path, monkeypatch, capsys, entry_type, fields):
    searched = []
    monkeypatch.setattr(
        cli, "find_published", lambda *args: searched.append(args) or (None, "not_found")
    )
    bib = _bib(tmp_path, entry_type, fields)
    code = cli.main(["check", str(bib)])
    issues = [p["issue"] for p in json.loads(capsys.readouterr().out)["problems"]]
    assert cli.main(["upgrade", str(bib), "--dry-run"]) == 0
    capsys.readouterr()
    return code, issues, len(searched)


@pytest.mark.parametrize("name", NOT_PREPRINTS)
def test_no_preprint_notice_or_search(name, tmp_path, monkeypatch, capsys):
    assert _run(tmp_path, monkeypatch, capsys, *NOT_PREPRINTS[name]) == (0, [], 0)


@pytest.mark.parametrize("name", PREPRINTS)
def test_preprint_is_reported_and_searched(name, tmp_path, monkeypatch, capsys):
    entry_type, fields, notice = PREPRINTS[name]
    code, issues, searches = _run(tmp_path, monkeypatch, capsys, entry_type, fields)
    assert (code, searches) == (1, 1)
    assert issues[0].startswith(f"{notice} (try")


def test_web_entry_given_as_bibtex_is_still_unpublished():
    assert not cli._resolve_user_bibtex(
        "@misc{k, title={T}, url={https://example.org}}"
    ).published


def test_published_record_still_replaces_a_cited_page(tmp_path):
    bib = _bib(tmp_path, "misc", "url={https://example.org/project}")
    published = {"ENTRYTYPE": "inproceedings", "ID": "new", "title": "T", "author": "Ann Bee", "booktitle": "ICML"}
    assert cli.bibfile.upsert_entry(bib, published) == ("upgraded", "k")


def test_cited_page_does_not_replace_a_preprint(tmp_path):
    bib = _bib(tmp_path, "misc", "eprint={2301.12345}")
    page = {"ENTRYTYPE": "misc", "ID": "new", "title": "T", "author": "Ann Bee", "url": "https://example.org"}
    assert cli.bibfile.upsert_entry(bib, page) == ("exists", "k")


# The tests below come from the preprint-list misjudgments the user asked to fix:
# a preprint server written as the journal, and Corrosion Science taken for CoRR.
@pytest.mark.parametrize("server", ["bioRxiv", "medRxiv", "ChemRxiv", "SSRN Electronic Journal"])
def test_published_record_replaces_a_server_journal(server, tmp_path):
    bib = _bib(tmp_path, "article", f"journal={{{server}}}")
    published = {"ENTRYTYPE": "article", "ID": "new", "title": "T", "author": "Ann Bee", "journal": "Nature"}
    assert cli.bibfile.upsert_entry(bib, published) == ("upgraded", "k")


@pytest.mark.parametrize("venue,found", [("Corrosion Science", True), ("bioRxiv", False)])
def test_title_lookup_by_venue(venue, found, monkeypatch):
    item = {
        "title": ["Pitting of stainless steel"],
        "type": "journal-article",
        "container-title": [venue],
        "DOI": "10.1016/j.corsci.2020.108000",
        "author": [{"given": "Ann", "family": "Bee"}],
        "issued": {"date-parts": [[2020]]},
    }
    response = httpx.Response(
        200,
        json={"status": "ok", "message": {"items": [item]}},
        request=httpx.Request("GET", "https://api.crossref.org/works"),
    )
    monkeypatch.setattr(sources, "_get", lambda *args, **kwargs: response)
    match = sources.try_crossref("Pitting of stainless steel")
    assert (match is not None) is found
