from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import mastery_service, topic_service
from learning.models import Topic
from routes.mastery import topic_mastery_response
from schemas.mastery_schema import TopicMasteryResponse
from schemas.topic_schema import TopicListResponse

router = APIRouter(prefix="/learning/topics", tags=["Topics"])

# Read-only. The user id always comes from the login token, and every lookup is
# limited to that user's own topics: another user's topic id is "not found".


@router.get("", response_model=TopicListResponse)
def list_topics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The student's topics with their stable ids, every original wording that
    was used for them, and any explicit aliases."""
    user_id = current_user.id
    rows = mastery_service.load_evidence(db, user_id=user_id)
    topic_service.ensure_topics(db, user_id=user_id, labels=[r.topic for r in rows if r.topic])
    resolver = topic_service.build_resolver(db, user_id=user_id)

    labels = {}
    for original, count in Counter(" ".join(r.topic.split()) for r in rows if r.topic).items():
        ref = resolver.resolve(original)
        if ref is not None and ref.id is not None:
            labels.setdefault(ref.id, []).append({"name": original, "evidence": count})

    aliases = {}
    for a in topic_service.list_aliases(db, user_id=user_id):
        aliases.setdefault(a.topic_id, []).append({
            "alias_id": a.id, "alias_label": a.alias_label, "alias_key": a.alias_key,
            "source": a.source, "note": a.note, "created_at": a.created_at,
        })

    topics = list(db.execute(
        select(Topic).where(Topic.user_id == user_id).order_by(Topic.normalized_key)
    ).scalars())
    out = []
    for t in topics:
        target = resolver.resolve(t.canonical_label)
        out.append({
            "topic_id": t.id,
            "canonical_topic": t.canonical_label,
            "normalized_key": t.normalized_key,
            "original_topic_labels": sorted(labels.get(t.id, []), key=lambda x: (-x["evidence"], x["name"])),
            "aliases": aliases.get(t.id, []),
            "merged_into": target.id if target and target.id != t.id else None,
            "created_at": t.created_at,
        })
    return {"topics": out}


@router.get("/{topic_id}/mastery", response_model=TopicMasteryResponse)
def get_topic_mastery_by_id(
    topic_id: str,
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mastery of one topic, by its stable id (same scopes as /learning/mastery)."""
    topic = topic_service.get_topic(db, user_id=current_user.id, topic_id=topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    return topic_mastery_response(db, current_user.id, topic.canonical_label, chat_id, document)
