"""Finding the dates written in a text."""

import re
from dataclasses import dataclass
from datetime import date

_MONTHS = (
    "january february march april may june july august september october "
    "november december"
).split()
_MONTH = r"(?P<mon>" + "|".join(rf"{m[:3]}(?:{m[3:]})?" for m in _MONTHS) + r"|sept)\b\.?"
_YEAR = r"(?P<y>(?:19|20)\d{2})(?!\d)"
_DAY = r"(?P<d>0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        rf"(?<!\d){_YEAR}\s*年\s*(?P<m>1[0-2]|0?[1-9])\s*月(?:\s*(?P<d>[12]\d|3[01]|0?[1-9])\s*日)?",
        rf"(?<![\d./-]){_YEAR}[-/.](?P<m>1[0-2]|0?[1-9])[-/.](?P<d>[12]\d|3[01]|0?[1-9])(?!\d)",
        rf"\b{_MONTH}\s*{_DAY}\s*,?\s*{_YEAR}",
        rf"(?<!\d){_DAY}\s+(?:of\s+)?{_MONTH}\s*,?\s*{_YEAR}",
        rf"\b{_MONTH}\s*,?\s*{_YEAR}",
        rf"(?<![\d./-])\d{{1,2}}[/.]\d{{1,2}}[/.]{_YEAR}",
    )
]


@dataclass(frozen=True)
class FoundDate:
    year: int
    month: int
    day: int
    text: str
    start: int
    end: int


def _plausible(year: int) -> bool:
    return 1900 <= year <= date.today().year + 1


def find_dates(text: str) -> list[FoundDate]:
    """Every date with at least a month, in reading order."""
    found: list[FoundDate] = []
    for pattern in _PATTERNS:
        for m in pattern.finditer(text):
            if any(m.start() < f.end and f.start < m.end() for f in found):
                continue
            parts = m.groupdict()
            month = 0
            if parts.get("mon"):
                month = [n[:3] for n in _MONTHS].index(parts["mon"][:3].lower()) + 1
            elif parts.get("m"):
                month = int(parts["m"])
            year = int(parts["y"])
            if _plausible(year):
                found.append(
                    FoundDate(
                        year, month, int(parts.get("d") or 0), m.group(0), *m.span()
                    )
                )
    return sorted(found, key=lambda f: f.start)


def year_of(text: str) -> str:
    """The year of a value that is meant to be a date, such as a meta tag."""
    dates = find_dates(text)
    if dates:
        return str(dates[0].year)
    m = re.search(r"(?<!\d)((?:19|20)\d{2})", text)
    return m.group(1) if m and _plausible(int(m.group(1))) else ""


def year_in_path(path: str) -> str:
    """The year a page puts in its own address.

    Blog engines write ``/2015/05/21/title`` or ``/2026-11-25-title``. Only a
    whole path segment or a full leading date counts; a query string or a slug
    can hold any number at all.
    """
    for segment in path.split("?")[0].split("#")[0].split("/"):
        m = re.fullmatch(r"((?:19|20)\d{2})", segment) or re.match(
            r"((?:19|20)\d{2})[-_](?:0[1-9]|1[0-2])[-_](?:0[1-9]|[12]\d|3[01])(?!\d)",
            segment,
        )
        if m and _plausible(int(m.group(1))):
            return m.group(1)
    return ""
