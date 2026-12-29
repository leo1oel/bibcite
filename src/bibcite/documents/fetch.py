"""Getting one public document over the network, whole or not at all."""

from __future__ import annotations

import codecs
import ipaddress
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

import httpx

from .. import sources
from ..sources import PageUnreadable, SourceUnavailable

SECONDS = 25.0
LONGEST = 64 * 1024 * 1024
# Answers that depend on who asks or how often, unlike 404.
_REFUSED = frozenset({400, 401, 403, 406, 429, 503})
_LISTINGS = frozenset({"", "blog", "blogs", "news", "research", "articles", "posts", "publications"})


@dataclass
class Fetched:
    # The address to cite, see ``_lasting_address``.
    url: str
    data: bytes
    content_type: str = ""

    @property
    def is_pdf(self) -> bool:
        return b"%PDF-" in self.data[:1024]

    @property
    def text(self) -> str:
        stated = re.search(r"charset=[\"']?([\w.:-]+)", self.content_type, re.I)
        inside = re.search(rb"<meta[^>]+charset=[\"']?([\w.:-]+)", self.data[:4096], re.I)
        name = stated.group(1) if stated else inside.group(1).decode() if inside else "utf-8"
        try:
            codecs.lookup(name)
        except LookupError:
            name = "utf-8"
        return self.data.decode(name, "replace").lstrip("\ufeff")


def _lasting_address(asked: str, final: str) -> str:
    """File hosts redirect to a signed address that expires within the hour,
    and some blogs add a session number; a query that was not asked for is
    never part of what a reader should be sent to."""
    added = set(parse_qsl(urlsplit(final).query)) - set(parse_qsl(urlsplit(asked).query))
    return asked if added else final


def _sent_to_listing(asked: str, final: str) -> bool:
    """Some sites answer for a post they no longer have with their front page
    or the list of posts, whose title would be cited as the post's."""
    before, after = urlsplit(asked).path.strip("/"), urlsplit(final).path.strip("/").lower()
    return after in _LISTINGS and before.lower() != after and "/" in before


def _read(client: httpx.Client, url: str, deadline: float, limit: int) -> Fetched:
    left = max(0.1, deadline - time.monotonic())
    with client.stream("GET", url, timeout=min(10.0, left)) as response:
        response.raise_for_status()
        if _sent_to_listing(url, str(response.url)):
            raise PageUnreadable(f"it now leads to the list of posts at {response.url}")
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                raise PageUnreadable(f"it is larger than {limit // (1024 * 1024)} MB")
            if time.monotonic() > deadline:
                raise httpx.ReadTimeout("the download took too long", request=response.request)
        return Fetched(
            _lasting_address(url, str(response.url)),
            b"".join(chunks),
            response.headers.get("content-type", ""),
        )


def fetch(
    url: str,
    seconds: float = SECONDS,
    limit: int = LONGEST,
    browser_first: bool = True,
) -> Fetched:
    """Download ``url``.

    Some sites turn away anything that is not a browser, others turn away a
    browser's name on a program, so a refusal is answered by asking once more
    under the other name. ``PageUnreadable`` means asking again is useless,
    ``SourceUnavailable`` that it may work later.
    """
    deadline = time.monotonic() + seconds
    refusal: Exception | None = None
    for browser in (browser_first, not browser_first):
        if time.monotonic() > deadline:
            break
        try:
            with sources._client(browser=browser) as client:
                return _read(client, url, deadline, limit)
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 429 or status >= 500:
                refusal = SourceUnavailable(f"it answered {status}")
            else:
                refusal = PageUnreadable(f"the page answered {status}")
            if status not in _REFUSED:
                break
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            refusal = refusal or SourceUnavailable(f"{type(e).__name__}: {e}".rstrip(": "))
    raise refusal or SourceUnavailable("no answer in time")


def is_public_address(url: str) -> bool:
    """Whether a link found on a page may be followed: never one that points
    into the reader's own machine or network."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or "." not in host:
        return False
    if host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa")):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True
