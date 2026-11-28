from typing import Dict, List, Literal, Optional

from pydantic import BaseModel


class TopicVariant(BaseModel):
    name: str          # the topic exactly as the quiz/card/check wrote it
    evidence: int


class DimensionScore(BaseModel):
    score: Optional[float] = None      # 0-100; None = not enough evidence (never 0)
    available: bool
    reason: Optional[str] = None       # why it is unavailable


class TypeCounts(BaseModel):
    observations: int
    items: int


class EvidenceCounts(BaseModel):
    scored_observations: int
    distinct_items: int
    repeat_answers_not_counted: int
    study_occasions: int
    delayed_items: int
    skipped_ignored: int
    difficulty_signals_ignored: int
    immediate_checks_ignored: int = 0   # checks right after an adapted explanation: never mastery evidence
    by_type: Dict[str, TypeCounts]


class Confidence(BaseModel):
    level: Literal["none", "low", "medium", "high"]
    basis: str


class Dimensions(BaseModel):
    accuracy: DimensionScore
    consistency: DimensionScore
    retention: DimensionScore


class TopicMastery(BaseModel):
    topic: str                         # same as canonical_topic (kept for older clients)
    topic_id: Optional[str] = None     # stable identity; None only for a topic that has none stored yet
    canonical_topic: str
    topic_key: str                     # the normalized key the evidence was grouped by
    original_topic_labels: List[TopicVariant]   # every wording seen, with its evidence count
    variants: List[TopicVariant]       # same list (kept for older clients)
    status: Literal["ok", "insufficient_data"]
    mastery: Optional[float] = None    # 0-100, None when insufficient_data
    level: Optional[Literal["beginner", "developing", "proficient", "mastered"]] = None
    dimensions: Dimensions
    evidence: EvidenceCounts
    confidence: Confidence
    explanation: str
    reasons: List[str]
    calculation: dict


class Scope(BaseModel):
    type: Literal["overall", "chat", "document"]
    chat_id: Optional[str] = None
    document: Optional[str] = None


class Summary(BaseModel):
    topics: int
    with_mastery: int
    insufficient_data: int


class MasteryResponse(BaseModel):
    scope: Scope
    topics: List[TopicMastery]
    summary: Summary
    scored_evidence_without_topic: int
    requirements: dict


class DocumentMastery(BaseModel):
    chat_id: str
    document: Optional[str] = None     # None = quizzes over all documents of the chat
    mastery: TopicMastery


class TopicMasteryResponse(BaseModel):
    scope: Scope
    mastery: TopicMastery
    # Only for the overall scope: the same topic calculated separately per document.
    by_document: Optional[List[DocumentMastery]] = None
    requirements: dict
