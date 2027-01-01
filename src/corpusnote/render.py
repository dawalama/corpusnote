from typing import Iterable

from .models import CompiledClaim


def render_compiled_markdown(
    claims: Iterable[CompiledClaim], *, title: str = "Compiled State"
) -> str:
    """Render structured claims into a compact, human-readable Markdown view.

    Proven Patterns ("The Line Ahead") are rendered first, sorted by evidence_count
    descending so agents focus on canonical positive patterns rather than negative hazards.
    """
    claim_list = list(claims)
    if not claim_list:
        return f"# {title}\n\n_No compiled knowledge recorded yet._\n"

    patterns = sorted(
        [c for c in claim_list if c.pillar == "pattern"],
        key=lambda c: (-c.evidence_count, c.topic),
    )
    facts = [c for c in claim_list if c.pillar == "fact"]
    operator_views = [c for c in claim_list if c.pillar == "operator_view"]
    stakeholder_views = [c for c in claim_list if c.pillar == "stakeholder_view"]
    hypotheses = [c for c in claim_list if c.pillar == "agent_hypothesis"]

    lines: list[str] = [f"# {title}"]

    def _format_bullet(c: CompiledClaim, include_entity: bool = True) -> str:
        ev_suffix = f" · {c.evidence_count}x" if c.evidence_count > 1 else ""
        tag = (
            f"[{c.entity} | {c.stance}{ev_suffix}]"
            if include_entity
            else f"[{c.stance}{ev_suffix}]"
        )
        prov = f" (refs: {', '.join(c.provenance[:3])})" if c.provenance else ""
        line = f"- **{c.topic}** {tag}: {c.statement}{prov}"
        if c.previous:
            line += f"\n  - _Previously: {c.previous}_"
        return line

    if patterns:
        lines.append("\n### Proven Patterns (The Line Ahead)")
        for c in patterns:
            lines.append(_format_bullet(c, include_entity=False))

    if facts:
        lines.append("\n### Accepted Facts")
        for c in facts:
            lines.append(_format_bullet(c, include_entity=False))

    if operator_views:
        lines.append("\n### Operator View")
        for c in operator_views:
            lines.append(_format_bullet(c, include_entity=True))

    if stakeholder_views:
        lines.append("\n### Stakeholder Views")
        for c in stakeholder_views:
            lines.append(_format_bullet(c, include_entity=True))

    if hypotheses:
        lines.append("\n### Open Agent Hypotheses & Local Hazards")
        for c in hypotheses:
            lines.append(_format_bullet(c, include_entity=True))

    return "\n".join(lines) + "\n"
