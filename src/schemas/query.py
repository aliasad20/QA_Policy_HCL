from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)


class CompareRequest(BaseModel):
    """Compare two indexed documents (optionally on one topic) or two pasted excerpts."""

    doc_a: str | None = Field(None, description="doc_id of the first document")
    doc_b: str | None = Field(None, description="doc_id of the second document")
    topic: str | None = Field(None, max_length=300, description="Optional topic to focus the comparison")
    text_a: str | None = Field(None, max_length=6000, description="Pasted excerpt A (instead of doc_a)")
    text_b: str | None = Field(None, max_length=6000, description="Pasted excerpt B (instead of doc_b)")

    @model_validator(mode="after")
    def _one_mode(self):
        docs = bool(self.doc_a and self.doc_b)
        texts = bool(self.text_a and self.text_b)
        if docs == texts:
            raise ValueError("Provide either doc_a and doc_b, or text_a and text_b")
        return self
