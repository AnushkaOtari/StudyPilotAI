from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

Styles = Field(min_length=1, max_length=4)


class PreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    styles: List[str] = Styles


class PreferenceCreate(BaseModel):
    """Set a preference by topic name (the topic is registered if it is new)."""
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1, max_length=120)
    styles: List[str] = Styles


class SuggestionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accept", "keep_current"]
    # Optional: accept only some of the suggested styles.
    styles: Optional[List[str]] = Field(default=None, min_length=1, max_length=4)


class _InChat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat_id: str = Field(min_length=1, max_length=128)
    document: Optional[str] = Field(default=None, max_length=255)
    question: Optional[str] = Field(default=None, max_length=1000)


class PreviewRequest(_InChat):
    pass


class ExplainRequest(_InChat):
    topic_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    topic: Optional[str] = Field(default=None, min_length=1, max_length=120)
    # Explicit styles for this one explanation (override the saved preference).
    styles: Optional[List[str]] = Field(default=None, min_length=1, max_length=4)

    @model_validator(mode="after")
    def _one_topic(self):
        if (self.topic_id is None) == (self.topic is None):
            raise ValueError("Give exactly one of topic_id or topic.")
        return self


class UnderstandingCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: Literal["understood", "partial", "not_understood"]


# ------------------------------------------------------------------ responses

class StyleInfo(BaseModel):
    id: str
    label: str
    group: Optional[str] = None


class StylesResponse(BaseModel):
    styles: List[StyleInfo]
    max_per_topic: int
    note: str


class PreferenceInfo(BaseModel):
    topic_id: str
    topic: Optional[str] = None
    styles: List[str]
    style_labels: List[str]
    source: str
    suggestion_id: Optional[str] = None
    note: str


class PreferenceList(BaseModel):
    preferences: List[PreferenceInfo]


class SuggestionList(BaseModel):
    suggestions: List[Dict[str, Any]]
    created: int


class DecisionResponse(BaseModel):
    suggestion: Dict[str, Any]
    duplicate: bool
    preference: Optional[PreferenceInfo] = None


class ExplanationResponse(BaseModel):
    explanation_id: str
    preview: bool
    topic_id: str
    topic: str
    question: str
    answer: str
    grounded: bool
    sources: List[str]
    citations: List[Any]
    styles: Dict[str, Any]
    suggestion: Optional[Dict[str, Any]] = None
    learning_context: Dict[str, Any]
    understanding_check: Dict[str, Any]


class CheckResponse(BaseModel):
    explanation_id: str
    outcome: str
    recorded: bool
    counts_toward_mastery: bool
    note: str


class EvaluationResponse(BaseModel):
    evaluation: Dict[str, Any]


class EffectivenessResponse(BaseModel):
    topic_id: Optional[str] = None
    effectiveness: Dict[str, Any]
    evaluations: List[Dict[str, Any]]
