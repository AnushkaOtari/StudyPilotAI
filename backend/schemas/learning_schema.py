from typing import List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

# Limits are enforced by FastAPI (HTTP 422).
Text = Field(min_length=1, max_length=2000)


class _InChat(BaseModel):
    chat_id: str = Field(min_length=1, max_length=128)
    # The PDF the activity was about. Leave it out for "All Documents".
    document: Optional[str] = Field(default=None, max_length=255)


# ---------------------------------------------------------------------- quiz

class QuizAnswer(BaseModel):
    """What the student chose. Nothing else is accepted: an answer key
    (correct_answer), a verdict (is_correct) or a copy of the question is
    rejected with HTTP 422, because only the server's own copy is trusted."""

    model_config = ConfigDict(extra="forbid")

    # From the quiz returned by /quiz/generate.
    question_id: str = Field(min_length=1, max_length=64)
    # None / empty = the student left it unanswered.
    selected_answer: Optional[Union[bool, str]] = None


class QuizSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chat_id: str = Field(min_length=1, max_length=128)
    # From /quiz/generate. The quiz must belong to the logged-in user and chat.
    quiz_id: str = Field(min_length=1, max_length=64)
    # Chosen by the client for each attempt (including "retry incorrect").
    attempt_id: str = Field(min_length=1, max_length=64)
    # Optional. The quiz already knows its document; if sent, it must match.
    document: Optional[str] = Field(default=None, max_length=255)
    answers: List[QuizAnswer] = Field(min_length=1, max_length=100)


# ---------------------------------------------------------------- flashcards

class FlashcardReview(BaseModel):
    question: str = Text
    recall: Literal["remembered", "partial", "forgot"]
    card_id: Optional[str] = Field(default=None, max_length=64)
    topic: Optional[str] = Field(default=None, max_length=300)


class FlashcardReviewSubmission(_InChat):
    session_id: str = Field(min_length=1, max_length=64)
    reviews: List[FlashcardReview] = Field(min_length=1, max_length=100)


# ---------------------------------------------------------------------- chat

class UnderstandingCheck(_InChat):
    check_id: str = Field(min_length=1, max_length=64)
    result: Literal["understood", "partial", "not_understood"]
    topic: Optional[str] = Field(default=None, max_length=300)
    question: Optional[str] = Field(default=None, max_length=2000)


class DifficultySignal(_InChat):
    signal_id: str = Field(min_length=1, max_length=64)
    signal: Literal["simplify_request"]
    topic: Optional[str] = Field(default=None, max_length=300)


# ------------------------------------------------------------------ response

class EvidenceItemResult(BaseModel):
    item_key: str
    outcome: str
    # Mastery score for this item; null when it is not mastery evidence.
    score: Optional[float] = None
    # False when this exact item was already recorded (nothing new was stored).
    recorded: bool


class EvidenceResponse(BaseModel):
    session_id: str
    recorded: int
    duplicates: int
    results: List[EvidenceItemResult]


class QuizItemResult(EvidenceItemResult):
    """The verified result of one answer. Revealing the answer here is safe:
    the student has already submitted theirs."""

    question_id: str
    selected_answer: Optional[Union[bool, str]] = None
    correct_answer: Union[bool, str]
    explanation: Optional[str] = None
    source_chunk: Optional[str] = None


class QuizSubmissionResponse(BaseModel):
    quiz_id: str
    session_id: str
    recorded: int
    duplicates: int
    results: List[QuizItemResult]
