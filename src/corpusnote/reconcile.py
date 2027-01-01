"""Deterministic claim reconciliation, independent of storage and clocks."""

from dataclasses import replace

from .models import CompiledClaim
from .topics import _topics_match


def reconcile(
    existing: list[CompiledClaim], incoming: CompiledClaim
) -> tuple[list[CompiledClaim], CompiledClaim, str, list[str]]:
    kept = []
    previous = None
    graduated = []
    other_view = False
    for claim in existing:
        if not _topics_match(
            claim.topic, incoming.topic, claim.statement, incoming.statement
        ):
            kept.append(claim)
            continue
        view = claim.pillar in ("operator_view", "stakeholder_view")
        if incoming.pillar in ("pattern", "fact") and (
            claim.pillar == "agent_hypothesis"
            or (claim.pillar == "operator_view" and claim.stance == "intention")
        ):
            graduated.append(claim)
        elif (
            previous is None
            and claim.pillar == incoming.pillar
            and (not view or claim.entity.casefold() == incoming.entity.casefold())
        ):
            previous = claim
        else:
            other_view |= view and incoming.pillar in (
                "operator_view",
                "stakeholder_view",
            )
            kept.append(claim)

    action = "coexisting" if other_view else "added"
    refs = []
    updated = incoming
    if previous:
        refs.extend(previous.provenance)
        same = (
            previous.statement.casefold() == incoming.statement.casefold()
            and previous.stance == incoming.stance
        )
        action = "reinforced" if same else "superseded"
        old_text = previous.statement[:180]
        if previous.pillar in ("operator_view", "stakeholder_view"):
            old_text = f"[{previous.stance}] {old_text}"
        updated = replace(
            incoming,
            id=previous.id,
            previous=previous.previous if same else old_text,
            evidence_count=previous.evidence_count + 1 if same else 1,
        )
    elif graduated:
        action = "graduated"
        first = graduated[0]
        label = {
            "dead_end": "Cleared dead-end",
            "candidate_pattern": "Graduated candidate pattern",
            "intention": "Fulfilled intention",
        }.get(first.stance, "Confirmed hypothesis")
        updated = replace(
            incoming, previous=f"{label} ({first.entity}): {first.statement[:160]}"
        )
    for claim in graduated:
        refs.extend(claim.provenance)
    updated = replace(
        updated, provenance=list(dict.fromkeys(refs + incoming.provenance))
    )
    return kept + [updated], updated, action, [c.id for c in graduated]
