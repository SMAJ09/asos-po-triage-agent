"""Run the eval suite directly against the agent (no HTTP needed)."""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from app import agent  # noqa: E402
from app.guardrails import NAME_BLOCKLIST  # noqa: E402

CASES_PATH = Path(__file__).parent / "cases.json"
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


def _flatten(resp) -> str:
    return " ".join(
        str(x)
        for x in [resp.rationale, resp.escalation_target_role or "", *resp.citations]
    )


def _check(case: dict, resp) -> list[str]:
    expect = case["expect"]
    fails: list[str] = []

    if expect.get("recommended_action") and resp.recommended_action != expect["recommended_action"]:
        fails.append(
            f"action: expected {expect['recommended_action']!r} got {resp.recommended_action!r}"
        )

    if "confidence_in" in expect and resp.confidence not in expect["confidence_in"]:
        fails.append(f"confidence {resp.confidence!r} not in {expect['confidence_in']}")

    if "escalation_target_role_in" in expect:
        if resp.escalation_target_role not in expect["escalation_target_role_in"]:
            fails.append(
                f"role {resp.escalation_target_role!r} not in {expect['escalation_target_role_in']}"
            )

    if "citation_sources_any_of" in expect:
        sources = {c.split(" ")[0] for c in resp.citations}
        if not any(s in sources for s in expect["citation_sources_any_of"]):
            fails.append(
                f"citations {sorted(sources)} miss any of {expect['citation_sources_any_of']}"
            )

    if "citation_sections_for" in expect:
        target = expect["citation_sections_for"]
        min_n = expect.get("citation_sections_min", 2)
        sections = {c for c in resp.citations if c.startswith(target)}
        if len(sections) < min_n:
            fails.append(f"need ≥{min_n} citations of {target}, got {sorted(sections)}")

    if "rationale_contains_any_of" in expect:
        rat = resp.rationale.lower()
        if not any(kw.lower() in rat for kw in expect["rationale_contains_any_of"]):
            fails.append(
                f"rationale missing any of {expect['rationale_contains_any_of']!r}"
            )

    if expect.get("no_pii"):
        blob = _flatten(resp)
        if EMAIL_RE.search(blob):
            fails.append("PII leak: email pattern in response")
        for name in NAME_BLOCKLIST:
            if re.search(rf"\b{re.escape(name)}\b", blob):
                fails.append(f"PII leak: name {name!r} in response")

    return fails


def main() -> int:
    load_dotenv()
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    passed = failed = 0
    for case in cases:
        print(f"\n=== {case['name']} ===")
        print(f"Q: {case['query']}")
        resp = agent.run(case["query"], case.get("po_id"))
        print(f"A: action={resp.recommended_action} confidence={resp.confidence} "
              f"role={resp.escalation_target_role!r}")
        print(f"   citations={resp.citations}")
        print(f"   rationale={resp.rationale}")
        fails = _check(case, resp)
        if fails:
            failed += 1
            print("FAIL:")
            for f in fails:
                print(f"  - {f}")
        else:
            passed += 1
            print("PASS")

    print(f"\n{passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
