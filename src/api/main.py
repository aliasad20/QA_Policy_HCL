"""FastAPI application.

Run:  uvicorn src.api.main:app --reload --port 8000
Docs: http://localhost:8000/docs   (send the header  X-API-Key: <key>)
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from src.api.routes import AssistantDep, UserDep, ask, audit, compare, documents, feedback
from src.core.access_control import allowed_visibilities, can_review, can_upload
from src.core.auth import User
from src.ingestion.indexer import EmbedderMismatch
from src.pipeline.graph import PolicyAssistant
from src.schemas.response import DISCLAIMER

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(
    title="Policy Document Q&A and Compliance Evidence Assistant",
    version="1.0.0",
    description="Document-grounded policy answers with citations, version awareness, clause comparison, "
                "abstention, document-level access control and an audit trail. " + DISCLAIMER,
)
for module in (ask, compare, documents, feedback, audit):
    app.include_router(module.router)


@app.exception_handler(EmbedderMismatch)
def embedder_mismatch_handler(request: Request, exc: EmbedderMismatch) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.get("/health", tags=["system"])
def health(assistant: PolicyAssistant = AssistantDep) -> dict:
    counts = assistant.registry.counts()
    return {"status": "ok", **counts, "embedder": assistant.embedder.name, "composer": assistant.composer_name,
            "index_version": assistant.registry.index_version}


@app.get("/me", tags=["system"])
def me(user: User = UserDep) -> dict:
    return {"user_id": user.user_id, "role": user.role, "visibilities": sorted(allowed_visibilities(user.role)),
            "can_upload": can_upload(user.role), "can_review": can_review(user.role)}
