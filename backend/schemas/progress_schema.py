from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from schemas.mastery_schema import Scope

# Nested analytics blocks are plain dicts built by learning/progress_service.py;
# the top-level shape of every response is fixed here.


class OverallProgress(BaseModel):
    status: str                                  # ok | partial | insufficient_data
    mastery: Optional[float] = None              # only when status == ok
    level: Optional[str] = None
    assessed_topics_average: Optional[float] = None
    topics: int
    topics_with_mastery: int
    coverage: float
    by_level: Dict[str, int]
    by_confidence: Dict[str, int]
    reason: Optional[str] = None


class DashboardResponse(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    generated_at: str
    overall: OverallProgress
    change_over_period: Dict[str, Any]
    recent_performance: Dict[str, Any]
    long_term: Dict[str, Any]
    topics: List[Dict[str, Any]]
    attention: List[Dict[str, Any]]
    improved: List[Dict[str, Any]]
    activity: Dict[str, Any]
    recommendations: List[Dict[str, Any]]
    adaptation: Dict[str, Any]
    requirements: dict


class TopicListProgress(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    topics: List[Dict[str, Any]]
    summary: Dict[str, Any]
    scored_evidence_without_topic: int


class TopicDetailProgress(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    topic: Dict[str, Any]
    history: List[Dict[str, Any]]
    granularity: str
    changes: Dict[str, Any]
    by_document: Optional[List[Dict[str, Any]]] = None
    adaptation: Dict[str, Any]


class HistoryResponse(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    granularity: str
    topic_id: Optional[str] = None
    topic: Optional[str] = None
    points: List[Dict[str, Any]]
    note: str


class DocumentsProgress(BaseModel):
    period: Dict[str, Any]
    documents: List[Dict[str, Any]]


class TopicListOnly(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    topics: List[Dict[str, Any]]


class ActivityResponse(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    activity: Dict[str, Any]


class ChangesResponse(BaseModel):
    scope: Scope
    period: Dict[str, Any]
    changes: Dict[str, Any]


class RecommendationsResponse(BaseModel):
    scope: Scope
    generated_at: str
    recommendations: List[Dict[str, Any]]
    summary: Dict[str, int]
    note: str
