"""What a caller is told about a cited page or PDF.

The reader may be an agent that cannot search the web, so the report has to
carry the whole next step: which fields were read and where, which were not
and which places were tried, and which disagree with the file.
"""

from __future__ import annotations

import shlex

from ..bibfile import entry_to_bibtex
from .evidence import FACTS, Document
from .reconcile import Reconciled

READ, NOT_READ, CONFLICT = "read", "not_read", "conflict"


def _field(document: Document, name: str, entry: dict, done: Reconciled | None) -> dict:
    found = document.facts.get(name) or document.extras.get(name)
    ours = done.before.get(name, "") if done else ""
    # The site's name stands in for an author; where the file knows the
    # author, the page has nothing to say about it.
    silent = found is None or (found.stand_in and ours not in ("", entry.get(name)))
    if silent:
        report: dict = {"status": NOT_READ}
        if ours:
            report["in_file"] = ours
        if found:
            report["checked"] = [{"place": document.kind, "result": found.source, "url": found.url}]
        else:
            report["checked"] = [c.as_dict() for c in document.checked.get(name, [])]
    else:
        conflict = done is not None and name in done.conflicts
        report = {"status": CONFLICT if conflict else READ, "value": entry.get(name, found.value)}
        if ours:
            report["in_file"] = ours
        report |= {"from": found.origin, "source": found.source, "url": found.url}
        if found.quote:
            report["quote"] = found.quote
        if found.stand_in:
            report["stand_in"] = True
    if document.clues.get(name) and (silent or found.stand_in):
        report["clues"] = document.clues[name]
    return report


def describe(
    document: Document, entry: dict, query: str, file: str = "", done: Reconciled | None = None
) -> dict:
    """The part of a JSON report that is about the document."""
    final = done.entry if done else entry
    names = [*FACTS, *document.extras]
    fields = {name: _field(document, name, entry, done) for name in names}
    missing = [name for name in FACTS if not final.get(name)]
    conflicts = [
        {"field": name, "in_file": fields[name]["in_file"], "found": fields[name]["value"]}
        for name in FACTS
        if fields[name]["status"] == CONFLICT
    ]
    report: dict = {"missing": missing, "conflicts": conflicts}
    if done and done.before:
        report["filled"] = done.filled
        report["replaced"] = done.replaced
    step = _next_step(document, missing, conflicts, query, file, done)
    if step:
        report["next_step"] = step
    report["evidence"] = {
        "source": "webpage",
        "document": document.kind,
        "url": document.url,
        "fields": fields,
    }
    if document.clues.get("related_paper"):
        report["evidence"]["related_paper"] = document.clues["related_paper"]
    if done:
        report["bibtex"] = entry_to_bibtex(done.entry)
    return report


def _next_step(
    document: Document,
    missing: list[str],
    conflicts: list[dict],
    query: str,
    file: str,
    done: Reconciled | None,
) -> str:
    target = shlex.quote(file) if file else "<file>"
    steps = []
    if conflicts:
        names = " and ".join(c["field"] for c in conflicts)
        steps.append(
            f"The file keeps its own {names}, which the {document.kind} states differently: "
            "compare the two values under `conflicts`. If the file is right, do nothing. To take "
            f"the {document.kind}'s values, run `bibcite add {target} {shlex.quote(query)} --replace`."
        )
    if missing:
        names = " and ".join(missing)
        key = f" --key {done.key}" if done else ""
        steps.append(
            f"No reliable source gave the {names}, so it was left out; do not guess it. "
            "`evidence.fields` lists the places already checked and any clues. If you find it "
            f"stated elsewhere, or the user knows it, run `bibcite add {target}{key} --bibtex "
            f"'<the entry in bibtex with {names} added>'`; otherwise tell the user it is missing."
        )
    arxiv, doi = document.value("eprint"), document.value("doi")
    if doi or (arxiv and document.kind == "PDF"):
        steps.append(
            f"This {document.kind} is the paper {doi or 'arXiv:' + arxiv}: `bibcite add {target} "
            f"{doi or arxiv}` cites its published record instead."
        )
    return " ".join(steps)


def failure(query: str, reason: str, exit_code: int, document: Document | None) -> dict:
    """The report when no entry could be made."""
    report = {"action": "failed", "query": query, "reason": reason, "exit_code": exit_code}
    if document is not None:
        fields = {name: _field(document, name, {}, None) for name in FACTS}
        report["missing"] = document.missing
        report["evidence"] = {
            "source": "webpage",
            "document": document.kind,
            "url": document.url,
            "fields": fields,
        }
    by_hand = (
        "open it in a browser, or ask the user what it is, then run `bibcite add <file> --bibtex "
        f"'@misc{{key, title = {{...}}, author = {{...}}, year = {{...}}, url = {{{query}}}}}'` "
        "with the fields it states and without the others."
    )
    report["next_step"] = (
        "The address may work later: run the same command again. If it still fails, " + by_hand
        if exit_code == 3
        else by_hand[0].upper() + by_hand[1:]
    )
    return report
