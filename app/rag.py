"""RAG layer over the merch SOPs.

In-memory cosine retrieval — embeddings are computed once with OpenAI's
text-embedding-3-small, normalised, and persisted to a single JSON file
(`index.json`) so subsequent starts don't re-embed.

The corpus is ~30 chunks of policy text; a vector DB is overkill here.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
from openai import OpenAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = PROJECT_ROOT / "corpus"
INDEX_FILE = Path(os.getenv("INDEX_FILE", str(PROJECT_ROOT / "index.json")))
EMBED_MODEL = os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small")

# Above this cosine distance we treat retrieval as low-confidence.
# text-embedding-3-small on policy text tends to give top-1 distances ~0.4–0.6
# for relevant queries, so we set the threshold at the looser end of that range.
LOW_CONFIDENCE_DISTANCE = 0.75

SECTION_RE = re.compile(r"^##\s+§(\d+)\s+(.+)$", re.MULTILINE)


@dataclass
class Chunk:
    id: str
    text: str
    source: str
    section_id: str  # e.g., "§3"
    section_title: str


@dataclass
class Retrieved:
    chunk: Chunk
    distance: float

    @property
    def citation(self) -> str:
        return f"{self.chunk.source} {self.chunk.section_id}"


# Module-level cache: {"chunks": list[Chunk], "matrix": np.ndarray}
_INDEX: dict | None = None


def _chunk_markdown(path: Path) -> list[Chunk]:
    """Split a markdown file into one Chunk per `## §N Title` section."""
    text = path.read_text(encoding="utf-8")
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return [
            Chunk(
                id=f"{path.name}::full",
                text=text.strip(),
                source=path.name,
                section_id="§0",
                section_title=path.stem.replace("_", " ").title(),
            )
        ]

    chunks: list[Chunk] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        section_id = f"§{m.group(1)}"
        section_title = m.group(2).strip()
        chunks.append(
            Chunk(
                id=f"{path.name}::{section_id}",
                text=body,
                source=path.name,
                section_id=section_id,
                section_title=section_title,
            )
        )
    return chunks


def _collect_all_chunks() -> list[Chunk]:
    out: list[Chunk] = []
    for md in sorted(CORPUS_DIR.glob("*.md")):
        out.extend(_chunk_markdown(md))
    return out


def _embed(client: OpenAI, texts: Iterable[str]) -> list[list[float]]:
    resp = client.embeddings.create(model=EMBED_MODEL, input=list(texts))
    return [d.embedding for d in resp.data]


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


def build_index(openai_client: OpenAI | None = None, *, rebuild: bool = False) -> int:
    """Build (or load) the in-memory index. Returns chunk count."""
    global _INDEX

    if not rebuild and INDEX_FILE.exists():
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        chunks = [Chunk(**c) for c in data["chunks"]]
        matrix = np.array(data["embeddings"], dtype=np.float32)
        _INDEX = {"chunks": chunks, "matrix": matrix}
        return len(chunks)

    chunks = _collect_all_chunks()
    if not chunks:
        raise RuntimeError(f"No markdown found in {CORPUS_DIR}")

    client = openai_client or OpenAI()
    embeddings = _embed(client, [c.text for c in chunks])
    matrix = _normalise(np.array(embeddings, dtype=np.float32))

    _INDEX = {"chunks": chunks, "matrix": matrix}
    INDEX_FILE.write_text(
        json.dumps(
            {
                "model": EMBED_MODEL,
                "chunks": [asdict(c) for c in chunks],
                "embeddings": matrix.tolist(),
            }
        ),
        encoding="utf-8",
    )
    return len(chunks)


def retrieve(query: str, *, k: int = 6, openai_client: OpenAI | None = None) -> list[Retrieved]:
    """Embed `query` and return the top-k chunks by cosine distance."""
    global _INDEX
    if _INDEX is None:
        build_index(openai_client)

    client = openai_client or OpenAI()
    q = np.array(_embed(client, [query])[0], dtype=np.float32)
    q = q / max(float(np.linalg.norm(q)), 1e-12)

    sims = _INDEX["matrix"] @ q              # cosine similarity (both sides normalised)
    distances = 1.0 - sims                    # cosine distance in [0, 2]
    top_idx = np.argsort(distances)[:k]

    return [
        Retrieved(chunk=_INDEX["chunks"][int(i)], distance=float(distances[i]))
        for i in top_idx
    ]


def format_retrieval_block(items: list[Retrieved]) -> str:
    """Render retrieved chunks as a labelled block for injection into the prompt."""
    if not items:
        return "(no relevant policy excerpts found)"
    lines = []
    for r in items:
        lines.append(f"--- [{r.citation}] (distance={r.distance:.3f}) ---")
        lines.append(r.chunk.text)
        lines.append("")
    return "\n".join(lines).strip()


def is_low_confidence(items: list[Retrieved]) -> bool:
    """Heuristic: top-1 too far or fewer than 2 chunks under the threshold."""
    if not items:
        return True
    if items[0].distance > LOW_CONFIDENCE_DISTANCE:
        return True
    under = sum(1 for r in items if r.distance <= LOW_CONFIDENCE_DISTANCE)
    return under < 2
