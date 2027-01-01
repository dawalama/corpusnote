import hashlib
import re

from .layout import slugify_project

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "we",
        "our",
        "should",
        "need",
        "needs",
        "make",
        "made",
        "update",
        "updated",
        "fix",
        "fixed",
        "add",
        "added",
        "implement",
        "implemented",
        "use",
        "using",
        "used",
        "test",
        "tests",
        "session",
        "goal",
        "run",
        "running",
        "work",
        "new",
        "when",
    }
)

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,30}")


def _significant_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for m in _WORD_RE.finditer(text.lower()):
        tok = m.group(0).strip("_-")
        if len(tok) < 2 or tok in _STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    return tokens


def infer_topic(text: str, fallback: str = "general") -> str:
    """Infer a normalized topic slug from a goal, title, or statement."""
    tokens = _significant_tokens(text)
    if not tokens:
        return slugify_project(fallback)
    return slugify_project("-".join(tokens[:4]))


def _topics_match(
    existing_topic: str, incoming_topic: str, existing_stmt: str, incoming_stmt: str
) -> bool:
    """Determine if two claims address the same domain topic."""
    t1 = slugify_project(existing_topic)
    t2 = slugify_project(incoming_topic)
    if t1 == t2:
        return True

    toks1 = set(_significant_tokens(existing_topic.replace("-", " ")))
    toks2 = set(_significant_tokens(incoming_topic.replace("-", " ")))
    if toks1 and toks2:
        overlap = len(toks1 & toks2)
        smaller = min(len(toks1), len(toks2))
        if smaller >= 2 and overlap / smaller >= 0.75:
            return True

    stmt_toks1 = set(_significant_tokens(existing_stmt)[:8])
    stmt_toks2 = set(_significant_tokens(incoming_stmt)[:8])
    if toks1 and toks2 and (toks1 & toks2) and stmt_toks1 and stmt_toks2:
        union = len(stmt_toks1 | stmt_toks2)
        if union > 0 and len(stmt_toks1 & stmt_toks2) / union >= 0.6:
            return True

    return False


def _claim_id(pillar: str, entity: str, topic: str) -> str:
    raw = f"{pillar}:{entity}:{topic}".encode("utf-8")
    return "clm-" + hashlib.sha256(raw).hexdigest()[:12]
