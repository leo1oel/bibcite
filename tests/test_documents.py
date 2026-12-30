"""Citing a blog post or PDF from its address alone.

Intent, from the change request: given only the address of a post or PDF,
``bibcite`` finds the title, authors and year by itself, first in the document
and then in public pages about it; every value carries its source, and what
has no reliable source stays empty and is listed with the places checked.
"""

import json
import time
from copy import deepcopy
from itertools import product

import httpx
import pytest

from bibcite import sources
from bibcite.documents import lookup
from bibcite.documents.fetch import Fetched
from bibcite.bibfile import load_bib_file
from bibcite.cli import main
from bibcite.documents.evidence import ELSEWHERE, INFERRED, ORIGINAL, Document, Found, Link
from bibcite.documents.lookup import look_up
from bibcite.documents.pdf import read_pdf
from bibcite.documents.webpage import read_web_page
from conftest import SAMPLES, SavedWeb

BIG_BLOB = (
    "https://kevinroose.substack.com/api/v1/file/7087c3ff-0f96-4e38-9e7e-1d0be092d61a.pdf"
)
FRONTIER = "https://microsoft.ai/pdf/Frontier-Pre-training-at-Microsoft-AI.pdf"
RIPPLE = "https://www.ricursive.com/ripple"
MAI = "https://microsoft.ai/pdf/mai-thinking-1.pdf"
PI1_PDF = "https://www.pi.website/download/pi1.pdf"
PI1_POST = "https://www.pi.website/blog/pi1"
# The address the π1 paper prints for its blog.
PI1_PRINTED = "https://pi.website/pi1"
PI1_TITLE = "Action-native pre-training for long-horizon reasoning and dexterous control"

# What a person who opened each document wrote down.
KNOWN = {
    "https://worldlabs.ai/blog/atlas-paper": (
        "Atlas: Autoregressive View Synthesis from Reconstruction to Generation",
        "{Atlas Team} and Keunhong Park and Justin Johnson and Ben Mildenhall and ",
        "2026",
    ),
    "https://worldlabs.ai/blog/martel": (
        "Martel: A Persistent 3D World Generator",
        "{Martel Team} and Zixuan Huang and Shreya Sharma and Mandy Xia and ",
        "2026",
    ),
    "https://worldlabs.ai/blog/rtfm": ("RTFM: A Real-Time Frame Model", "{World Labs}", "2025"),
    "https://neocognition.io/blog/apprentice-bench": ("ApprenticeBench", "{NeoCognition}", "2026"),
    "https://neocognition.io/blog/continual-learning-is-world-modeling": (
        "Continual learning is world modeling",
        "{NeoCognition}",
        "2026",
    ),
    "https://timxsy.com/blog/frontier-sft/": (
        "Frontier SFT Recipe: Make SFT Great Again",
        "Shuyao Xu",
        "2026",
    ),
    "https://sadhikamalladi.github.io/blog/2026/12/16/end-to-end-scaling/": (
        "How to Fit End-to-End Scaling Laws",
        "Ziyang Jack Cai and Nicholas Roberts and Sadhika Malladi",
        "2026",
    ),
    "https://www.dwarkesh.com/p/dario-amodei-2": (
        'Dario Amodei — "We are near the end of the exponential"',
        "Dwarkesh Patel",
        "2026",
    ),
    "https://www.dwarkesh.com/p/dario-amodei": (
        r"Dario Amodei (Anthropic CEO) - \$10 Billion Models, OpenAI, Scaling, \& AGI in 2 years",
        "Dwarkesh Patel",
        "2023",
    ),
    "https://keyu-wang-2002.github.io/blog/open-frontier-pretrain/?lang=zh": (
        "Notes on Learning Open Frontier Pre-training",
        "Keyu Wang",
        "2026",
    ),
    "https://hazyresearch.stanford.edu/blog/2026-11-25-platos-key": (
        "Plato’s Key",
        "Vivien Cheng and Jerry Liu and Stuart Sul and Yasa Baig and Morris Yau and Chris Ré",
        "2026",
    ),
    "https://www.openathena.ai/blog/delphi/": (
        "Scaling Laws That Extrapolate 300× past the Fit",
        "Held, Will",
        "2026",
    ),
    "https://www.openathena.ai/blog/pretraining-speedup/": (
        "Improving Our LLM Pre-Training Efficiency",
        "Dial, Larry",
        "2026",
    ),
    "https://goombalab.github.io/blog/2026/compute-efficiency/": (
        "Evaluate with Cross-Entropy? No, Compute Efficiency!",
        "Kevin Y. Li",
        "2026",
    ),
    RIPPLE: (
        "Ripple-65B Preview, a Frontier Open-Weight Model",
        "{Ricursive Intelligence}",
        "2026",
    ),
    "https://news.aibase.com/zh/news/438047934428652247": (
        "阶跃星辰张祥雨清华开讲：代码是物理世界的一种表征，Loop 或能补上大模型的有效深度",
        "{AIBase}",
        "2026",
    ),
    "https://openai.com/index/perplexity-and-intelligence/": (
        "Perplexity and Intelligence",
        "Jakub Pachocki",
        "2026",
    ),
    "https://www.anthropic.com/research/measuring-capabilities-pacing-frontier": (
        "Measuring model capabilities for pacing the frontier",
        "Jared Kaplan",
        "2026",
    ),
    "https://www.sophielwang.com/prh-debates.pdf": (
        "Debates of the Platonic Representation Hypothesis",
        "Sophie L. Wang and R. Preston Hess and Brian Cheung and Phillip Isola",
        "2026",
    ),
    FRONTIER: ("Frontier Pre-training at Microsoft AI", "{Microsoft AI}", "2026"),
    MAI: (
        "MAI-Thinking-1: Building a Hill-Climbing Machine",
        "{The Microsoft AI Team}",
        "2026",
    ),
    BIG_BLOB: ("The Big Blob of Compute Hypothesis", "Dario Amodei", "2017"),
    PI1_PDF: (PI1_TITLE, "{Physical Intelligence}", "2026"),
    PI1_POST: (
        "π1: Expanding the Horizon of Physical Autonomy",
        "{Physical Intelligence}",
        "2026",
    ),
}


def cite(capsys, url: str) -> tuple[int, dict]:
    code = main(["get", "--json", url])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("url", KNOWN)
def test_the_address_alone_gives_title_author_and_year(saved_web, capsys, url):
    code, report = cite(capsys, url)
    title, author, year = KNOWN[url]
    fields = report["evidence"]["fields"]
    assert code == 0 and report["missing"] == []
    assert fields["title"]["value"] == title
    assert fields["year"]["value"] == year
    found = fields["author"]["value"]
    # The two team lists run to dozens of names.
    assert found.startswith(author) if author.endswith(" and ") else found == author
    assert all(fields[name]["source"] for name in ("title", "author", "year"))


def test_a_value_from_elsewhere_names_the_page_and_its_words(saved_web, capsys):
    _, report = cite(capsys, BIG_BLOB)
    fields = report["evidence"]["fields"]
    post = "https://kevinroose.substack.com/p/the-essay-that-started-the-ai-race"
    assert {f["from"] for f in fields.values()} == {ELSEWHERE}
    assert {f["url"] for f in fields.values()} == {post}
    assert "by Dario Amodei" in fields["author"]["quote"]
    assert "a 2017 internal research memo" in fields["year"]["quote"]

    _, report = cite(capsys, FRONTIER)
    fields = report["evidence"]["fields"]
    assert (fields["title"]["from"], fields["year"]["from"]) == (ORIGINAL, ELSEWHERE)
    assert fields["year"]["url"] == (
        "https://microsoft.ai/news/frontier-pre-training-at-microsoft-ai/"
    )

    _, report = cite(capsys, RIPPLE)
    fields = report["evidence"]["fields"]
    assert fields["year"]["from"] == INFERRED
    # Both sides of the publication are named, so that a reader can check them.
    assert "2026-11-04" in fields["year"]["quote"]
    assert "news.ycombinator.com/item?id=50369925" in fields["year"]["quote"]
    # The page names nobody, and the report says that the site stands in.
    assert fields["author"]["stand_in"] is True


def test_without_a_reliable_source_a_field_stays_empty_and_is_explained(saved_web, capsys):
    saved_web.forget("sitemap", "robots")
    code, report = cite(capsys, FRONTIER)
    year = report["evidence"]["fields"]["year"]
    assert code == 0 and report["missing"] == ["year"]
    assert year["status"] == "not_read" and "value" not in year
    places = " ".join(c["place"] for c in year["checked"])
    for expected in ("first page", "BibTeX", "properties", "feed", "home page", "sitemap", "Hacker News"):
        assert expected in places
    assert "year" not in report["bibtex"]
    assert "XXXX" in report["key"]
    assert "do not guess" in report["next_step"] and "--bibtex" in report["next_step"]


def test_a_document_without_any_title_fails_with_what_was_checked(saved_web, capsys):
    saved_web.forget("/feed")
    code, report = cite(capsys, BIG_BLOB)
    assert code == 2 and report["action"] == "failed"
    assert report["missing"] == ["title", "author", "year"]
    checked = report["evidence"]["fields"]["title"]["checked"]
    assert checked[0]["result"] == "the page is a picture without text"
    assert report["next_step"]


def test_an_arxiv_pdf_on_another_site_takes_its_authors_from_arxiv(
    saved_web, capsys, monkeypatch
):
    # The first page sets its 68 names in columns that no reader can tell
    # apart, but its margin carries the arXiv id.
    url = "https://example.org/papers/llama2.pdf"
    saved_web.files[url] = "llama-2.pdf"
    _, report = cite(capsys, url)
    author = report["evidence"]["fields"]["author"]
    assert author["value"].startswith("Hugo Touvron and Louis Martin and Kevin Stone and ")
    assert len(author["value"].split(" and ")) == 68
    assert author["from"] == ELSEWHERE
    assert author["url"] == "https://arxiv.org/abs/2307.09288"

    saved_web.forget("arxiv.org")
    # arXiv is asked three times, with pauses that prove nothing here.
    monkeypatch.setattr(sources, "_sleep", lambda delay: None)
    _, report = cite(capsys, url)
    assert report["missing"] == ["author"]
    assert "Hugo Touvron" in report["evidence"]["fields"]["author"]["clues"][0]


def test_a_report_with_its_own_citation_keeps_type_and_institution(saved_web, capsys):
    _, report = cite(capsys, MAI)
    assert report["bibtex"].startswith("@techreport{")
    assert "institution = {Microsoft AI}" in report["bibtex"]
    assert "title = {MAI-Thinking-1: Building a Hill-Climbing Machine}" in report["bibtex"]


def test_a_subtitle_is_no_author(saved_web, capsys):
    # "The Decade Ahead" stands where most reports print their authors.
    _, report = cite(
        capsys,
        "https://situational-awareness.ai/wp-content/uploads/2024/06/situationalawareness.pdf",
    )
    fields = report["evidence"]["fields"]
    assert fields["title"]["value"] == "Situational Awareness"
    assert fields["author"]["value"] == "Leopold Aschenbrenner"
    assert fields["year"]["value"] == "2024"


def test_joined_letters_in_an_old_pdf_are_read(saved_web, capsys):
    # The file has a code of its own for "fi", so the title read "Simpli\x02ed".
    _, report = cite(
        capsys,
        "https://static.googleusercontent.com/media/research.google.com/en//archive/"
        "mapreduce-osdi04.pdf",
    )
    fields = report["evidence"]["fields"]
    assert fields["title"]["value"] == "MapReduce: Simplified Data Processing on Large Clusters"
    assert fields["author"]["value"] == "Jeffrey Dean and Sanjay Ghemawat"
    # It says December 2004 nowhere.
    assert report["missing"] == ["year"]


def test_a_date_beside_the_link_on_the_home_page_dates_the_document(saved_web):
    document = Document(url="https://www.sophielwang.com/prh-debates.pdf", kind="PDF")
    document.fill("title", Found("Debates of the Platonic Representation Hypothesis", "typed"))
    document.fill("author", Found("Sophie L. Wang", "typed"))
    look_up(document)
    assert document.value("year") == "2026"
    assert document.facts["year"].url == "https://www.sophielwang.com/"


def test_the_site_feed_dates_its_own_post(saved_web, capsys):
    # The page shows no date, as when a script writes it; its feed has one.
    url = "https://example.org/notes/looms"
    saved_web.answers[url] = httpx.Response(
        200, html="<html><head><title>On Looms</title></head><body><p>By Ada Lovelace</p></body></html>"
    )
    saved_web.answers["https://example.org/feed"] = httpx.Response(
        200,
        content=(
            "<rss><channel><item><title>On Looms</title>"
            "<link>https://example.org/notes/looms/</link>"
            "<pubDate>Tue, 04 Feb 2025 09:00:00 GMT</pubDate></item></channel></rss>"
        ),
    )
    _, report = cite(capsys, url)
    year = report["evidence"]["fields"]["year"]
    assert (year["value"], year["from"]) == ("2025", ELSEWHERE)
    assert year["url"] == "https://example.org/feed"


def test_plain_get_prints_only_the_entry(saved_web, capsys):
    assert main(["get", MAI]) == 0
    out = capsys.readouterr().out
    assert out.startswith("@techreport{") and out.rstrip().endswith("}")


# --- opening the address -------------------------------------------------------


@pytest.mark.parametrize("status", [400, 403])
def test_a_site_that_refuses_browsers_is_asked_by_our_own_name(saved_web, capsys, status):
    # microsoft.ai answers 403 to a browser's name and 200 to curl or bibcite;
    # ai.meta.com does the same with 400.
    saved_web.refuse_browsers = {"microsoft.ai": status}
    code, _ = cite(capsys, MAI)
    assert code == 0
    assert saved_web.asked.count(MAI) == 2


def test_a_file_behind_a_signed_redirect_is_cited_by_its_lasting_address(saved_web, capsys):
    signed = "https://substack-post-files.s3.amazonaws.com/7087c3ff.pdf?X-Amz-Expires=3600"
    saved_web.files[signed] = saved_web.files.pop(BIG_BLOB)
    saved_web.answers[BIG_BLOB] = httpx.Response(302, headers={"location": signed})
    _, report = cite(capsys, BIG_BLOB)
    assert report["evidence"]["url"] == BIG_BLOB
    assert f"url = {{{BIG_BLOB}}}" in report["bibtex"]


def test_an_address_that_does_not_open_says_whether_to_try_again(saved_web, capsys):
    gone, busy = "https://example.org/gone", "https://example.org/busy"
    saved_web.answers[busy] = httpx.Response(503)
    code, report = cite(capsys, gone)
    assert code == 2 and "404" in report["reason"]
    code, report = cite(capsys, busy)
    assert code == 3 and "again" in report["next_step"]


def test_a_post_that_leads_to_the_list_of_posts_is_not_cited(saved_web, capsys):
    # cohere.com/blog/command-r now does, and was cited as "The Cohere Blog".
    saved_web.answers["https://example.org/blog/looms"] = httpx.Response(
        308, headers={"location": "/blog"}
    )
    saved_web.answers["https://example.org/blog"] = httpx.Response(
        200, html="<title>The Example Blog</title>"
    )
    code, report = cite(capsys, "https://example.org/blog/looms")
    assert code == 2 and "list of posts at https://example.org/blog" in report["reason"]
    code, report = cite(capsys, "https://example.org/blog")
    assert code == 0 and report["evidence"]["fields"]["title"]["value"] == "The Example Blog"


def test_a_long_page_without_a_date_is_read_at_once():
    # Five of the addresses above never came back: the page was searched with
    # regular expressions that took up to 37 seconds for each missing tag.
    line = '<div><a href="/p/{0}">A post</a><meta itemprop="position" content="{0}">'
    page = "<title>A Long Page</title>" + "".join(line.format(n) for n in range(40_000))
    started = time.monotonic()
    document = read_web_page("https://example.org/long", page)
    assert document.value("title") == "A Long Page"
    assert document.missing == ["author", "year"]
    assert time.monotonic() - started < 10


# --- what a site's own wording must not pass for ---------------------------------

MIRROS = "https://mirros.ai/report/s-space.pdf"
MIRROS_POST = "https://mirros.ai/blog/s-space"
MAMBA = "https://www.alphaxiv.org/abs/2312.00752"
HY4 = "https://hy.tencent.ai/research/hy4-preview"


def test_a_pdf_labelled_as_a_report_takes_the_authors_from_the_website_it_names(
    saved_web, capsys
):
    # LATT-1076: the label the PDF's properties carry was cited as its author.
    code, report = cite(capsys, MIRROS)
    author = report["evidence"]["fields"]["author"]
    assert code == 0
    assert (author["value"], author["url"]) == ("{MirroS Team}", MIRROS_POST)

    saved_web.forget("/blog/")
    code, report = cite(capsys, MIRROS)
    assert code == 0 and report["missing"] == ["author"]
    assert "author = " not in report["bibtex"]


def test_a_page_drawn_by_scripts_is_not_titled_with_the_sites_name(saved_web, capsys):
    # LATT-1076: Tencent's hy4-preview was cited under the title "Tencent Hy".
    code, report = cite(capsys, HY4)
    assert code == 2 and "bibtex" not in report
    assert report["missing"] == ["title", "author", "year"]
    checked = report["evidence"]["fields"]["title"]["checked"]
    assert "without running scripts" in checked[0]["result"]


def test_a_copy_of_an_arxiv_record_is_dated_by_its_first_version(saved_web, capsys):
    # LATT-1076: alphaXiv's page states the date of the latest version, 2024/5/31.
    code, report = cite(capsys, MAMBA)
    assert code == 0 and report["evidence"]["fields"]["year"]["value"] == "2023"


# --- a paper and the page that presents it ---------------------------------------


def test_a_page_with_no_byline_takes_the_author_from_the_paper_it_links(saved_web, capsys):
    # π1's post names nobody and links the paper whose title is its description.
    _, report = cite(capsys, PI1_POST)
    author = report["evidence"]["fields"]["author"]
    assert (author["value"], author["from"], author["url"]) == (
        "{Physical Intelligence}",
        ELSEWHERE,
        PI1_PDF,
    )


def test_a_linked_paper_of_another_work_gives_the_page_nothing(saved_web, capsys):
    # Intent: borrow only between a page and a PDF shown to be one work.
    saved_web.files[PI1_PDF] = saved_web.files[MAI]
    _, report = cite(capsys, PI1_POST)
    assert report["missing"] == ["author"]
    checked = report["evidence"]["fields"]["author"]["checked"]
    assert {"place": "the paper the page links", "result": "is not shown to be the same work",
            "url": PI1_PDF} in checked


def test_a_paper_that_prints_the_pages_address_is_the_same_work(saved_web, capsys):
    # Intent: the other proof of one work, for a page whose descriptions say
    # something else than the paper's title.
    page = (SAMPLES / saved_web.files[PI1_POST]).read_text()
    plain = page.replace(f'content="{PI1_TITLE}."', 'content="Our newest model."')
    assert plain != page
    saved_web.answers[PI1_PRINTED] = httpx.Response(
        200, text=plain, headers={"content-type": "text/html; charset=utf-8"}
    )
    linked = "https://pi.website/download/pi1.pdf"
    saved_web.files[linked] = saved_web.files[PI1_PDF]
    _, report = cite(capsys, PI1_PRINTED)
    assert report["missing"] == []
    assert report["evidence"]["fields"]["author"]["url"] == linked


def test_a_paper_without_a_date_takes_the_year_from_the_page_it_names(saved_web):
    # Intent: the page and the PDF of one work fill each other's gaps, the year
    # as much as the author.
    paper = read_pdf(PI1_PDF, (SAMPLES / saved_web.files[PI1_PDF]).read_bytes())
    del paper.facts["year"]
    paper.website = PI1_POST
    look_up(paper)
    year = paper.facts["year"]
    assert (year.value, year.url) == ("2026", PI1_POST)


def test_a_report_without_an_author_takes_it_from_the_page_that_announces_it(saved_web):
    # Intent: the announcement step fills whichever of author and year is
    # missing, not the year alone.
    report = read_pdf(FRONTIER, (SAMPLES / saved_web.files[FRONTIER]).read_bytes())
    del report.facts["author"]
    look_up(report)
    announced = "https://microsoft.ai/news/frontier-pre-training-at-microsoft-ai/"
    author, year = report.facts["author"], report.facts["year"]
    assert (author.value, author.url) == ("{The Microsoft AI Team}", announced)
    assert (year.value, year.url) == ("2026", announced)


@pytest.mark.parametrize("step", ["_named_website", "_linked_paper", "_announcement"])
def test_a_page_and_its_pdf_fill_only_gaps_and_only_of_the_same_work(monkeypatch, step):
    """Intent, from the change requests: a page and a PDF fill each other's gaps
    only when shown to be one work, by the same judgment at every step, and a
    value already read is never changed. An address alone shows nothing, except
    that a paper may name the page that the caller asked about.

    Every combination of how the page names the work, whether it links the file,
    whether the file prints its address, what is missing, and what the other
    side states (not at all, itself, or only as a stand-in)."""
    saved = (SAMPLES / SavedWeb().files[PI1_PDF]).read_bytes()
    post = (SAMPLES / SavedWeb().files[PI1_POST]).read_text()
    # The announcement step picks pages from the sitemap by their address.
    address = PI1_POST
    if step == "_announcement":
        address = f"https://www.pi.website/blog/{PI1_TITLE.lower().replace(' ', '-')}"
    facts = ("author", "year")
    read_page, read_paper = read_web_page(address, post), read_pdf(PI1_PDF, saved)
    for named_by, linked, printed, lacking, stated in product(
        ("title", "announcing title", "description", "nothing"),
        (True, False),
        (True, False),
        product((True, False), repeat=2),
        product((None, False, True), repeat=2),
    ):
        page = deepcopy(read_page)
        if named_by == "title":
            page.facts["title"] = Found(PI1_TITLE, "the page", address)
        if named_by == "announcing title":
            page.facts["title"] = Found(f"Introducing {PI1_TITLE}", "the page", address)
        if named_by != "description":
            page.summaries = []
        page.links = [Link(PI1_PDF)] if linked else []
        paper = deepcopy(read_paper)
        paper.website = address if printed else ""
        target, other = (page, paper) if step == "_linked_paper" else (paper, page)
        target.facts["author"] = Found("Ada Lovelace", "typed")
        target.facts["year"] = Found("1999", "typed")
        other.facts["author"] = Found("{Physical Intelligence}", "the other side")
        for name, gap, stand_in in zip(facts, lacking, stated):
            if gap:
                del target.facts[name]
            if stand_in is None:
                del other.facts[name]
            else:
                other.facts[name].stand_in = stand_in
        monkeypatch.setattr(lookup, "read_pdf", lambda url, data: paper)
        monkeypatch.setattr(lookup, "read_web_page", lambda url, text: page)
        search = lookup._Search(target, time.monotonic() + 60)
        search.pages[PI1_PDF] = Fetched(PI1_PDF, saved)
        search.pages[address] = Fetched(address, post.encode())
        search.pages["https://www.pi.website/robots.txt"] = None
        search.pages["https://www.pi.website/sitemap.xml"] = Fetched(
            "https://www.pi.website/sitemap.xml",
            f"<urlset><url><loc>{address}</loc></url></urlset>".encode(),
        )
        before = {name: found.value for name, found in target.facts.items()}

        getattr(lookup, step)(search)

        same_work = linked and named_by != "nothing"
        if step == "_named_website":
            # Without a printed address this step has no page to open.
            same_work = same_work and printed
        if step == "_linked_paper":
            same_work = linked and (named_by != "nothing" or printed)
        expected = dict(before)
        if same_work:
            for name, gap, stand_in in zip(facts, lacking, stated):
                if gap and stand_in is False:
                    expected[name] = other.facts[name].value
        after = {name: found.value for name, found in target.facts.items()}
        assert after == expected, (named_by, linked, printed, lacking, stated)


# --- a PDF the caller has downloaded already -------------------------------------

SAVED_PDFS = [u for u, f in SavedWeb().files.items() if f.endswith(".pdf")]


def test_a_downloaded_pdf_is_read_when_the_site_refuses_it(saved_web, capsys, tmp_path):
    # LATT-1076: a site that refuses bibcite left the author and year missing,
    # although the caller held the file.
    copy = SAMPLES / saved_web.files[MAI]
    saved_web.answers[MAI] = httpx.Response(403)
    path = tmp_path / "refs.bib"
    assert main(["add", "--no-tidy", str(path), MAI, "--pdf", str(copy)]) == 0
    entry = load_bib_file(path).entries[0]
    title, author, year = KNOWN[MAI]
    assert (entry["title"], entry["year"], entry["url"]) == (title, year, MAI)
    assert entry["author"].startswith(author)
    assert MAI not in saved_web.asked


@pytest.mark.parametrize("url", SAVED_PDFS)
def test_a_downloaded_pdf_reads_as_the_download_does(saved_web, capsys, url):
    """Every saved PDF: handing over its bytes changes nothing but the request
    for the file."""
    downloaded = cite(capsys, url)
    saved_web.asked.clear()
    copy = SAMPLES / saved_web.files[url]
    code = main(["get", "--json", url, "--pdf", str(copy)])
    assert (code, json.loads(capsys.readouterr().out)) == downloaded
    assert url not in saved_web.asked


@pytest.mark.parametrize(
    ("query", "content", "said"),
    [
        (MAI, b"<html>403</html>", "not a PDF"),
        (MAI, None, "cannot open"),
        ("1706.03762", b"%PDF-1.7", "goes with its web address"),
    ],
)
def test_a_pdf_that_cannot_stand_for_the_address_writes_nothing(
    saved_web, capsys, tmp_path, query, content, said
):
    copy, path = tmp_path / "copy.pdf", tmp_path / "refs.bib"
    if content is not None:
        copy.write_bytes(content)
    assert main(["add", "--no-tidy", str(path), query, "--pdf", str(copy)]) == 2
    out = capsys.readouterr()
    assert said in out.out + out.err
    assert not path.exists() and not saved_web.asked


# --- adding the entry ------------------------------------------------------------


def add(capsys, path, url: str, *options: str) -> tuple[int, dict]:
    code = main(["add", "--no-tidy", str(path), url, *options])
    return code, json.loads(capsys.readouterr().out)


def test_adding_twice_says_what_was_read_and_what_disagrees(saved_web, capsys, tmp_path):
    # The entry as a person left it: a title made of the file's name, an
    # author found by hand, no year.
    path = tmp_path / "refs.bib"
    path.write_text(
        "@misc{amodei,\n  title = {7087c3ff-0f96-4e38-9e7e-1d0be092d61a.pdf},\n"
        f"  author = {{Amodei, Dario}},\n  url = {{{BIG_BLOB}}}\n}}\n"
    )
    code, report = add(capsys, path, BIG_BLOB)
    (entry,) = load_bib_file(path).entries
    assert (code, report["action"], report["key"]) == (0, "filled", "amodei")
    assert report["filled"] == ["year"] and entry["year"] == "2017"
    assert entry["title"] == "7087c3ff-0f96-4e38-9e7e-1d0be092d61a.pdf"
    assert entry["author"] == "Amodei, Dario"
    assert report["conflicts"] == [
        {
            "field": "title",
            "in_file": "7087c3ff-0f96-4e38-9e7e-1d0be092d61a.pdf",
            "found": "The Big Blob of Compute Hypothesis",
        }
    ]
    assert "--replace" in report["next_step"]

    code, report = add(capsys, path, BIG_BLOB, "--replace")
    (entry,) = load_bib_file(path).entries
    assert report["action"] == "replaced" and entry["ID"] == "amodei"
    assert entry["title"] == "The Big Blob of Compute Hypothesis"
    assert entry["author"] == "Amodei, Dario"


def test_an_entry_survives_its_page_going_away(saved_web, capsys, tmp_path):
    path = tmp_path / "refs.bib"
    path.write_text(f"@misc{{ripple, title = {{Ripple}}, year = {{2026}}, url = {{{RIPPLE}}}}}\n")
    before = path.read_text()
    saved_web.forget("ricursive")
    code, report = add(capsys, path, RIPPLE + "/")
    assert (code, report["action"], report["key"]) == (0, "exists", "ripple")
    assert "could not be read" in report["warning"]
    assert path.read_text() == before


def test_two_documents_never_share_a_key(saved_web, capsys, tmp_path):
    # LaTeX keeps one of two entries under one key and drops the other.
    path = tmp_path / "refs.bib"
    path.write_text("@misc{li2026evaluate, title = {Another Work}, author = {Li, Ada}, year = {2026}}\n")
    _, report = add(capsys, path, "https://goombalab.github.io/blog/2026/compute-efficiency/")
    assert report["key"] == "li2026evaluateb"
    assert [e["ID"] for e in load_bib_file(path).entries] == ["li2026evaluate", "li2026evaluateb"]
