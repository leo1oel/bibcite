"""Between the words a page shows and the TeX a .bib file holds."""

import re

from bibtexparser.latexenc import latex_to_unicode

_ESCAPES = {
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_IS_TEX = re.compile(r"\\[A-Za-z&%$#_{]|\$[^$]*[\\^_{][^$]*\$")


def to_tex(text: str) -> str:
    """Words as a .bib file must spell them. "R&D" unescaped stops LaTeX, and
    an unmatched brace swallows the entries that follow. Text that is TeX
    already, as titles on math blogs are, stays as it is."""
    depth = 0
    for c in text:
        depth += (c == "{") - (c == "}")
        if depth < 0:
            break
    if depth:
        text = text.replace("{", "").replace("}", "")
    if _IS_TEX.search(text):
        return text
    return re.sub(r"[&%$#_~^]", lambda m: _ESCAPES[m.group(0)], text)


def from_tex(text: str) -> str:
    """The words a field shows, for comparing it with a page's."""
    text = text.replace(r"\textasciitilde", "~").replace(r"\textasciicircum", "^")
    text = re.sub(r"\\([&%$#_{}])", r"\1", text)
    return " ".join(latex_to_unicode(text).replace("{", "").replace("}", "").split())
