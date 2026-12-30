"""Citing a page that no index knows about.

Blogs, documentation and standards pages are cited constantly and appear in
none of the academic sources, so the page itself has to be the source.
"""

import pytest

from bibcite.documents.dates import year_in_path
from bibcite.documents.evidence import INFERRED
from bibcite.documents.names import host_label
from bibcite.documents.tex import to_tex
from bibcite.documents.webpage import read_web_page
from bibcite.resolve import _web_entry, classify

POST = "https://example.org/post"


def read(body: str, url: str = POST):
    return read_web_page(url, f"<!doctype html><html><head>{body}</head></html>")


def test_a_plain_url_is_a_webpage_and_the_others_still_are_not():
    assert classify("https://karpathy.github.io/2015/05/21/rnn-effectiveness/")[0] == "webpage"
    assert classify("http://example.edu/notes")[0] == "webpage"
    # The identifiers that resolve properly must keep their own paths.
    assert classify("https://arxiv.org/abs/1706.03762") == ("arxiv", "1706.03762")
    assert classify("https://doi.org/10.1038/s41586-021-03819-2")[0] == "doi"
    assert classify("10.1109/CVPR.2016.90")[0] == "doi"
    assert classify("Attention Is All You Need")[0] == "title"


def test_entry_is_misc_so_conference_styles_can_print_it():
    # @online is biblatex-only: a NeurIPS or IEEE .bst drops the entry.
    entry = _web_entry(read('<title>A Post</title><meta name="date" content="2024-05-01">'))
    assert entry["ENTRYTYPE"] == "misc"
    assert entry["howpublished"] == r"\url{https://example.org/post}"
    assert entry["url"] == "https://example.org/post"
    assert entry["year"] == "2024"


def test_a_page_with_no_byline_is_attributed_to_its_site():
    entry = _web_entry(
        read('<title>A Post</title><meta property="og:site_name" content="Example">')
    )
    # Braced, so the .bst treats it as a corporate name and does not invert it.
    assert entry["author"] == "{Example}"


# Seen adding real sources, 2026-12: this page was cited with no year. Cut from
# the page as served.
def test_a_date_declared_as_microdata_gives_the_year():
    page = read(
        '<title>Taming Reward Seeking in Inkling 2 Small and Mini - Thinking Machines Lab</title>'
        '<meta itemprop="name" content="Taming Reward Seeking in Inkling 2 Small and Mini">'
        '<meta itemprop="datePublished" content="2026-12-23T00:00:00+00:00">'
        '<meta itemprop="dateModified" content="2026-12-23T15:32:45-08:00">',
        "https://thinkingmachines.ai/blog/taming-reward-seeking/",
    )
    assert page.value("year") == "2026"


# Seen adding real sources, 2026-12: this page was cited with no author. Cut from
# the page as served.
def test_the_authors_of_a_social_media_posting_record_are_read():
    page = read(
        r"""<title>Agentic RL: Token-In, Token-Out Done Right</title>
        <script type="application/ld+json">{
          "@context": "https:\/\/schema.org",
          "@type": "SocialMediaPosting",
          "url": "https:\/\/huggingface.co\/blog\/huggingface\/tito",
          "headline": "Agentic RL: Token-In, Token-Out Done Right",
          "author": [
            {"@type": "Person", "name": "Quentin Gallouédec"},
            {"@type": "Person", "name": "Kashif Rasul"}
          ]
        }</script>""",
        "https://huggingface.co/blog/huggingface/tito",
    )
    assert page.value("author") == "Quentin Gallouédec and Kashif Rasul"


def test_a_byline_wins_over_the_site():
    entry = _web_entry(
        read(
            '<title>A Post</title><meta property="og:site_name" content="Example">'
            '<meta name="author" content="Ada Lovelace">'
        )
    )
    assert entry["author"] == "Ada Lovelace"


@pytest.mark.parametrize(
    ("link", "author"),
    [
        # From ai.meta.com, whose menu ends right above the title.
        ('<a href="https://muse.ai/?utm_source=ai_meta_site&utm_campaign=nav">Muse Spark</a>', ""),
        ('<a href="https://muse.ai/">Try Muse</a>', ""),
        ('<a href="https://ada.example.com/">Ada Lovelace</a>', "Ada Lovelace"),
    ],
)
def test_a_button_beside_the_title_is_no_author(link, author):
    page = read(f"<title>A Post</title></head><body><ul><li>{link}</li></ul><h1>A Post</h1>")
    assert page.value("author") == author


def test_the_address_names_the_key_but_never_the_author():
    # A key of `karpathygithubio…` is unreadable, and "Sadhikamalladi", made
    # from an address, was once written as the author of three people's post.
    assert host_label("https://karpathy.github.io/2015/05/21/rnn/") == "karpathy"
    assert host_label("https://www.distill.pub/2016/") == "distill"
    assert host_label("https://docs.python.org/3/") == "python"
    page = read("<title>A Post</title>", "https://sadhikamalladi.github.io/blog/post/")
    assert page.missing == ["author", "year"]


def test_a_dateless_page_takes_the_year_from_its_own_url():
    assert year_in_path("/2015/05/21/rnn-effectiveness/") == "2015"
    assert year_in_path("/blog/2016/misread-tsne/") == "2016"
    assert year_in_path("/blog/2026-11-25-platos-key") == "2026"
    # Not from a query string, where any number at all can appear.
    assert year_in_path("/page?id=2019") == ""
    assert year_in_path("/about") == ""
    page = read("<title>A Post</title>", "https://example.org/2015/05/21/post/")
    assert (page.value("year"), page.facts["year"].origin) == ("2015", INFERRED)


def test_the_title_loses_the_site_name_templates_append():
    def title(tag: str) -> str:
        return read(f"<title>{tag}</title>").value("title")

    assert title("How to Use t-SNE | Distill") == "How to Use t-SNE"
    assert title("Plain Title") == "Plain Title"
    # A title that is only a site name must survive rather than become empty.
    assert title("Distill") == "Distill"


def test_meta_is_read_in_either_attribute_order():
    for tag in (
        '<meta property="og:title" content="A &amp; B">',
        '<meta content="A &amp; B" name="og:title">',
    ):
        assert read(tag).value("title") == "A & B"
    assert read("").value("title") == ""


@pytest.mark.parametrize(
    ("shown", "written"),
    [
        ("R&D at 50% of $10", r"R\&D at 50\% of \$10"),
        (r"Learning $\beta$-VAEs", r"Learning $\beta$-VAEs"),
        # One unmatched brace would swallow every entry after this one.
        ("Smile :-} please", "Smile :- please"),
    ],
)
def test_a_title_cannot_break_the_file_it_is_written_to(shown, written):
    assert to_tex(shown) == written


# Asked for: every organization or site written as an author is braced, so that
# BibTeX does not read "Machines" as a surname, and no person is.
def test_a_byline_that_shortens_the_organizations_name_is_braced():
    # Cut from the page as served.
    entry = _web_entry(
        read(
            "<title>Taming Reward Seeking in Inkling 2 Small and Mini - Thinking Machines Lab</title>"
            '<meta name="author" content="Thinking Machines Lab">'
            '<meta property="og:site_name" content="Thinking Machines Lab">'
            "</head><body>"
            '<h1 class="post-title">Taming Reward Seeking in Inkling 2 Small and Mini</h1>'
            '<div class="publish-metadata"><span class="author">Thinking Machines</span> '
            "<span>Dec 23, 2026</span></div>",
            "https://thinkingmachines.ai/blog/taming-reward-seeking/",
        )
    )
    assert entry["author"] == "{Thinking Machines}"


@pytest.mark.parametrize(
    ("head", "author"),
    [
        # A site shaped like a person's name that stands in for the author.
        ('<meta property="og:site_name" content="Thinking Machines">', "{Thinking Machines}"),
        ('<meta property="og:site_name" content="Hugging Face">', "{Hugging Face}"),
        # A person's site says so, or declares the person, or writes an initial.
        ('<meta property="og:site_name" content="Andrej Karpathy blog">', "Andrej Karpathy"),
        (
            '<meta property="og:site_name" content="Kevin Y. Li">',
            "Kevin Y. Li",
        ),
        (
            '<meta property="og:site_name" content="Shuyao Xu">'
            '<script type="application/ld+json">{"@type": "WebSite", "publisher": '
            '{"@type": "Person", "name": "Shuyao Xu"}}</script>',
            "Shuyao Xu",
        ),
        # A named author that the page itself calls an organization.
        (
            '<meta name="author" content="Hugging Face">'
            '<script type="application/ld+json">{"@type": "WebSite", "publisher": '
            '{"@type": "Organization", "name": "Hugging Face"}}</script>',
            "{Hugging Face}",
        ),
        # Some templates call the person's own site an Organization too.
        (
            '<script type="application/ld+json">{"@type": "BlogPosting", '
            '"author": {"@type": "Person", "name": "Shuyao Xu"}, "publisher": '
            '{"@type": "Organization", "name": "Shuyao Xu"}}</script>',
            "Shuyao Xu",
        ),
        ('<meta name="author" content="Qingyao Ai">', "Qingyao Ai"),
    ],
)
def test_organizations_are_braced_and_people_are_not(head, author):
    assert _web_entry(read(f"<title>A Post</title>{head}"))["author"] == author
