from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Rating = Literal["correct", "incorrect_answer", "incorrect_citation", "unsupported", "should_have_abstained", "other"]


class FeedbackRequest(BaseModel):
    request_id: str
    rating: Rating
    comment: str = Field("", max_length=2000)
    corrected_answer: str = Field("", max_length=4000)


class FeedbackOut(BaseModel):
    feedback_id: int
    request_id: str
    reviewer_id: str
    reviewer_role: str
    rating: str
    comment: str
    corrected_answer: str
    created_at: str
