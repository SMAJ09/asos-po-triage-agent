"""FastAPI entrypoint — one /triage endpoint, one /health endpoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI

from app import agent, rag
from app.schemas import TriageRequest, TriageResponse

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("triage")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        n = rag.build_index()
        log.info("Chroma index ready with %d chunks.", n)
    except Exception as e:
        log.warning("Skipping index build at startup: %s", e)
    yield


app = FastAPI(title="PO Exception Triage Agent", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/triage", response_model=TriageResponse)
def triage(req: TriageRequest) -> TriageResponse:
    log.info("Triage query: %r po_id_hint=%s", req.query, req.po_id)
    return agent.run(req.query, req.po_id)
