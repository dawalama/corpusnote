"""Visibility and persistence rules shared across workflows."""

from .errors import RejectedWrite
from .models import Page
from .scrub import scrub_text


def state_path(rel: str) -> bool:
    return rel.startswith("state/") or (
        rel.startswith("projects/")
        and rel.count("/") == 2
        and rel.endswith("/state.md")
    )


def visible(fm: dict) -> bool:
    return (
        fm.get("private", False) is False
        and fm.get("rejected", False) is False
        and fm.get("status") not in ("superseded", "draft", "private", "rejected")
    )


def reference(page: Page) -> bool:
    rel = page.relpath
    return (
        visible(page.frontmatter)
        and not state_path(rel)
        and not rel.startswith(("rules/", "handoffs/", "inbox/"))
        and page.frontmatter.get("kind") not in ("rule", "state", "handoff")
    )


def identifier(value: str, secrets: tuple[str, ...]) -> str:
    if scrub_text(value, secrets)[1]:
        raise RejectedWrite("sensitive_id")
    return value


def sanitize(value, secrets: tuple[str, ...]):
    if isinstance(value, str):
        return scrub_text(value, secrets)[0]
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise RejectedWrite("bad_metadata")
        sensitive = {
            "password",
            "api_key",
            "apikey",
            "token",
            "secret",
            "client_secret",
            "access_token",
        }
        return {
            identifier(k, secrets): (
                "[REDACTED]"
                if k.lower().replace("-", "_") in sensitive
                else sanitize(v, secrets)
            )
            for k, v in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [sanitize(v, secrets) for v in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    raise RejectedWrite("bad_metadata")
