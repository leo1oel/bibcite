"""Citing a web page or PDF that no academic index knows about."""

from __future__ import annotations

import sys

from .evidence import Document
from .fetch import fetch
from .lookup import look_up
from .pdf import UnreadablePdf, read_pdf
from .webpage import read_web_page

__all__ = ["Document", "read_document"]


def read_document(url: str) -> Document:
    """Everything known about the page or PDF at ``url``: first from itself,
    then, for what it leaves out, from public pages about it.

    Raises ``PageUnreadable`` when the address will not open, and
    ``SourceUnavailable`` when it may open later.
    """
    fetched = fetch(url)
    if fetched.is_pdf:
        try:
            document = read_pdf(fetched.url, fetched.data)
        except UnreadablePdf as e:
            document = Document(url=fetched.url, kind="PDF")
            document.note(("title", "author", "year"), "the PDF", f"damaged: {e}", fetched.url)
    else:
        document = read_web_page(fetched.url, fetched.text)
    if document.missing:
        print(
            f"[web] not in the {document.kind} itself: {', '.join(document.missing)}; "
            "looking elsewhere",
            file=sys.stderr,
        )
    look_up(document)
    return document
