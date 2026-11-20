from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

QuestionType = Literal["text", "textarea", "select", "yes_no", "date", "url"]


class CatalogQuestion(BaseModel):
    key: str
    question: str
    help_text: str | None = None
    type: QuestionType
    options: list[str] = Field(default_factory=list)
    sensitivity: Literal["standard", "sensitive", "protected"]
    group: str


class AnswerOut(BaseModel):
    question_key: str
    question: str
    type: QuestionType
    options: list[str]
    help_text: str | None
    group: str
    sensitivity: str
    is_custom: bool
    answer: str | None
    answer_state: Literal["unanswered", "answered", "prefer_not_to_answer"]
    # A saved answer exists but can't be decrypted with the configured keys.
    unreadable: bool = False
    share_policy: str | None
    updated_at: datetime | None


class AnswerIn(BaseModel):
    question_key: str = Field(min_length=1, max_length=100)
    # Required for custom questions only.
    question: str | None = Field(default=None, max_length=500)
    answer: str | None = Field(default=None, max_length=5000)
    prefer_not_to_answer: bool = False
    share_policy: Literal["ask_each_time", "always", "never"] | None = None


class AnswersBulkIn(BaseModel):
    answers: list[AnswerIn] = Field(max_length=100)
