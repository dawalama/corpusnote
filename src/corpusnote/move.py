"""Plan migrations under ordered corpus locks, publish, verify, then retire sources."""

import hashlib
import re
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from .errors import RejectedWrite
from .layout import corpus_root, page_path, validate_segment
from .pages import _dump_page, _split_frontmatter
from .storage import atomic_write, locked

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(\|[^\]]+)?\]\]")


@dataclass
class MigrationReport:
    planned: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@dataclass
class _Candidate:
    source: Path
    rel: str
    original: str
    fm: dict
    body: str

    @property
    def old_id(self):
        return f"{self.source.name}/{self.rel.removesuffix('.md')}"


def _roots(parent: Path):
    if parent.is_dir():
        for path in sorted(parent.iterdir()):
            if path.is_dir() and not path.name.startswith("."):
                yield corpus_root(parent, path.name)


def locate_workstream_corpora(corpora_root: Path, channel_id: str) -> list[str]:
    validate_segment(channel_id)
    return [
        root.name
        for root in _roots(corpora_root)
        if page_path(root, f"workstreams/{channel_id}.md").is_file()
    ]


def _publish(
    dst: Path, plan: list[_Candidate], report: MigrationReport, *, recover=False
):
    rewrites = {c.old_id: f"{dst.name}/{c.rel.removesuffix('.md')}" for c in plan}

    def rewrite(match):
        target = rewrites.get(match[1].strip())
        return f"[[{target}{match[2] or ''}]]" if target else match[0]

    staged = []
    for c in plan:
        target = page_path(dst, c.rel)
        body = _WIKILINK_RE.sub(rewrite, c.body)
        fm = dict(
            c.fm,
            corpus=dst.name,
            id=rewrites[c.old_id],
            checksum=hashlib.sha256(body.encode()).hexdigest(),
        )
        staged.append((c, target, _dump_page(fm, body)))
    # Never discard originals on a failed publication. Partial copies are conflicts
    # on a normal retry. Explicit recovery requires byte-identical destinations.
    for c, target, text in staged:
        if target.exists() and not recover:
            raise RejectedWrite("migration_changed")
        if not target.exists():
            atomic_write(target, text, exclusive=True)
    for c, target, text in staged:
        if (
            target.read_bytes() != text.encode()
            or page_path(c.source, c.rel).read_text(encoding="utf8") != c.original
        ):
            raise RejectedWrite("migration_changed")
    for c, target, text in staged:
        page_path(c.source, c.rel).unlink()
        report.moved.append(c.rel)
    report.moved.sort()


def move_workstream_page(
    corpora_root: Path, channel_id: str, src_corpus_id: str, dst_corpus_id: str
) -> str | None:
    validate_segment(channel_id)
    rel = f"workstreams/{channel_id}.md"
    src = corpus_root(corpora_root, src_corpus_id)
    dst = corpus_root(corpora_root, dst_corpus_id)
    if not src.is_dir():
        return None
    dst.mkdir(mode=0o700, exist_ok=True)
    with ExitStack() as stack:
        for root in sorted({src, dst}):
            stack.enter_context(locked(root))
        source = page_path(src, rel)
        if not source.is_file():
            return None
        if src == dst:
            return rel
        if page_path(dst, rel).exists():
            return None
        text = source.read_text(encoding="utf8")
        fm, body = _split_frontmatter(text)
        _publish(dst, [_Candidate(src, rel, text, fm, body)], MigrationReport())
        return rel


def migrate_project(
    corpora_root: Path,
    dst_corpus_id: str,
    project_id: str,
    *,
    recover: bool = False,
    dry_run: bool = False,
) -> MigrationReport:
    """Report ambiguous destinations and leave all conflicting sources intact."""
    report = MigrationReport()
    dst = corpus_root(corpora_root, dst_corpus_id)
    if not project_id or not corpora_root.is_dir():
        return report
    if not dry_run:
        dst.mkdir(mode=0o700, exist_ok=True)
    roots = list(_roots(corpora_root))
    with ExitStack() as stack:
        for root in roots:
            stack.enter_context(locked(root))
        candidates = []
        for root in roots:
            if root == dst:
                continue
            for path in sorted(root.rglob("*.md")):
                rel = path.relative_to(root).as_posix()
                if rel.startswith("workstreams/"):
                    continue
                try:
                    text = page_path(root, rel).read_text(encoding="utf8")
                    fm, body = _split_frontmatter(text)
                except (RejectedWrite, UnicodeError, OSError):
                    report.skipped.append(f"{root.name}/{rel}")
                    continue
                if fm.get("project_id") == project_id:
                    candidates.append(_Candidate(root, rel, text, fm, body))
        counts = Counter(c.rel for c in candidates)
        plan = []
        for c in candidates:
            target = page_path(dst, c.rel)
            if counts[c.rel] > 1 or (target.exists() and not recover):
                report.conflicts.append(c.old_id)
            else:
                plan.append(c)
        report.planned = sorted(c.rel for c in plan)
        if not dry_run:
            _publish(dst, plan, report, recover=recover)
    return report


def move_project_pages(
    corpora_root: Path, dst_corpus_id: str, project_id: str
) -> list[str]:
    return migrate_project(corpora_root, dst_corpus_id, project_id).moved
