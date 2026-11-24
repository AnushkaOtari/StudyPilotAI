import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import mastery_service, topic_service
from learning.topic_identity import normalize_topic_key
from rag.rag_pipeline import is_chat_deleting
from routes.learning import BASE_UPLOAD_FOLDER, check_chat_context
from schemas.mastery_schema import MasteryResponse, TopicMasteryResponse

router = APIRouter(prefix="/learning/mastery", tags=["Topic Mastery"])

# The user id always comes from the login token. There is no user id parameter.
#
# Scopes (documents are PDF names inside a chat; there is no separate document id):
#   no parameters        -> overall: all of the user's existing chats and documents
#   chat_id              -> that chat (all its documents, and its all-documents quizzes)
#   chat_id + document   -> that one PDF only


def _scope(user_id, chat_id, document):
    if document is not None and chat_id is None:
        raise HTTPException(
            status_code=422,
            detail="document needs chat_id: a document is a PDF inside one chat.",
        )
    if chat_id is None:
        return {"type": "overall"}, None
    # Raises 400/404/410 for a chat or PDF that is not this user's.
    document = check_chat_context(user_id, chat_id, document)
    return (
        {"type": "document" if document else "chat", "chat_id": chat_id, "document": document},
        document,
    )


def _existing_chats(db, user_id):
    """Overall mastery only counts chats that still exist for this user."""
    return [
        c for c in mastery_service.user_chat_ids(db, user_id=user_id)
        if not is_chat_deleting(user_id, c)
        and os.path.isdir(os.path.join(BASE_UPLOAD_FOLDER, f"user_{user_id}", f"chat_{c}"))
    ]


def _load(db, user_id, scope, document):
    if scope["type"] == "overall":
        return mastery_service.load_evidence(
            db, user_id=user_id, chat_ids=_existing_chats(db, user_id)
        )
    return mastery_service.load_evidence(
        db, user_id=user_id, chat_id=scope["chat_id"], document=document
    )


def _rows_and_resolver(db, user_id, scope, document):
    """The scope's evidence plus the user's topic identities. Any topic label in
    the evidence that has no stored identity yet (older evidence) is registered
    first: an idempotent, evidence-preserving backfill."""
    rows = _load(db, user_id, scope, document)
    created = topic_service.ensure_topics(
        db, user_id=user_id, labels=[r.topic for r in rows if r.topic]
    )
    if created:
        rows = _load(db, user_id, scope, document)   # the commit expired the loaded rows
    return rows, topic_service.build_resolver(db, user_id=user_id)


def topic_mastery_response(db, user_id, label, chat_id, document):
    """Shared by the by-name and by-id endpoints."""
    scope, document = _scope(user_id, chat_id, document)
    rows, resolver = _rows_and_resolver(db, user_id, scope, document)
    return {
        "scope": scope,
        "mastery": mastery_service.calculate_one_topic(rows, label, resolver),
        "by_document": (
            mastery_service.topic_by_document(rows, label, resolver)
            if scope["type"] == "overall" else None
        ),
        "requirements": mastery_service.requirements(),
    }


@router.get("", response_model=MasteryResponse)
def get_mastery(
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mastery of every topic the student has evidence for, in one scope."""
    scope, document = _scope(current_user.id, chat_id, document)
    rows, resolver = _rows_and_resolver(db, current_user.id, scope, document)
    return {"scope": scope, **mastery_service.calculate_topics(rows, resolver)}


@router.get("/{topic:path}", response_model=TopicMasteryResponse)
def get_topic_mastery(
    topic: str,
    chat_id: Optional[str] = Query(default=None, min_length=1, max_length=128),
    document: Optional[str] = Query(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mastery of one topic, by name. Wording that is safely equivalent (case,
    spacing, ...) finds the same topic. For the overall scope the answer also
    lists the same topic per document."""
    topic = topic.strip()
    if not topic or len(topic) > 120 or normalize_topic_key(topic) is None:
        raise HTTPException(status_code=422, detail="Invalid topic.")
    return topic_mastery_response(db, current_user.id, topic, chat_id, document)
