"""Progress and learning analytics (read-only).

The user id always comes from the login token. A chat or PDF that is not the
user's is "not found" (same checks as the mastery endpoints), and topic ids are
looked up only among the user's own topics. Everything is calculated from
learning_evidence on request; nothing here writes except the idempotent
registration of topic identities that the mastery endpoints already do.

Scopes (same as /learning/mastery):
  no parameters        all of the user's existing chats and documents
  chat_id              one chat
  chat_id + document   one PDF
"""

import os
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import clock
from learning import mastery_config as mcfg
from learning import mastery_service as ms
from learning import progress_config as pcfg
from learning import progress_service as ps
from learning import recommendation_service
from learning import topic_service
from learning.models import AdaptationSuggestion, Topic, TopicAlias, TopicPreference
from routes.learning import BASE_UPLOAD_FOLDER, check_chat_context
from routes.mastery import _existing_chats, _rows_and_resolver, _scope
from schemas.progress_schema import (
    ActivityResponse,
    ChangesResponse,
    DashboardResponse,
    DocumentsProgress,
    HistoryResponse,
    RecommendationsResponse,
    TopicDetailProgress,
    TopicListOnly,
    TopicListProgress,
)

router = APIRouter(prefix="/learning", tags=["Progress and Analytics"])

PeriodParam = Literal["7d", "30d", "90d", "all"]
GranularityParam = Literal["auto", "day", "week", "month"]

HISTORY_NOTE = (
    "Each point is the mastery engine run on the evidence that existed at that moment "
    "(later evidence never changes an earlier point). A point with status "
    "insufficient_data has no mastery score: it is not zero."
)


# ----------------------------------------------------------------- helpers

def _guard(action):
    try:
        return action()
    except ps.ProgressError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


def _history(db, user_id, rows):
    topics = list(db.execute(select(Topic).where(Topic.user_id == user_id)).scalars())
    aliases = list(db.execute(select(TopicAlias).where(TopicAlias.user_id == user_id)).scalars())
    return ps.History(rows, topics, aliases)


class Context:
    """Everything one request needs, for one scope."""

    def __init__(self, db, user, chat_id, document, period="30d"):
        self.db, self.user_id, self.period = db, user.id, period
        self.scope, self.document = _scope(user.id, chat_id, document)
        self.rows, self.resolver = _rows_and_resolver(db, user.id, self.scope, self.document)
        self.history = _history(db, user.id, self.rows)
        self.now = clock.utcnow()
        self.start = _guard(lambda: ps.period_start(period, self.now, self.rows)) or self.now

    def period_info(self):
        return {"name": self.period, "from": self.start.isoformat(), "to": self.now.isoformat()}

    def topics(self):
        return _guard(lambda: ps.analyse_topics(self.rows, self.history, self.now, self.period))

    def styles_by_topic(self):
        import json
        return {
            p.topic_id: json.loads(p.styles) for p in self.db.execute(
                select(TopicPreference).where(TopicPreference.user_id == self.user_id)).scalars()
        }


def _ctx(db, user, chat_id, document, period):
    return Context(db, user, chat_id, document, period)


# ---------------------------------------------------------------- dashboard

@router.get("/progress/dashboard", response_model=DashboardResponse)
def dashboard(
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Everything the learning dashboard needs, in one call."""
    c = _ctx(db, current_user, chat_id, document, period)
    topics, _ = c.topics()
    now_result, then_result = c.history.mastery_as_of(c.now), c.history.mastery_as_of(c.start)
    overall, before = ps.overall_of(now_result), ps.overall_of(then_result)
    delta = (round(overall["mastery"] - before["mastery"], 1)
             if overall["status"] == "ok" and before["status"] == "ok" else None)

    scored = [r for r in c.rows if r.score is not None and r.evidence_type in mcfg.TYPE_WEIGHTS]
    pending = db.execute(
        select(func.count()).select_from(AdaptationSuggestion).where(
            AdaptationSuggestion.user_id == current_user.id, AdaptationSuggestion.status == "pending")
    ).scalar_one()
    prefs = db.execute(
        select(func.count()).select_from(TopicPreference).where(TopicPreference.user_id == current_user.id)
    ).scalar_one()

    activity = ps.activity_summary(c.rows, c.start, c.now)
    limit = pcfg.LIST_LIMIT
    return {
        "scope": c.scope, "period": c.period_info(), "generated_at": c.now.isoformat(),
        "overall": overall,
        "change_over_period": {
            "from": before["mastery"], "to": overall["mastery"], "delta": delta,
            "reason": None if delta is not None else
            "Needs an overall mastery figure at both the start of the period and now.",
        },
        # Short-window first-attempt accuracy next to the long-term engine score:
        # they answer different questions and are never blended.
        "recent_performance": ps.recent_performance(scored, c.now),
        "long_term": {"mastery": overall["mastery"], "level": overall["level"],
                      "status": overall["status"], "basis": "Phase 2.1 mastery engine (accuracy, "
                      "consistency, retention)."},
        "topics": [
            {"topic_id": t["topic_id"], "topic": t["topic"], "status": t["status"],
             "mastery": t["mastery"], "level": t["level"], "confidence": t["confidence"],
             "sufficiency": t["sufficiency"]["status"], "trend": t["trend"],
             "recent_performance": t["recent_performance"], "last_activity": t["last_activity"]}
            for t in topics
        ],
        "attention": ps.attention_topics(topics)[:limit],
        "improved": ps.improved_topics(topics)[:limit],
        "activity": {"summary": activity["summary"], "granularity": activity["granularity"]},
        "recommendations": recommendation_service.recommend(
            topics, c.now, c.styles_by_topic())[:limit],
        "adaptation": {"pending_suggestions": pending, "topic_preferences": prefs},
        "requirements": ms.requirements(),
    }


# ------------------------------------------------------------------- topics

@router.get("/progress/topics", response_model=TopicListProgress)
def progress_topics(
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Topic-wise mastery, confidence, evidence sufficiency and trend."""
    c = _ctx(db, current_user, chat_id, document, period)
    topics, no_topic = c.topics()
    return {
        "scope": c.scope, "period": c.period_info(),
        "topics": [ps.public(t) for t in topics],
        "summary": {
            "topics": len(topics),
            "with_mastery": sum(1 for t in topics if t["status"] == "ok"),
            "insufficient_data": sum(1 for t in topics if t["status"] != "ok"),
            "improving": sum(1 for t in topics if t["trend"]["direction"] == "improving"),
            "stagnating": sum(1 for t in topics if t["trend"]["direction"] == "stagnating"),
            "declining": sum(1 for t in topics if t["trend"]["direction"] == "declining"),
        },
        "scored_evidence_without_topic": no_topic,
    }


def _own_topic(db, user_id, topic_id):
    topic = topic_service.get_topic(db, user_id=user_id, topic_id=topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    return topic


@router.get("/progress/topics/{topic_id}", response_model=TopicDetailProgress)
def progress_topic_detail(
    topic_id: str,
    period: PeriodParam = "30d",
    granularity: GranularityParam = "auto",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """One topic: current analysis, its mastery history, why it changed in the
    period, per-document figures (overall scope) and its adaptation state."""
    import json
    topic = _own_topic(db, current_user.id, topic_id)
    c = _ctx(db, current_user, chat_id, document, period)
    analysed = _guard(lambda: ps.analyse_topic(c.rows, c.history, c.now, period, topic.canonical_label))
    key = analysed["topic_key"]
    gran, points = _guard(lambda: ps.bucket_ends(c.start, c.now, granularity))

    changes = None
    if analysed["evidence"]["scored_observations"] or analysed["status"] == "ok":
        changes = _guard(lambda: ps.explain_change(c.history, key, c.rows, c.start, c.now))
    else:
        changes = {"reasons": ["No evidence for this topic in this scope yet."]}

    pref = db.execute(select(TopicPreference).where(
        TopicPreference.user_id == current_user.id, TopicPreference.topic_id == analysed["topic_id"])
    ).scalar_one_or_none()
    pending = db.execute(select(AdaptationSuggestion).where(
        AdaptationSuggestion.user_id == current_user.id,
        AdaptationSuggestion.topic_id == analysed["topic_id"],
        AdaptationSuggestion.status == "pending")).scalars().first()

    return {
        "scope": c.scope, "period": c.period_info(),
        "topic": ps.public(analysed),
        "history": ps.topic_history(c.history, key, points), "granularity": gran,
        "changes": changes,
        "by_document": (ms.topic_by_document(c.rows, topic.canonical_label, c.resolver)
                        if c.scope["type"] == "overall" else None),
        "adaptation": {
            "preference": None if pref is None else {"styles": json.loads(pref.styles), "source": pref.source},
            "pending_suggestion_id": pending.id if pending else None,
        },
    }


@router.get("/progress/topics/{topic_id}/changes", response_model=ChangesResponse)
def progress_topic_changes(
    topic_id: str,
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The reasons behind a topic's mastery change over the period."""
    topic = _own_topic(db, current_user.id, topic_id)
    c = _ctx(db, current_user, chat_id, document, period)
    ref = c.history.resolver_as_of(c.now).resolve(topic.canonical_label)
    return {
        "scope": c.scope, "period": c.period_info(),
        "changes": _guard(lambda: ps.explain_change(c.history, ref.key, c.rows, c.start, c.now)),
    }


# ------------------------------------------------------------------ history

@router.get("/progress/history", response_model=HistoryResponse)
def progress_history(
    period: PeriodParam = "30d",
    granularity: GranularityParam = "auto",
    topic_id: Optional[str] = Query(default=None, min_length=1, max_length=64),
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mastery over time: overall, or for one topic. Every point is the state at
    that moment, rebuilt from the evidence that existed then."""
    topic = _own_topic(db, current_user.id, topic_id) if topic_id else None
    c = _ctx(db, current_user, chat_id, document, period)
    gran, points = _guard(lambda: ps.bucket_ends(c.start, c.now, granularity))
    if topic is None:
        series = ps.overall_history(c.history, points)
    else:
        ref = c.history.resolver_as_of(c.now).resolve(topic.canonical_label)
        series = ps.topic_history(c.history, ref.key, points)
    return {
        "scope": c.scope, "period": c.period_info(), "granularity": gran,
        "topic_id": topic.id if topic else None, "topic": topic.canonical_label if topic else None,
        "points": series, "note": HISTORY_NOTE,
    }


# ---------------------------------------------------------------- documents

@router.get("/progress/documents", response_model=DocumentsProgress)
def progress_documents(
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Progress per document. A document's figures use only evidence recorded
    for that PDF; quizzes over "all documents" of a chat (document: null) are
    their own entry."""
    user_id, now = current_user.id, clock.utcnow()
    if chat_id is not None:
        check_chat_context(user_id, chat_id, None)
        chats = [chat_id]
    else:
        chats = _existing_chats(db, user_id)

    rows = ms.load_evidence(db, user_id=user_id, chat_ids=chats)
    topic_service.ensure_topics(db, user_id=user_id, labels=[r.topic for r in rows if r.topic])
    rows = ms.load_evidence(db, user_id=user_id, chat_ids=chats)

    by_scope = {}
    for r in rows:
        by_scope.setdefault((r.chat_id, r.document), []).append(r)
    if chat_id is not None:         # PDFs of the chat that have no evidence yet
        folder = os.path.join(BASE_UPLOAD_FOLDER, f"user_{user_id}", f"chat_{chat_id}")
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith(".pdf"):
                by_scope.setdefault((chat_id, name), [])

    docs = _guard(lambda: ps.documents_progress(
        by_scope, lambda part: _history(db, user_id, part), now, period))
    for d in docs:
        d["document_available"] = d["document"] is None or os.path.isfile(
            os.path.join(BASE_UPLOAD_FOLDER, f"user_{user_id}", f"chat_{d['chat_id']}", d["document"]))
    start = _guard(lambda: ps.period_start(period, now, rows)) or now
    return {"period": {"name": period, "from": start.isoformat(), "to": now.isoformat()}, "documents": docs}


# ---------------------------------------------------- attention / improved

@router.get("/progress/attention", response_model=TopicListOnly)
def progress_attention(
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Topics that need attention: a computed mastery below proficient or a
    declining trend. Topics without enough evidence are not listed (no verdict
    without evidence)."""
    c = _ctx(db, current_user, chat_id, document, period)
    topics, _ = c.topics()
    return {"scope": c.scope, "period": c.period_info(), "topics": ps.attention_topics(topics)}


@router.get("/progress/improved", response_model=TopicListOnly)
def progress_improved(
    period: PeriodParam = "30d",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Recently improved topics (a measured upward trend over the period)."""
    c = _ctx(db, current_user, chat_id, document, period)
    topics, _ = c.topics()
    return {"scope": c.scope, "period": c.period_info(), "topics": ps.improved_topics(topics)}


# ----------------------------------------------------------------- activity

@router.get("/progress/activity", response_model=ActivityResponse)
def progress_activity(
    period: PeriodParam = "30d",
    granularity: GranularityParam = "auto",
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """How many learning activities of which kind happened, and how many of
    them count toward mastery."""
    c = _ctx(db, current_user, chat_id, document, period)
    return {
        "scope": c.scope, "period": c.period_info(),
        "activity": _guard(lambda: ps.activity_summary(c.rows, c.start, c.now, granularity)),
    }


# ---------------------------------------------------------- recommendations

@router.get("/recommendations", response_model=RecommendationsResponse)
def recommendations(
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Explainable revision recommendations from the learning profile: revision,
    repeated difficulty, improving, ready for advanced, spaced revision. Rule-based
    and deterministic; each item carries its evidence and confidence."""
    c = _ctx(db, current_user, chat_id, document, "30d")
    topics, _ = c.topics()
    recs = recommendation_service.recommend(topics, c.now, c.styles_by_topic())
    summary = {}
    for r in recs:
        summary[r["type"]] = summary.get(r["type"], 0) + 1
    return {
        "scope": c.scope, "generated_at": c.now.isoformat(), "recommendations": recs,
        "summary": summary,
        "note": "Rule-based from measured evidence; each recommendation lists why. No AI model "
                "decides these.",
    }
