import json
from pathlib import Path

import httpx
import pytest

from bibcite import sources

SAMPLES = Path(__file__).parent / "samples"
KINDS = {".pdf": "application/pdf", ".html": "text/html; charset=utf-8"}


class SavedWeb:
    """The web as it was on 2026-12-29, cut to the addresses in samples/index.json.

    Pages are shortened to their head, the text around the title, their
    printed BibTeX and a few links; PDFs to one or two pages without fonts.
    Any other address answers 404.
    """

    def __init__(self) -> None:
        self.files: dict[str, str] = json.loads((SAMPLES / "index.json").read_text())
        self.answers: dict[str, httpx.Response] = {}
        # Sites that turn a browser's name away when a program carries it.
        self.refuse_browsers = {"microsoft.ai": 403}
        self.asked: list[str] = []

    def forget(self, *parts: str) -> None:
        """Make every address that contains one of these answer 404."""
        self.files = {u: f for u, f in self.files.items() if not any(p in u for p in parts)}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        if url in self.answers:
            return self.answers[url]
        refusal = self.refuse_browsers.get(request.url.host)
        if refusal and "Mozilla" in request.headers["User-Agent"]:
            return httpx.Response(refusal)
        if request.url.host == "hn.algolia.com":
            # A search for an address nobody posted is answered, with no hits.
            address = request.url.params["query"].removeprefix("https://").removeprefix("www.")
            url = f"https://hn.algolia.com/api/v1/search_by_date?query={address}"
            if url not in self.files:
                return httpx.Response(200, json={"hits": [], "nbHits": 0})
        if url not in self.files:
            return httpx.Response(404)
        path = SAMPLES / self.files[url]
        return httpx.Response(
            200,
            content=path.read_bytes(),
            headers={"content-type": KINDS.get(path.suffix, "text/plain")},
        )


@pytest.fixture
def saved_web(monkeypatch) -> SavedWeb:
    web = SavedWeb()

    def client(browser: bool = False) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(web),
            headers={"User-Agent": sources.BROWSER_UA if browser else sources.UA},
            follow_redirects=True,
        )

    monkeypatch.setattr(sources, "_client", client)
    return web
