"""Stored topic identities: who owns which topic, and what it is called.

Every function takes the user id and only ever reads or writes that user's
rows, so identities and aliases can never cross a user boundary.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from learning.models import LearningEvidence, Topic, TopicAlias
from learning.topic_identity import TopicRef, normalize_topic_key


class TopicError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _label(label):
    return " ".join(label.split())[:120]


# ----------------------------------------------------------------- identity

def get_or_create_topic(db: Session, *, user_id, label):
    """The user's topic for this label, created the first time its key is seen.
    The same key always returns the same topic. Returns None for an unusable
    label. Does not commit (the caller's transaction decides)."""
    key = normalize_topic_key(label)
    if key is None:
        return None
    query = select(Topic).where(Topic.user_id == user_id, Topic.normalized_key == key)
    topic = db.execute(query).scalar_one_or_none()
    if topic is not None:
        return topic

    topic = Topic(id=uuid.uuid4().hex, user_id=user_id, normalized_key=key, canonical_label=_label(label))
    try:
        with db.begin_nested():
            db.add(topic)
    except IntegrityError:
        # Two requests registered the same new topic at once: keep the winner.
        return db.execute(query).scalar_one()
    return topic


def ensure_topics(db: Session, *, user_id, labels):
    """Register every label that has no topic yet (first label wins as the
    canonical label). Idempotent: running it again changes nothing. Returns the
    number of topics created and commits only if there were any."""
    created = 0
    known = {t.normalized_key for t in db.execute(select(Topic).where(Topic.user_id == user_id)).scalars()}
    for label in labels:
        key = normalize_topic_key(label)
        if key is None or key in known:
            continue
        if get_or_create_topic(db, user_id=user_id, label=label) is not None:
            known.add(key)
            created += 1
    if created:
        db.commit()
    return created


def backfill_topics(db: Session, *, user_id=None):
    """Give every topic label already in learning_evidence a stored identity.
    Safe to repeat. Reads evidence, writes only to `topics`; no evidence row is
    changed or removed. Returns {"users": n, "topics_created": n}."""
    query = select(LearningEvidence.user_id).where(LearningEvidence.topic.is_not(None)).distinct()
    if user_id is not None:
        query = query.where(LearningEvidence.user_id == user_id)
    users = sorted(u for (u,) in db.execute(query))
    created = 0
    for uid in users:
        labels = [
            t for (t,) in db.execute(
                select(LearningEvidence.topic)
                .where(LearningEvidence.user_id == uid, LearningEvidence.topic.is_not(None))
                .order_by(LearningEvidence.id)
            )
        ]
        created += ensure_topics(db, user_id=uid, labels=labels)
    return {"users": len(users), "topics_created": created}


# --------------------------------------------------------------- resolution

class TopicResolver:
    """Label -> the user's topic. An alias wins over the label's own topic
    (that is what makes a merge take effect). A label with no stored topic
    still resolves by its key, with no id (legacy evidence is never lost)."""

    def __init__(self, topics, aliases):
        self.by_id = {t.id: t for t in topics}
        self.by_key = {t.normalized_key: t for t in topics}
        self.alias_to_topic = {
            a.alias_key: self.by_id[a.topic_id] for a in aliases if a.topic_id in self.by_id
        }

    def resolve(self, label):
        key = normalize_topic_key(label)
        if key is None:
            return None
        topic = self.alias_to_topic.get(key) or self.by_key.get(key)
        if topic is None:
            return TopicRef(None, key, None)
        return TopicRef(topic.id, topic.normalized_key, topic.canonical_label)

    def resolve_id(self, topic_id):
        topic = self.by_id.get(topic_id)
        return None if topic is None else self.resolve(topic.canonical_label)


def build_resolver(db: Session, *, user_id):
    topics = list(db.execute(select(Topic).where(Topic.user_id == user_id)).scalars())
    aliases = list(db.execute(select(TopicAlias).where(TopicAlias.user_id == user_id)).scalars())
    return TopicResolver(topics, aliases)


def get_topic(db: Session, *, user_id, topic_id):
    """The user's own topic, or None. Another user's id looks like a missing one."""
    if not isinstance(topic_id, str):
        return None
    return db.execute(
        select(Topic).where(Topic.id == topic_id, Topic.user_id == user_id)
    ).scalar_one_or_none()


# ------------------------------------------------------------------ aliases

def add_alias(db: Session, *, user_id, alias_label, topic_id, note=None, source="manual"):
    """Record that `alias_label` means the same topic as one of this user's
    topics. Explicit and auditable (who/when/why is on the row). Reversible with
    remove_alias; changes no evidence. Raises TopicError if it is not allowed."""
    target = get_topic(db, user_id=user_id, topic_id=topic_id)
    if target is None:
        raise TopicError("Topic not found.", 404)

    key = normalize_topic_key(alias_label)
    if key is None:
        raise TopicError("The alias is not a usable topic name.", 422)
    if key == target.normalized_key:
        raise TopicError("That wording is already this topic.", 422)

    aliases = list(db.execute(select(TopicAlias).where(TopicAlias.user_id == user_id)).scalars())
    if any(a.alias_key == key for a in aliases):
        raise TopicError("That wording is already an alias.", 409)
    if any(a.alias_key == target.normalized_key for a in aliases):
        raise TopicError("The target topic is itself merged into another topic.", 422)
    alias_topic = db.execute(
        select(Topic).where(Topic.user_id == user_id, Topic.normalized_key == key)
    ).scalar_one_or_none()
    if alias_topic is not None and any(a.topic_id == alias_topic.id for a in aliases):
        raise TopicError("Other wordings are already merged into that topic.", 422)

    alias = TopicAlias(
        user_id=user_id, alias_key=key, alias_label=_label(alias_label),
        topic_id=target.id, source=source, note=note,
    )
    db.add(alias)
    db.commit()
    db.refresh(alias)
    return alias


def remove_alias(db: Session, *, user_id, alias_id):
    """Undo a merge. Only the mapping row goes; evidence and topics stay."""
    alias = db.execute(
        select(TopicAlias).where(TopicAlias.id == alias_id, TopicAlias.user_id == user_id)
    ).scalar_one_or_none()
    if alias is None:
        raise TopicError("Alias not found.", 404)
    db.delete(alias)
    db.commit()


def list_aliases(db: Session, *, user_id):
    return list(
        db.execute(
            select(TopicAlias).where(TopicAlias.user_id == user_id).order_by(TopicAlias.id)
        ).scalars()
    )
