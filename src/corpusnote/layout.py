"""Layout, path jail, and path utilities for corpusnote."""

from __future__ import annotations

import re
from pathlib import Path

from .errors import RejectedWrite
from .models import Corpus

_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")


def validate_segment(segment: str) -> None:
    """Validate a single path segment."""
    if not segment or not _SEGMENT_RE.fullmatch(segment) or segment.startswith("."):
        raise RejectedWrite("bad_id")


def validate_corpus_id(corpus_id: str) -> None:
    """Validate corpus ID (matches single path segment regex)."""
    if (
        not corpus_id
        or not _SEGMENT_RE.fullmatch(corpus_id)
        or corpus_id.startswith(".")
    ):
        raise RejectedWrite("bad_id")


def validate_relpath(relpath: str) -> list[str]:
    """Validate relative path segments, disallowing . and .. and special chars."""
    if not relpath or relpath.startswith("/") or relpath.startswith("\\"):
        raise RejectedWrite("path_escape")

    # Normalize forward slashes
    parts = Path(relpath).parts
    if not parts or "/".join(parts) != relpath:
        raise RejectedWrite("bad_id")

    for part in parts:
        if part in (".", "..") or part.startswith("."):
            raise RejectedWrite("path_escape")
        # If it ends with .md, validate the stem
        stem = part[:-3] if part.endswith(".md") else part
        if not stem or not _SEGMENT_RE.fullmatch(stem) or stem.startswith("."):
            raise RejectedWrite("bad_id")

    return list(parts)


def corpus_root(parent: Path, name: str) -> Path:
    validate_corpus_id(name)
    root = parent / name
    if root.is_symlink():
        raise RejectedWrite("symlink_escape")
    return root


def page_path(root: Path, relpath: str) -> Path:
    parts = validate_relpath(relpath)
    if root.is_symlink():
        raise RejectedWrite("symlink_escape")
    path = root
    for part in parts:
        path /= part
        if path.is_symlink():
            raise RejectedWrite("symlink_escape")
    return path


def resolve_page_path(
    corpus: Corpus, relpath: str, *, must_exist: bool = False
) -> Path:
    """Resolve and enforce path jail under corpus.root."""
    path = page_path(corpus.root, relpath)
    if must_exist and not path.is_file():
        raise RejectedWrite("missing_page")
    return path


def slugify_project(name: str) -> str:
    """Slugify project name for directories.

    Project name lowercased, with characters outside [a-z0-9._-] replaced by -,
    collapsed, and truncated to 80 characters.
    """
    if not name:
        return "project"
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-._")
    cleaned = re.sub(r"-+", "-", cleaned)
    if not cleaned:
        cleaned = "project"
    slug = cleaned[:80]
    return slug


def open_corpus(
    corpus_id: str,
    *,
    markdown_root: Path,
    qmd_config: Path,
    qmd_cache: Path,
) -> Corpus:
    """Open or initialize the three directories below trusted parent roots."""
    root, config_dir, cache_dir = (
        corpus_root(parent, corpus_id)
        for parent in (markdown_root, qmd_config, qmd_cache)
    )
    for directory in (root, config_dir, cache_dir):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    return Corpus(
        id=corpus_id,
        root=root,
        qmd_config=config_dir,
        qmd_cache=cache_dir,
    )
