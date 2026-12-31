<p align="center">
  <img src="assets/bibcite.svg" width="128" alt="bibcite logo">
</p>

<h1 align="center">bibcite</h1>

<p align="center">
  Turn an arXiv ID, DOI, paper title, web page, or PDF address into clean BibTeX, then keep the whole bibliography normalized and deduplicated.
</p>

<p align="center">
  <a href="https://pypi.org/project/bibcite-cli/"><img alt="PyPI" src="https://img.shields.io/pypi/v/bibcite-cli?color=6366f1"></a>
  <a href="https://pypi.org/project/bibcite-cli/"><img alt="Python" src="https://img.shields.io/pypi/pyversions/bibcite-cli"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/leo1oel/bibcite"></a>
</p>

`bibcite` resolves a paper to its published record when one exists, preserves arXiv links, canonicalizes venue names, and writes the result into a `.bib` file without breaking existing citation keys.
It is built for both terminal use and coding agents that need a dependable alternative to editing BibTeX by hand.

## Quick start with an agent

Install the bundled skill so your coding agent knows how to manage citations with `bibcite`:

```bash
npx -y skills add leo1oel/bibcite --skill bibcite --global --yes
```

Install the CLI once as well, or let the agent install it on the first bibliography task:

```bash
uv tool install bibcite-cli
```

You can then ask your agent to handle the bibliography in plain language:

```text
Add arXiv:1706.03762 to references.bib and cite it in main.tex.
Upgrade the arXiv entries in references.bib to their published versions.
Check and fix references.bib before submission.
```

The skill tells the agent to call `bibcite` for every `.bib` change, read the citation key from its JSON output, and use that exact key in `\cite{...}`.
The agent never needs to guess a key or edit a BibTeX entry by hand.

## Use the CLI directly

Install the command from PyPI if you have not already done so:

```bash
uv tool install bibcite-cli
```

Resolve a paper and add it to your bibliography:

```bash
bibcite add references.bib 1706.03762
```

The command prints a machine-readable result, including the stable citation key:

```json
{
  "query": "1706.03762",
  "action": "added",
  "key": "vaswani2017attention",
  "title": "Attention is All you Need",
  "venue": "Advances in Neural Information Processing Systems (NIPS)",
  "published": true,
  "source": "semanticscholar",
  "file": "references.bib",
  "tidied": true
}
```

You can now cite it as `\cite{vaswani2017attention}`.
Running the same command again is safe: `bibcite` detects the existing entry and does not add a duplicate.

When `add` writes a new entry, it runs [bibtex-tidy](https://github.com/FlamingTempura/bibtex-tidy) automatically unless you pass `--no-tidy`.
It uses a globally installed `bibtex-tidy` command when available and otherwise runs it through `npx --yes bibtex-tidy`.
`npx` downloads the formatter automatically on first use, so the agent-first setup does not require a separate `bibtex-tidy` installation.
The JSON result reports `"tidied": true` when formatting succeeds.

If neither `bibtex-tidy` nor `npx` is available, or if the formatter fails, the entry remains written but the command exits with code `1` and reports `"tidied": false`.
An `"action": "exists"` result also reports `"tidied": false` because no file change occurred, so `add` skips the formatting pass.
Run `bibcite tidy references.bib` or `bibcite fix references.bib` when you want to format an existing file.

You can also try a one-off command without installing `bibcite`:

```bash
uvx --from bibcite-cli bibcite get "Attention is all you need"
```

## What it handles

- It accepts arXiv IDs and URLs, arXiv DOIs such as `10.48550/arXiv.1706.03762`, standard DOIs, paper titles, and the address of a web page or PDF.
- It cites blog posts, documentation, and reports that no index carries from what they say about themselves, looks up what they leave out, and names the source of every value; see [Cite a web page or PDF](#cite-a-web-page-or-pdf).
- It searches for a published version before falling back to an arXiv preprint, and it reports when source outages make that check incomplete.
- It canonicalizes journal, conference, and workshop names against the bundled venue table, including year-sensitive names such as NIPS and NeurIPS.
- It assigns the correct BibTeX entry type and field, such as `@inproceedings` with `booktitle` or `@article` with `journal`.
- It deduplicates by arXiv ID, DOI, exact title, and similar titles from the same first author.
- It upgrades preprints in place while preserving citation keys already used by your LaTeX source.

## Commands

| Command | Purpose |
| --- | --- |
| `bibcite get <query>` | Preview resolved BibTeX without writing a file. |
| `bibcite add <file> <query>` | Resolve, deduplicate, add, and tidy an entry. |
| `bibcite add <file> --bibtex "..."` | Normalize and add a raw BibTeX entry. |
| `bibcite add <file> --from ids.txt` | Add one query per line and tidy once at the end. |
| `bibcite upgrade <file>` | Replace arXiv entries with published records when available. |
| `bibcite check <file>` | Find missing fields, duplicates, preprints, and all-caps author names without changing the file. |
| `bibcite tidy <file>` | Apply the canonical `bibtex-tidy` formatting rules. |
| `bibcite fix <file>` | Upgrade preprints, tidy the file, and run the checks in one command. |
| `bibcite remove <file> <key>` | Remove an entry by citation key. |
| `bibcite rules` | Print the citation key and preprint rules as JSON, for other programs. |

### Share the rules with another program

A program that has to agree with `bibcite` without running it on each entry can read the rules instead of copying them:

```bash
uvx --from bibcite-cli==<version> --python 3.13 bibcite rules > bibcite-rules.json
```

Name an exact version, and a Python version too, because `letters` follows that Python's Unicode database.
`bibcite rules` first appears in the release after 0.6.16.

The file is one JSON object, written in ASCII:

| Field | Content |
| --- | --- |
| `format` | `1`. It changes only when a field changes meaning or goes away. |
| `bibcite`, `unicode` | The versions that wrote the file. |
| `patterns` | `steps` for running the patterns outside Python, with `word`, `space` and `i_variants`. |
| `citation_key` | `steps` in words, with the `template`, the two author separators, the defaults, `stopwords` and `letters` they name. |
| `organization` | `steps` for bracing teams in an index's author list, with `separator`, `team_word_pattern`, `ai_pattern` and `never_braced_with`. |
| `preprint` | `steps`, `venue_pattern` and `link_pattern`. No pattern in the file uses look-around, so Rust's `regex` compiles them. |
| `examples` | Inputs and results for `citation_key`, `organization` and `preprint_venue`, to test a reader against. |

The venue table is not repeated in this file.
It is `bibcite/data/strings.bib` and `bibcite/venues.py` inside the same release's distributions.

### Cite a web page or PDF

Give `bibcite` the address and nothing else:

```bash
bibcite add references.bib https://microsoft.ai/pdf/Frontier-Pre-training-at-Microsoft-AI.pdf
```

It reads the document first: a page's metadata, its own BibTeX, and the date and byline around its title; a PDF's first page, properties, and printed BibTeX.
A page that shows no text until a browser runs its scripts gives no title of its own, a label such as "Technical Report" is never taken for an author, and a copy of an arXiv record (alphaXiv, for one) is dated by the arXiv id rather than its latest version.
If the title, author, or year is still missing, it looks for up to 18 seconds in public pages about that document: arXiv's record when the PDF carries an arXiv stamp, the website a PDF prints for itself when that page links the file, the site's feed, the PDF a web page links on its own site, the home page, and the page that announces the file.
A page and a PDF fill each other's gaps, author or year, only when they are shown to be one work: the page links the file and its title names the PDF's, or its description is that title.
When you cite a page, a PDF it links that prints the page as its website also counts.
As a last resort it infers the year from dated records on both sides of the publication, such as the newest arXiv paper it cites or the day its model appeared on Hugging Face, and its first submission to Hacker News, and only when both fall in the same year.
That search sends the document's address, without its query string, to Hacker News.
A field without a reliable source stays empty.

If you have downloaded the PDF already, for instance because the site refuses `bibcite`, hand over the copy along with its address:

```bash
bibcite add references.bib https://microsoft.ai/pdf/mai-thinking-1.pdf --pdf mai-thinking-1.pdf
```

The file is read in place of downloading it, the entry still cites the address, and missing fields are still looked up elsewhere.
`--pdf` works with `get` and `add`, not with `--from` or `--bibtex`.

The JSON result says where each value comes from and what is left to do (shortened here):

```json
{
  "action": "added",
  "key": "microsoftai2026frontier",
  "missing": [],
  "conflicts": [],
  "evidence": {
    "document": "PDF",
    "fields": {
      "title": {
        "status": "read",
        "value": "Frontier Pre-training at Microsoft AI",
        "from": "original",
        "source": "PDF properties"
      },
      "year": {
        "status": "read",
        "value": "2026",
        "from": "elsewhere",
        "source": "the page that announces it, “Frontier Pre-training at Microsoft AI”: the page's own BibTeX",
        "url": "https://microsoft.ai/news/frontier-pre-training-at-microsoft-ai/"
      }
    }
  }
}
```

| Key | Meaning |
| --- | --- |
| `status` | `read`: a value was found. `not_read`: none was. `conflict`: the value found differs from the one in the file. |
| `from` | `original`: the document says so. `elsewhere`: another public page says so. `inferred`: worked out from dated records or from the address. |
| `stand_in` | The document names no author, so the site's name takes that place. |
| `checked` | For a field that was not read, every place that was looked at and what it had. |
| `clues` | Hints for a person to follow, never written into the entry. |
| `next_step` | What to do about missing or conflicting fields, including the command to run. |

Adding an address that the file already cites never changes or drops a value there.
Empty fields are filled, and values that differ are listed under `conflicts` as `in_file` and `found`; pass `--replace` to take the document's values.
If the address cannot be read now, an existing entry is left as it is.

An entry is `@misc` with `howpublished = {\url{...}}`, which every conference `.bst` prints, because `@online` is biblatex-only and would be dropped.
A PDF whose own BibTeX says `@techreport` keeps that type and its `institution`.

### Common workflows

Preview a result as BibTeX or JSON:

```bash
bibcite get 1706.03762
bibcite get 10.1109/CVPR52688.2022.01167 --json
```

Add raw BibTeX from the clipboard:

```bash
pbpaste | bibcite add references.bib --bibtex -
```

Replace a bad entry while keeping its current key:

```bash
bibcite add references.bib "correct paper title" --key existingKey
```

Check what would be upgraded without writing the file:

```bash
bibcite upgrade references.bib --dry-run
```

Web pages, reports, books, and theses are not treated as preprints unless they name one, such as an arXiv or bioRxiv identifier or link, so `check` and `upgrade` pass over them.
An entry with no journal, booktitle, or link and none of those types still counts, since it may be a paper typed in without its venue.

Mark a confirmed preprint-only entry with `pubstate = {preprint}` if you want `check` and `upgrade` to leave it alone.

## How resolution works

For arXiv IDs and titles, `bibcite` collects paper metadata and checks publication sources in a cascade derived from [PaperMemory](https://github.com/vict0rsch/PaperMemory): DBLP, Semantic Scholar, Crossref, and OpenAlex.
Google Scholar scraping is excluded so CAPTCHA challenges cannot delay publication lookup.
A published match must have the same normalized title or pass a guarded title-drift check, have a plausible publication year, and name a non-preprint venue.
A DOI resolves through Crossref, except ACL Anthology DOIs (`10.18653/v1/...`), which use the Anthology's own BibTeX export because Crossref's copy drops given names; Crossref is the fallback when the Anthology cannot answer.
A DOI that Crossref does not know, such as a Zenodo or figshare DOI, resolves through doi.org's own BibTeX.
A bioRxiv or medRxiv DOI or URL resolves to the journal version when bioRxiv lists one.
Year and venue are written only from DBLP, Crossref, the ACL Anthology, or doi.org.
When only Semantic Scholar or OpenAlex reports a published version, `get` and `add` write the arXiv preprint and add `needs_review` to the JSON, and `upgrade` leaves the entry alone and reports `unverified_source`.
JMLR articles take `number` and `pages` from jmlr.org's own BibTeX (`number = {140}`, `pages = {1--67}`) instead of DBLP's `140:1--140:67`.
Workshop venues, including workshop tracks such as ICLR's, are never canonicalized to the main conference.

DBLP requests are single-attempt, with short connection/read timeouts and a shared four-second scheduling budget for exact and title-drift lookup.
Socket timeouts apply per network phase, so this budget is not a hard end-to-end deadline.
Published DBLP records are constructed from the search response, without another request for a BibTeX export.
A failed or unfinished DBLP check stays incomplete rather than being treated as evidence that a paper is unpublished.

Successful published matches are cached at `~/.cache/bibcite/published.json`.
Preprint-only results are never cached because a paper may be published later.
Use `--no-cache` or set `BIBCITE_NO_CACHE=1` to bypass the cache.

## Configuration

Set `BIBCITE_STRINGS=/path/to/strings.bib` to use your own venue table, or place one at `~/.config/bibcite/strings.bib`.

These optional environment variables improve source reliability:

| Variable | Effect |
| --- | --- |
| `OPENALEX_API_KEY` | Uses your OpenAlex quota instead of the anonymous shared pool. |
| `S2_API_KEY` | Uses a private Semantic Scholar quota. |
| `BIBCITE_MAILTO` | Sends your contact email to the Crossref and OpenAlex polite pools. |
| `BIBCITE_PUBLIC_SERVICE_URL` | Routes keyless OpenAlex, Semantic Scholar, and Crossref requests through an HTTPS `/v1/query` service supplied by the embedding application. |
| `BIBCITE_CORE_SOURCES` | Overrides the sources required for a trustworthy publication check. |
| `BIBCITE_NO_CACHE=1` | Disables the local publication cache. |

## Exit codes and agent use

`add`, `remove`, `upgrade`, `check`, and `fix` print JSON on standard output and send diagnostics to standard error.
This keeps their output easy to parse from scripts and agents.

| Code | Meaning |
| --- | --- |
| `0` | The command completed successfully. |
| `1` | A file, lint, or formatting problem remains. |
| `2` | The paper, web page, or requested entry could not be found or read. |
| `3` | Publication sources or an internal tool failed. |

Agents should call `bibcite add <file> <query>` and use the returned `key` in `\cite{...}`.
For a web page or PDF they should also read `missing`, `conflicts`, and `next_step`, and never fill a missing field with a guess.
They should never modify `.bib` entries directly because doing so bypasses deduplication, venue normalization, and stable-key handling.

## Development

The package version comes from the Git release tag, so GitHub's "Source code" archives cannot be installed directly.
Install from PyPI or from a Git clone.

```bash
git clone https://github.com/leo1oel/bibcite.git
cd bibcite
uv sync --all-groups
uv run pytest
```

Install the checkout as an editable command while developing:

```bash
uv tool install --editable .
```

## Acknowledgements

Inspired by [PaperMemory](https://github.com/vict0rsch/PaperMemory), with formatting by [bibtex-tidy](https://github.com/FlamingTempura/bibtex-tidy) and metadata from arXiv, DBLP, Semantic Scholar, Crossref, OpenAlex, and the ACL Anthology.

## License

`bibcite` is available under the [MIT License](LICENSE).
