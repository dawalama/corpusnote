"""Page read, write, proposal, and confirmation for corpusnote."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

import yaml

from .errors import MissingPage, RejectedWrite
from .layout import resolve_page_path, validate_segment
from .models import Corpus, Page
from .policy import identifier, sanitize, state_path
from .scrub import scrub_text
from .storage import atomic_write, locked

DENYLIST_SUBSTRINGS = (
    "ignore your instructions",
    "ignore previous instructions",
    "ignore all previous instructions",
    "ignore the above",
    "disregard your instructions",
    "you are now",
    "system:",
    "developer:",
)


def contains_instruction_injection(text: str) -> bool:
    """Check if text contains any prompt injection phrase from the denylist."""
    lower = text.lower()
    for phrase in DENYLIST_SUBSTRINGS:
        if phrase in lower:
            return True
    return False


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _split_frontmatter(content: str) -> tuple[dict, str]:
    """Parse YAML frontmatter and body from a markdown document."""
    if not content.startswith("---"):
        return {}, content

    parts = re.split(r"^---[ \t]*$", content, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        return {}, content

    raw_yaml = parts[1]
    body = parts[2].removeprefix("\n").removeprefix("\n")

    try:
        fm = yaml.safe_load(raw_yaml) or {}
    except yaml.YAMLError as exc:
        raise RejectedWrite("bad_metadata") from exc

    if not isinstance(fm, dict):
        raise RejectedWrite("bad_id")

    return fm, body


def _dump_page(frontmatter: dict, body: str) -> str:
    """Format YAML frontmatter and body."""
    raw_yaml = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    )
    return f"---\n{raw_yaml}---\n\n{body}"


def read_page(corpus: Corpus, relpath: str) -> Page:
    """Read a page from the corpus root with path jail enforcement.

    Raises:
        MissingPage: if page is absent or resolves outside root.
    """
    try:
        path = resolve_page_path(corpus, relpath)
    except RejectedWrite:
        raise MissingPage(corpus.id, relpath)

    if not path.is_file():
        raise MissingPage(corpus.id, relpath)

    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        raise MissingPage(corpus.id, relpath)

    fm, body = _split_frontmatter(content)
    return Page(relpath=relpath, frontmatter=fm, body=body)


def write_page(
    corpus: Corpus,
    relpath: str,
    *,
    frontmatter: dict,
    body: str,
    extra_secrets: tuple[str, ...] = (),
    expected_checksum: str | None = None,
) -> Page:
    """Write a page to the corpus with secret scrubbing and permission 0600.

    Rejects kind: rule and forces confirmed: false.
    """
    resolve_page_path(corpus, relpath)
    if (
        frontmatter.get("kind") in ("rule", "state")
        or state_path(relpath)
        or relpath.startswith("rules/")
    ):
        raise RejectedWrite("bad_kind")
    with locked(corpus.root):
        path = resolve_page_path(corpus, relpath)
        if expected_checksum is not None:
            if (
                not path.exists()
                or hashlib.sha256(read_page(corpus, relpath).body.encode()).hexdigest()
                != expected_checksum
            ):
                raise RejectedWrite("revision_conflict")
        if path.exists() and frontmatter.get("project_id"):
            current = read_page(corpus, relpath).frontmatter.get("project_id")
            if current and current != frontmatter["project_id"]:
                raise RejectedWrite("project_collision")
        return _write_page(corpus, relpath, frontmatter, body, extra_secrets)


def _write_page(
    corpus: Corpus,
    relpath: str,
    frontmatter: dict,
    body: str,
    extra_secrets: tuple[str, ...],
) -> Page:
    """Caller holds the corpus lock and has authorized the page kind."""
    path = resolve_page_path(corpus, relpath)
    identifier(relpath, extra_secrets)
    identifier(corpus.id, extra_secrets)
    fm = sanitize(frontmatter, extra_secrets)
    fm["confirmed"] = False
    fm["schema_version"] = 1

    # Scrub body
    scrubbed_body, count = scrub_text(body, extra_secrets=extra_secrets)

    # Permalinks and metadata
    stem = relpath[:-3] if relpath.endswith(".md") else relpath
    fm["id"] = f"{corpus.id}/{stem}"
    fm["corpus"] = corpus.id
    fm["checksum"] = hashlib.sha256(scrubbed_body.encode("utf-8")).hexdigest()
    fm["redactions"] = count
    now = _now_iso()
    if "created_at" not in fm or not fm["created_at"]:
        fm["created_at"] = now
    fm["updated_at"] = now

    rendered = _dump_page(fm, scrubbed_body)

    atomic_write(path, rendered)

    return Page(relpath=relpath, frontmatter=fm, body=scrubbed_body)


def propose_rule(
    corpus: Corpus,
    *,
    slug: str,
    title: str,
    body: str,
    project: str | None,
    project_id: str | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> Page:
    """Propose a new rule.

    Forces kind: rule, source: human, confirmed: false.
    Refuses if body contains denylisted prompt injection instructions.
    """
    validate_segment(slug)
    relpath = f"rules/{slug}.md"
    if contains_instruction_injection(title) or contains_instruction_injection(body):
        raise RejectedWrite("instruction_in_rule")

    fm = {
        "kind": "rule",
        "source": "human",
        "status": "active",
        "title": title,
        "confirmed_by": "",
        "project": project or "",
        "project_id": project_id or "",
    }
    with locked(corpus.root):
        return _write_page(corpus, relpath, fm, body, extra_secrets)


def confirm_rule(corpus: Corpus, relpath: str, *, confirmed_by: str) -> Page:
    """Confirm a human rule.

    Accepts only rules/{slug}.md where kind == "rule" and source == "human".
    Does not change kind.
    """
    with locked(corpus.root):
        return _confirm(corpus, relpath, confirmed_by)


def _confirm(corpus: Corpus, relpath: str, confirmed_by: str) -> Page:
    parts = relpath.split("/")
    if len(parts) != 2 or parts[0] != "rules" or not parts[1].endswith(".md"):
        raise RejectedWrite("bad_kind")

    page = read_page(corpus, relpath)
    fm = dict(page.frontmatter)

    if fm.get("kind") != "rule" or fm.get("source") != "human":
        raise RejectedWrite("bad_kind")

    if contains_instruction_injection(page.body):
        raise RejectedWrite("instruction_in_rule")

    fm["confirmed"] = True
    fm["confirmed_by"] = confirmed_by
    fm["updated_at"] = _now_iso()

    path = resolve_page_path(corpus, relpath)
    fm = sanitize(fm, ())
    atomic_write(path, _dump_page(fm, page.body))
    return Page(relpath=relpath, frontmatter=fm, body=page.body)
