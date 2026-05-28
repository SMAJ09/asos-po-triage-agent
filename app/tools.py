"""Tool functions exposed to the LLM via function calling.

The agent decides when to invoke these — we do not pre-fetch.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@lru_cache(maxsize=1)
def _load_pos() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "purchase_orders.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_forecasts() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "forecasts.json").read_text(encoding="utf-8"))


def get_po(po_id: str) -> dict[str, Any] | None:
    """Look up a Purchase Order by id. Returns None if not found."""
    po_id_norm = (po_id or "").strip().upper()
    for po in _load_pos():
        if po["po_id"].upper() == po_id_norm:
            return po
    return None


def get_forecast(sku: str) -> dict[str, Any] | None:
    """Look up forecast vs actual for a SKU. Returns None if not found."""
    sku_norm = (sku or "").strip().upper()
    for f in _load_forecasts():
        if f["sku"].upper() == sku_norm:
            return f
    return None


OPENAI_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_po",
            "description": (
                "Look up live data for a Purchase Order by its id (e.g., 'PO-10342'). "
                "Call this whenever the planner references a specific PO. "
                "Returns supplier, channel, category, sku, ordered_qty, confirmed_qty, "
                "eta, original_eta, value_gbp, status, parent_po_id — or null if unknown."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "po_id": {
                        "type": "string",
                        "description": "Purchase Order id, e.g., 'PO-10342'.",
                    }
                },
                "required": ["po_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_forecast",
            "description": (
                "Look up forecast vs actual quantities for a SKU. "
                "Useful when assessing whether a variance is structural (forecast was wrong) "
                "or supplier-driven. Returns forecast_qty, actual_qty, period — or null."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {
                        "type": "string",
                        "description": "Stock Keeping Unit code, e.g., 'AP-TSHIRT-001'.",
                    }
                },
                "required": ["sku"],
            },
        },
    },
]


def dispatch(name: str, arguments: dict[str, Any]) -> Any:
    """Route a tool call to the matching Python function."""
    if name == "get_po":
        return get_po(arguments.get("po_id", ""))
    if name == "get_forecast":
        return get_forecast(arguments.get("sku", ""))
    raise ValueError(f"Unknown tool: {name}")
