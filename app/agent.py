"""Agent orchestration: retrieval → tool-calling loop → guardrails → JSON."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from openai import OpenAI
from pydantic import ValidationError

from app import rag, tools
from app.guardrails import apply_guardrails
from app.prompts import SYSTEM_PROMPT, render_retrieval_block
from app.schemas import TriageResponse

log = logging.getLogger(__name__)

MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
MAX_TOOL_ITERATIONS = 4

PO_ID_RE = re.compile(r"\bPO-\d{4,6}\b", re.IGNORECASE)


def _extract_po_id(query: str, hint: str | None) -> str | None:
    if hint:
        return hint.strip().upper()
    m = PO_ID_RE.search(query)
    return m.group(0).upper() if m else None


def _strip_json_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _parse_json_response(content: str, po_id: str) -> TriageResponse:
    raw = _strip_json_fences(content)
    data = json.loads(raw)
    if not data.get("po_id"):
        data["po_id"] = po_id
    return TriageResponse.model_validate(data)


def run(query: str, po_id_hint: str | None = None, *, client: OpenAI | None = None) -> TriageResponse:
    """Triage a single planner query end-to-end."""
    client = client or OpenAI()

    po_id = _extract_po_id(query, po_id_hint) or "UNKNOWN"

    # Pre-fetch PO data for guardrail use only. We do NOT inject it into the
    # prompt — the agent is still expected to call get_po itself per the brief.
    po_data: dict | None = tools.get_po(po_id) if po_id != "UNKNOWN" else None

    # Retrieval — query + PO id boost the match against PO-related policy chunks.
    retrieval_query = f"{query} PO {po_id}".strip()
    retrieved = rag.retrieve(retrieval_query, k=6, openai_client=client)
    low_conf = rag.is_low_confidence(retrieved)
    retrieval_block = render_retrieval_block(
        rag.format_retrieval_block(retrieved), low_confidence=low_conf
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": retrieval_block},
        {"role": "user", "content": query},
    ]

    for iteration in range(MAX_TOOL_ITERATIONS):
        completion = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=tools.OPENAI_TOOL_SCHEMAS,
            tool_choice="auto",
            temperature=0.1,
        )
        msg = completion.choices[0].message

        if msg.tool_calls:
            # The SDK returns a typed message; append it as-is so tool_call ids match.
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                name = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                try:
                    result = tools.dispatch(name, args)
                except Exception as e:  # surface tool errors back to the model
                    result = {"error": str(e)}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, default=str),
                    }
                )
            continue

        content = msg.content or ""
        try:
            parsed = _parse_json_response(content, po_id)
        except (json.JSONDecodeError, ValidationError) as e:
            log.warning("First-pass JSON parse failed (%s); requesting retry.", e)
            messages.append({"role": "assistant", "content": content})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Your previous message did not match the required JSON schema. "
                        "Reply with ONLY the JSON object — no prose, no code fences."
                    ),
                }
            )
            retry = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                temperature=0.0,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_response(retry.choices[0].message.content or "", po_id)

        return apply_guardrails(parsed, retrieved, low_confidence_retrieval=low_conf, po_data=po_data)

    # Tool-loop budget exhausted — force a final JSON answer.
    messages.append(
        {
            "role": "user",
            "content": (
                "Stop calling tools. Reply with ONLY the final JSON object now."
            ),
        }
    )
    final = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=0.0,
        response_format={"type": "json_object"},
    )
    parsed = _parse_json_response(final.choices[0].message.content or "", po_id)
    return apply_guardrails(parsed, retrieved, low_confidence_retrieval=low_conf, po_data=po_data)
