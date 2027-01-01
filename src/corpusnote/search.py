"""Search protocol and FakeIndex for testing and offline retrieval."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Protocol

from .errors import CorpusNoteError
from .layout import resolve_page_path
from .models import Corpus, SearchHit
from .pages import read_page
from .policy import reference, visible
from .scrub import scrub_text


class SearchIndex(Protocol):
    def search(
        self,
        corpus: Corpus,
        query: str,
        *,
        limit: int = 8,
        include_handoffs: bool = False,
        extra_secrets: tuple[str, ...] = (),
    ) -> list[SearchHit]: ...


class MarkdownScanIndex:
    """Read only changed Markdown files on subsequent searches."""

    def __init__(self, cache_size: int = 2048):
        self._load = lru_cache(maxsize=cache_size)(self._read)

    @staticmethod
    def _read(corpus, rel, revision):
        return read_page(corpus, rel)

    def pages(self, corpus):
        if corpus.root.is_symlink():
            return
        for path in sorted(corpus.root.rglob("*.md")):
            rel = path.relative_to(corpus.root).as_posix()
            try:
                stat = resolve_page_path(corpus, rel).stat()
                yield self._load(
                    corpus,
                    rel,
                    (
                        stat.st_dev,
                        stat.st_ino,
                        stat.st_ctime_ns,
                        stat.st_mtime_ns,
                        stat.st_size,
                    ),
                )
            except (OSError, UnicodeError, CorpusNoteError):
                continue

    def search(
        self,
        corpus,
        query,
        *,
        limit=8,
        include_handoffs=False,
        extra_secrets=(),
        references_only=False,
    ):
        query = scrub_text(query, extra_secrets)[0].lower().strip()
        if not query or limit <= 0:
            return []
        terms = [t for t in query.split() if len(t) >= 2] or [query]
        hits = []
        for page in self.pages(corpus):
            rel = page.relpath
            fm = page.frontmatter
            if not visible(fm) or (references_only and not reference(page)):
                continue
            if not include_handoffs and rel.startswith(("handoffs/", "inbox/")):
                continue
            title = str(fm.get("title", Path(rel).stem))
            text = f"{fm.get('title','')} {page.body}".lower()
            score = sum(t in text for t in terms)
            if score:
                hits.append(SearchHit(rel, title, float(score)))
        return sorted(hits, key=lambda hit: -hit.score)[:limit]


class FakeIndex:
    def __init__(self, hits_by_corpus=None):
        self.hits_by_corpus = hits_by_corpus or {}

    def search(
        self, corpus, query, *, limit=8, include_handoffs=False, extra_secrets=()
    ):
        if not query.strip():
            return []
        return [
            hit
            for hit in self.hits_by_corpus.get(corpus.id, [])
            if include_handoffs or not hit.relpath.startswith(("handoffs/", "inbox/"))
        ][:limit]


class QmdSearchIndex:
    def search(
        self, corpus, query, *, limit=8, include_handoffs=False, extra_secrets=()
    ):
        from .qmd_cli import qmd_search

        return qmd_search(
            corpus,
            query,
            limit=limit,
            include_handoffs=include_handoffs,
            extra_secrets=extra_secrets,
        )


_DEFAULT_SEARCH_INDEX: SearchIndex = MarkdownScanIndex()


def set_search_index(index: SearchIndex) -> None:
    global _DEFAULT_SEARCH_INDEX
    _DEFAULT_SEARCH_INDEX = index


def get_search_index() -> SearchIndex:
    return _DEFAULT_SEARCH_INDEX


def search(
    corpus: Corpus,
    query: str,
    *,
    limit: int = 8,
    include_handoffs: bool = False,
    extra_secrets: tuple[str, ...] = (),
    index: SearchIndex | None = None,
    references_only: bool = False,
) -> list[SearchHit]:
    """Search the corpus using the configured search index."""
    scrubbed_query, _ = scrub_text(query, extra_secrets)
    backend = index if index is not None else get_search_index()
    options = (
        {"references_only": True}
        if references_only and isinstance(backend, MarkdownScanIndex)
        else {}
    )
    return backend.search(
        corpus,
        scrubbed_query,
        limit=limit,
        include_handoffs=include_handoffs,
        extra_secrets=extra_secrets,
        **options,
    )
