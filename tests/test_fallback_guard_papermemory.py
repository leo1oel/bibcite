"""LATT-610: untrusted fallback sources never set year/venue; PaperMemory's
doi.org and bioRxiv handling; JMLR number/pages from jmlr.org's .bib.

Responses are real shapes recorded from the live services (T5 on DBLP and
jmlr.org, a Zenodo DOI on doi.org); only the transport is stubbed.
"""

import importlib

import httpx
import pytest

from bibcite import cache, cli, sources

resolver = importlib.import_module("bibcite.resolve")

T5_TITLE = (
    "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer"
)
T5_AUTHORS = ["Colin Raffel", "Noam Shazeer", "Peter J. Liu"]
T5_META = sources.ArxivMeta(
    arxiv_id="1910.10683",
    title=T5_TITLE,
    authors=T5_AUTHORS,
    year="2019",
    abs_url="https://arxiv.org/abs/1910.10683",
)
JMLR_BIB = """@article{JMLR:v21:20-074,
  author  = {Colin Raffel and Noam Shazeer and Peter J. Liu},
  title   = {%s},
  journal = {Journal of Machine Learning Research},
  year    = {2020},
  volume  = {21},
  number  = {140},
  pages   = {1--67},
  url     = {http://jmlr.org/papers/v21/20-074.html}
}
""" % T5_TITLE
DBLP_BIB = """@article{DBLP:journals/jmlr/RaffelSRLNMZLL20,
  author = {Colin Raffel and Noam Shazeer and Peter J. Liu},
  title = {%s},
  journal = {J. Mach. Learn. Res.},
  volume = {21},
  pages = {140:1--140:67},
  year = {2020}
}
""" % T5_TITLE


def _t5_match(source: str, year: str, url: str = "") -> sources.Match:
    return sources.Match(
        source=source,
        venue="Journal of Machine Learning Research"
        if source == "openalex"
        else "J. Mach. Learn. Res.",
        title=T5_TITLE,
        year=year,
        authors=T5_AUTHORS,
        bibtex=DBLP_BIB if source == "dblp" else "",
        url=url,
    )


@pytest.fixture
def web(monkeypatch):
    """Serve canned responses by URL; unknown URLs 404."""
    served: dict[str, httpx.Response] = {}
    requested: list[str] = []

    def get(client, url, **kwargs):
        requested.append(url)
        answer = served.get(url, httpx.Response(404))
        answer.request = httpx.Request("GET", url)
        return answer

    monkeypatch.setattr(cache, "DISABLED", True)
    monkeypatch.setattr(sources, "_get", get)
    return served, requested


def _resolve_arxiv(monkeypatch, match, **kw):
    monkeypatch.setattr(cache, "DISABLED", True)
    monkeypatch.setattr(resolver, "arxiv_metadata", lambda _id: T5_META)
    monkeypatch.setattr(
        resolver, "find_published", lambda *a: (match, "found")
    )
    return resolver.resolve("1910.10683", **kw)


def test_openalex_year_is_not_written_and_entry_is_flagged(monkeypatch):
    # OpenAlex answered JMLR 2019 for T5 when DBLP was unreachable.
    res = _resolve_arxiv(monkeypatch, _t5_match("openalex", "2019"))
    assert not res.published
    assert res.entry["ENTRYTYPE"] == "misc"
    assert res.entry["eprint"] == "1910.10683"
    assert "journal" not in res.entry
    assert "openalex" in res.needs_review and "2019" in res.needs_review


def test_untrusted_match_is_still_returned_when_published_is_required(monkeypatch):
    res = _resolve_arxiv(
        monkeypatch, _t5_match("semanticscholar", "2019"), require_published=True
    )
    assert res.published and res.needs_review


def test_dblp_match_is_trusted(monkeypatch):
    monkeypatch.setattr(resolver, "jmlr_number_pages", lambda *a: None)
    res = _resolve_arxiv(monkeypatch, _t5_match("dblp", "2020"))
    assert res.published and not res.needs_review
    assert res.entry["year"] == "2020"


def test_get_json_reports_needs_review(monkeypatch, capsys):
    monkeypatch.setattr(resolver, "arxiv_metadata", lambda _id: T5_META)
    monkeypatch.setattr(
        resolver, "find_published", lambda *a: (_t5_match("openalex", "2019"), "found")
    )
    assert cli.main(["get", "--json", "--no-cache", "1910.10683"]) == 0
    out = capsys.readouterr().out
    assert '"needs_review"' in out and '"published": false' in out


def test_upgrade_does_not_rewrite_from_untrusted_source(monkeypatch, tmp_path):
    bib = tmp_path / "r.bib"
    bib.write_text(
        "@misc{raffel2019exploring,\n  author = {Raffel, Colin},\n"
        f"  title = {{{T5_TITLE}}},\n  year = {{2019}},\n  eprint = {{1910.10683}},\n"
        "  archiveprefix = {arXiv}\n}\n"
    )
    monkeypatch.setattr(
        cli, "find_published", lambda *a: (_t5_match("openalex", "2019"), "found")
    )
    result = cli._upgrade_entries(bib, dry_run=False)
    assert result["upgraded"] == 0
    assert result["entries"][0]["reason"] == "unverified_source"
    assert "journal" not in bib.read_text()


def test_jmlr_pages_come_from_jmlr_org(web, monkeypatch):
    served, requested = web
    served["https://jmlr.org/papers/v21/20-074.bib"] = httpx.Response(200, text=JMLR_BIB)
    monkeypatch.setattr(resolver, "jmlr_number_pages", sources.jmlr_number_pages)
    res = _resolve_arxiv(
        monkeypatch,
        _t5_match("dblp", "2020", url="https://jmlr.org/papers/v21/20-074.html"),
    )
    assert res.entry["number"] == "140"
    assert res.entry["pages"] == "1--67"
    assert requested == ["https://jmlr.org/papers/v21/20-074.bib"]


def test_jmlr_pages_fall_back_to_splitting_the_article_number(web, monkeypatch):
    monkeypatch.setattr(resolver, "jmlr_number_pages", sources.jmlr_number_pages)
    res = _resolve_arxiv(
        monkeypatch,
        _t5_match("dblp", "2020", url="https://jmlr.org/papers/v21/20-074.html"),
    )  # jmlr.org 404s
    assert res.entry["number"] == "140"
    assert res.entry["pages"] == "1--67"


def test_jmlr_bib_for_another_title_is_ignored(web):
    served, _ = web
    served["https://jmlr.org/papers/v21/20-074.bib"] = httpx.Response(
        200, text=JMLR_BIB.replace(T5_TITLE, "A Different Paper")
    )
    assert (
        sources.jmlr_number_pages("https://jmlr.org/papers/v21/20-074.html", T5_TITLE)
        is None
    )


ZENODO_DOI = "10.5281/zenodo.3607830"
ZENODO_BIB = """@article{https://doi.org/10.5281/zenodo.3607830,
  doi = {10.5281/ZENODO.3607830},
  url = {https://zenodo.org/record/3607830},
  author = {{A. Melka} and {N. Slater} and {A. Mualem} and {Y. Louzoun}},
  title = {Natural Emergence of a Core Structure in Networks via Clique Percolation},
  publisher = {Zenodo},
  year = {2019}
}
"""


def test_doi_missing_from_crossref_resolves_via_doi_org(web, monkeypatch):
    served, requested = web
    served[f"https://doi.org/{ZENODO_DOI}"] = httpx.Response(200, text=ZENODO_BIB)
    res = resolver.resolve(ZENODO_DOI)
    assert res.source == "doi.org"
    assert res.entry["title"].startswith("Natural Emergence")
    assert res.entry["year"] == "2019"
    assert requested[-1] == f"https://doi.org/{ZENODO_DOI}"
    assert "https://api.crossref.org/works/" + ZENODO_DOI in requested


def test_doi_unknown_everywhere_is_not_found(web):
    with pytest.raises(resolver.NotFound):
        resolver.resolve(ZENODO_DOI)


BIORXIV_DOI = "10.1101/2020.01.22.914952"
NATURE_DOI = "10.1038/s41586-020-2012-7"


def test_biorxiv_published_doi_reads_newest_version(web):
    served, _ = web
    served[f"https://api.biorxiv.org/details/biorxiv/{BIORXIV_DOI}"] = httpx.Response(
        200,
        json={
            "collection": [
                {"doi": BIORXIV_DOI, "version": "1", "published": "NA"},
                {"doi": BIORXIV_DOI, "version": "2", "published": NATURE_DOI},
            ]
        },
    )
    assert sources.biorxiv_published_doi(BIORXIV_DOI) == NATURE_DOI


def test_biorxiv_without_published_version_is_empty(web):
    served, _ = web
    served[f"https://api.biorxiv.org/details/biorxiv/{BIORXIV_DOI}"] = httpx.Response(
        200, json={"collection": [{"doi": BIORXIV_DOI, "published": "NA"}]}
    )
    assert sources.biorxiv_published_doi(BIORXIV_DOI) == ""


def test_biorxiv_preprint_resolves_to_its_published_doi(monkeypatch):
    asked = []
    monkeypatch.setattr(resolver, "biorxiv_published_doi", lambda d: NATURE_DOI)
    monkeypatch.setattr(resolver, "acl_anthology_by_doi", lambda d: None)

    def crossref(doi):
        asked.append(doi)
        return sources.Match(
            source="crossref",
            venue="Nature",
            title="Discovery of a novel coronavirus",
            year="2020",
            authors=["Peng Zhou"],
            doi=doi,
        )

    monkeypatch.setattr(resolver, "crossref_by_doi", crossref)
    res = resolver.resolve(f"https://www.biorxiv.org/content/{BIORXIV_DOI}v2.full")
    assert asked == [NATURE_DOI]
    assert res.entry["doi"] == NATURE_DOI


def test_classify_reads_biorxiv_urls():
    assert resolver.classify(f"https://www.biorxiv.org/content/{BIORXIV_DOI}v1") == (
        "doi",
        BIORXIV_DOI,
    )
