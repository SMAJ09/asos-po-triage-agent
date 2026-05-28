"""One-shot script to (re)build the Chroma index from the corpus."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from app.rag import build_index  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the merch SOP RAG index.")
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Recompute embeddings even if index.json already exists.",
    )
    args = parser.parse_args()

    load_dotenv()
    n = build_index(rebuild=args.rebuild)
    print(f"Indexed {n} chunks into the in-memory store (persisted to index.json).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
