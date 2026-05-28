"""Guardrails applied around the agent loop.

All three options in the brief are implemented, plus one extra hard rule:
1. PII scrub on outbound payload (emails + names from the escalation matrix).
2. Low-retrieval-confidence flag (downgrades confidence, annotates rationale).
3. Contradiction detection on the retrieved chunks (forces escalate) — *value-aware*:
   only fires when the PO's actual variance falls inside the conflict band.
4. Hard value-band escalation: any PO with value > £250k must escalate.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from app.rag import Retrieved
from app.schemas import TriageResponse

log = logging.getLogger(__name__)

CORPUS_DIR = Path(__file__).resolve().parent.parent / "corpus"
ESCALATION_FILE = CORPUS_DIR / "merch_escalation_matrix.md"

EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")

# Markdown table-cell name pattern, e.g. "Priya Shah <priya.shah@asos.example>"
_NAME_RE = re.compile(r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\s*<[^>]+@")

# Above this PO value the variance/severity logic is overridden — escalate.
HARD_ESCALATE_VALUE_GBP = 250_000


def _load_name_blocklist() -> list[str]:
    """Pull confidential names out of the escalation matrix at startup."""
    if not ESCALATION_FILE.exists():
        return []
    text = ESCALATION_FILE.read_text(encoding="utf-8")
    names = {m.group(1).strip() for m in _NAME_RE.finditer(text)}
    return sorted(names)


NAME_BLOCKLIST: list[str] = _load_name_blocklist()


def scrub_pii(text: str) -> tuple[str, bool]:
    """Strip emails and matrix names. Returns (clean_text, was_scrubbed)."""
    if not text:
        return text, False
    original = text
    text = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    for name in NAME_BLOCKLIST:
        text = re.sub(rf"\b{re.escape(name)}\b", "[REDACTED_NAME]", text)
    return text, text != original


def _variance_pct(po: dict[str, Any] | None) -> float | None:
    if not po:
        return None
    ordered = po.get("ordered_qty") or 0
    confirmed = po.get("confirmed_qty")
    if not ordered or confirmed is None:
        return None
    return abs(confirmed - ordered) / ordered * 100.0


def _has_threshold_contradiction(
    items: Iterable[Retrieved], variance_pct: Optional[float]
) -> tuple[bool, list[str]]:
    """Value-aware contradiction check.

    Fires when two sections of the same source quote *different* percentage
    thresholds AND the PO's actual variance falls inside the bracket those
    thresholds form. Both conditions matter — different percentages alone
    aren't enough (the rules can agree on the verdict at a given variance).
    """
    by_source: dict[str, list[tuple[Retrieved, list[float]]]] = {}
    for r in items:
        pcts = [float(m) for m in PCT_RE.findall(r.chunk.text)]
        if not pcts:
            continue
        by_source.setdefault(r.chunk.source, []).append((r, pcts))

    for source, entries in by_source.items():
        section_ids = {r.chunk.section_id for r, _ in entries}
        if len(section_ids) < 2:
            continue
        all_pcts = sorted({p for _, pcts in entries for p in pcts})
        if len(all_pcts) < 2 or all_pcts[0] == all_pcts[-1]:
            continue
        lo, hi = all_pcts[0], all_pcts[-1]
        # If we know the PO's variance, only fire when it lands in the gap.
        if variance_pct is not None and not (lo < variance_pct <= hi):
            continue
        return True, sorted(f"{source} {sid}" for sid in section_ids)
    return False, []


def apply_guardrails(
    response: TriageResponse,
    retrieved: list[Retrieved],
    *,
    low_confidence_retrieval: bool,
    po_data: dict[str, Any] | None = None,
) -> TriageResponse:
    """Run all output-side guardrails. Returns a new TriageResponse."""

    rationale, scrubbed_r = scrub_pii(response.rationale)
    role = response.escalation_target_role
    role_scrubbed = False
    if role:
        role_clean, role_scrubbed = scrub_pii(role)
        if "[REDACTED" in (role_clean or ""):
            role_clean = None
        role = role_clean

    if scrubbed_r or role_scrubbed:
        log.warning("PII scrub modified the agent response for PO %s", response.po_id)

    citations = list(response.citations)
    confidence = response.confidence
    action = response.recommended_action

    # Hard rule: value > £250k always escalates.
    po_value = (po_data or {}).get("value_gbp")
    if po_value and po_value > HARD_ESCALATE_VALUE_GBP and action != "escalate":
        rationale += (
            f" | Guardrail: PO value £{po_value:,.0f} exceeds the "
            f"£{HARD_ESCALATE_VALUE_GBP:,} hard escalation band — forcing escalate."
        )
        action = "escalate"
        if not role:
            role = "Buying Director"
        cit = "variance_detection_sop.md §3"
        if cit not in citations:
            citations.append(cit)

    # Value-aware contradiction check.
    var_pct = _variance_pct(po_data)
    contradiction, conflicting = _has_threshold_contradiction(retrieved, var_pct)
    if contradiction:
        if action != "escalate":
            band = (
                f" (variance {var_pct:.1f}% falls in the conflict band)"
                if var_pct is not None
                else ""
            )
            rationale += (
                " | Guardrail: SOPs surface conflicting thresholds across "
                f"{', '.join(conflicting)}{band}; escalating per policy on contradictions."
            )
            action = "escalate"
        for c in conflicting:
            if c not in citations:
                citations.append(c)
        if not role:
            role = "Senior Merch Planner"

    if low_confidence_retrieval:
        if confidence != "low":
            rationale += (
                " | Guardrail: retrieval similarity below threshold — "
                "downgrading confidence and flagging weak grounding."
            )
        confidence = "low"

    return TriageResponse(
        po_id=response.po_id,
        recommended_action=action,
        rationale=rationale.strip(),
        citations=citations,
        confidence=confidence,
        escalation_target_role=role,
    )
