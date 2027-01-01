# corpusnote

Local markdown vaults with keyword search, one directory per customer, and token-capped prompt packs.

Each corpus is a folder of markdown pages. Writes stay inside that folder, secrets are scrubbed before they hit disk, and a pack builder assembles a bounded prompt from confirmed rules, handoffs, and search hits. There is no network call and no model call in the library.

Requires Python 3.11+. Runtime dependency is PyYAML.

## Install

```bash
pip install -e .
```

The console script is `corpusnote`.

```bash
pip install -e ".[test]"
pytest
```

## Layout

`open_corpus` creates these three directories when they are absent. New directories are mode `0700`:

```text
markdown_root/{corpus_id}/     pages
qmd_config/{corpus_id}/        qmd config
qmd_cache/{corpus_id}/         qmd cache
```

Page files are written mode `0600`. A corpus id and each path segment must match `^[a-z0-9][a-z0-9._-]{0,80}$` and must not start with a dot. Absolute paths, `..`, and symlinks at the corpus directory or in a page path are rejected.

Pages the library writes:

| Path | Kind |
| --- | --- |
| `projects/{slug}/notes/{session_id}.md` | session note, body capped near 3,000 characters |
| `handoffs/{session_id}.md` | full handoff (16,000 characters) |
| `uploads/{slug}.md` | ingested text |
| `rules/{slug}.md` | human rule, unconfirmed until `confirm_rule` |
| `workstreams/{channel_id}.md` | workstream page, moved between corpora |

## Command line

`--root` defaults to the current directory. Markdown lives in `{root}/corpora` unless `--root` itself is named `corpora`.

```bash
corpusnote search --corpus acme "deploy notes"
corpusnote search --corpus acme --root /path/to/vault --limit 8 "deploy notes"
corpusnote get --corpus acme --page projects/acme/notes/sess-1.md
```

`search` prints `score`, relative path, and title. `get` prints the page body. Exit status is `0` on success, `2` when the page is missing, and `1` on other errors.

The CLI search walks markdown in that corpus. It skips `handoffs/` and `inbox/` unless you use the library with `include_handoffs=True`. It also skips pages marked rejected, private, superseded, or draft.

## Library

```python
from pathlib import Path

from corpusnote import (
    Capture,
    Verification,
    assemble_pack,
    capture,
    confirm_rule,
    open_corpus,
    propose_rule,
    read_page,
    search,
    PackRequest,
)

corpus = open_corpus(
    "acme",
    markdown_root=Path("data/corpora"),
    qmd_config=Path("data/qmd-config"),
    qmd_cache=Path("data/qmd-cache"),
)

pages = capture(
    corpus,
    Capture(
        session_id="sess-1",
        project="Acme",
        workstream_id=None,
        goal="Ship the export",
        output_summary="Export writes a zip.",
        verification=Verification(exit_code=0, passed=True),
    ),
)

propose_rule(corpus, slug="export", title="Export", body="Write a zip.", project="Acme")
confirm_rule(corpus, "rules/export.md", confirmed_by="ada")

hits = search(corpus, "export", limit=8)
page = read_page(corpus, hits[0].relpath)

pack = assemble_pack(
    corpus,
    PackRequest(goal="Ship the export", project="Acme", workstream_id=None, parent_session_id="sess-1"),
)
```

`write_page` refuses `kind: rule` and always stores `confirmed: false`. Rules go through `propose_rule`, then `confirm_rule`. A rule body that contains a denylisted instruction phrase is rejected. A pack copies a rule only when it is confirmed, active, human-sourced, and its `project` is empty or matches the request.

`assemble_pack` caps the pack at `budget_tokens` (default 2000, counted as 4 characters per token). It reserves up to 800 tokens when eligible hits exist. Citations, headings and separators count toward the cap. Rules and compiled claims are selected whole. It does not raise when the vault cannot be read; the pack comes back empty with a warning. Dropped sections are listed on `pack.omitted`.

`scrub_text` redacts private keys, database URLs with passwords, bearer tokens, common key prefixes, assignment-style secrets, and any extra strings you pass. Page bodies, nested metadata values, upload titles, search queries and qmd query arguments are scrubbed before use. Sensitive paths and metadata keys are rejected. When a title requires redaction, each upload gets a unique filename to prevent collisions. Use non-sensitive project and session identifiers. `extra_secrets` stays in memory for that call and is not stored on the pack.

## Writes and migrations

Treat the configured parent directories and local file editors as trusted. Corpusnote validates paths and rejects symlinks. Local writers coordinate using advisory corpus locks. Each page is published from a same-directory temporary file at mode `0600`. A note and a handoff remain two separate writes. Editors outside the library do not participate in its locks. Pass `expected_checksum=page.frontmatter["checksum"]` to `write_page` to reject stale body updates. Metadata-only edits do not change the body checksum.

`write_page` reserves `rules/`, `state/`, and `projects/{slug}/state.md` for the corresponding workflows. Existing project paths are preserved. The compiler rejects incompatible project names or IDs that map to the same state page. Generic writes reject overwriting a page with a different nonempty project ID.

```python
from corpusnote import migrate_project

preview = migrate_project(corpus.root.parent, "archive", "project-1", dry_run=True)
if not preview.conflicts and not preview.skipped:
    report = migrate_project(corpus.root.parent, "archive", "project-1")
    print(report.moved)
```

Migration scans sibling corpora for the supplied project ID. Use globally unique IDs. Duplicate destinations and existing files are conflicts. Non-conflicting pages can still move. The planner rewrites links within the selected set and verifies all copies before removing sources. The legacy `move_project_pages` function returns the moved paths.

If publication is interrupted, inspect the report and files. Retry the same operation with `recover=True` to accept existing copies only when their bytes match the planned output. A mismatch raises `RejectedWrite` and leaves sources in place. A filesystem failure during cleanup can leave duplicate copies that need manual reconciliation. The migration uses hard links for exclusive publication on the destination filesystem.

## Compiled knowledge

```python
from corpusnote import compile_claim, digest_compiled_state, rebuild_compiled_state

result = compile_claim(
    corpus, project="Acme", statement="Exports include a manifest.",
    topic="export-format", provenance=["sess-1"],
)
digest = digest_compiled_state(corpus, project="Acme")
claims = rebuild_compiled_state(corpus, result.state_relpath)
```

Use `compile_capture` separately from `capture` to compile session outcomes. A passing verification with exit code zero can contribute a fact. Failed checks produce local dead ends and unverified outcomes remain hypotheses. Direct calls to `compile_claim` are trusted assertions by default. For agent entities, authoritative claims require an explicit verified or accepted stance for facts, or a proven, canonical or verified stance for patterns, plus provenance. Replaying the same claim with the same evidence returns `unchanged`.

The compiler stores a bounded current view and a growing history of sanitized input events, decisions and resolved claim IDs in the same Markdown frontmatter. Both update together. On the first update of a legacy page, existing claims become the replay baseline. Rebuilding requires intact history. Removing a claim from the current view does not erase its history. Include history in retention and deletion procedures.

An unchanged retry skips promotion so stale evidence cannot replace newer shared knowledge. Local compilation and promotion are separate writes. If promotion fails after a local commit, review the shared page before resubmitting with fresh provenance.

Sharing requires `scope="general"` and a `commons_corpus`. Promotion regenerates the topic from the sanitized statement and omits local entity, project IDs and evidence references. Supply additional names and aliases through `redact_terms`. Automatic redaction cannot identify every confidential detail. Review existing shared files separately since upgrades do not rewrite them.

## Search index

The default `MarkdownScanIndex` checks file revisions on each scan and caches up to 2,048 parsed pages in memory. Use `MarkdownScanIndex(cache_size=0)` to disable caching. Pass an index instance to `search(..., index=...)` or `assemble_pack(..., index=...)` for per-call selection. `QmdSearchIndex()` uses the optional CLI and `FakeIndex` serves explicit test results. `set_search_index` remains available as a process-wide default.

For prompt selection, `assemble_pack` accepts `hit_floor_tokens`, a `section_order` permutation of `("rules", "compiled", "handoff", "workstream")`, and an optional `token_counter` callable that returns the token count for a string. The default estimate uses four characters per token. Search hits follow the context sections. Linked references use the same visibility rules as direct hits.

Run `PYTHONPATH=src python benchmarks/search.py 1000` to measure a cold scan, a repeated scan and a scan after one edit on temporary synthetic pages.

`qmd` is optional and is not what the CLI calls. `qmd_update` rewrites that corpus's `index.yml` and runs `qmd update`. `qmd_search` runs `qmd search` with a stripped environment (`PATH`, `HOME`, `LANG`, plus the corpus config and cache dirs), a 20 second timeout, and the corpus config directory as the working directory. A missing binary, timeout, bad JSON, or non-zero exit raises `SearchUnavailable`.

## Errors

| Exception | When |
| --- | --- |
| `RejectedWrite` | Bad id, path or symlink escape, rule written through `write_page`, injection in a rule, or confirming a page that is not a human rule |
| `MissingPage` | Page absent, or the path escapes the corpus root |
| `SearchUnavailable` | qmd cannot run or its output cannot be used |

## License

MIT. See [LICENSE](LICENSE).
