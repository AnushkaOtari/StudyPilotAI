from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from auth.database import Base


class LearningEvidence(Base):
    """One thing a student did that shows how well they understand a topic.

    One row = one answered quiz question, one reviewed flashcard, one
    understanding check, or one difficulty signal. Rows are never updated:
    the first record for an item wins (see the unique constraint).
    """

    __tablename__ = "learning_evidence"

    id = Column(Integer, primary_key=True, index=True)

    # Always the logged-in user (from the login token, never the request body).
    user_id = Column(Integer, nullable=False, index=True)
    chat_id = Column(String, nullable=False)
    # PDF file name inside the chat. NULL when the activity covered all
    # documents of the chat (the document is never guessed).
    document = Column(String, nullable=True)

    # quiz | flashcard | chat
    source = Column(String(20), nullable=False)
    # quiz_answer | flashcard_recall | understanding_check | difficulty_signal
    evidence_type = Column(String(30), nullable=False)

    # Quiz attempt id, flashcard review session id, or chat check/signal id.
    session_id = Column(String(64), nullable=False)
    # The item inside that session (question / card), so it is counted once.
    item_key = Column(String(64), nullable=False)

    # Only set when the quiz/card/check actually named a topic.
    topic = Column(String(120), nullable=True)
    question = Column(Text, nullable=True)
    selected_answer = Column(Text, nullable=True)
    correct_answer = Column(Text, nullable=True)
    difficulty = Column(String(10), nullable=True)

    # correct | incorrect | skipped | remembered | partial | forgot |
    # understood | not_understood | simplify_request
    outcome = Column(String(20), nullable=False)
    # 1.0, 0.5 or 0.0 for scored evidence. NULL means "not mastery evidence"
    # (skipped questions and difficulty signals).
    score = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        # Re-sending the same item of the same session is not counted twice.
        UniqueConstraint(
            "user_id",
            "chat_id",
            "evidence_type",
            "session_id",
            "item_key",
            name="uq_learning_evidence_item",
        ),
        Index(
            "ix_learning_evidence_scope",
            "user_id",
            "chat_id",
            "document",
        ),
    )


class Quiz(Base):
    """A quiz that /quiz/generate produced, kept on the server.

    The server, not the browser, is the source of truth for the answers: a
    submission only names a quiz and a question, and is graded against the
    correct answer stored here.
    """

    __tablename__ = "quizzes"

    # Random and unguessable (uuid4 hex); it is also the quiz id the client sees.
    id = Column(String(32), primary_key=True)

    # The user who generated it. Only this user can submit answers to it.
    user_id = Column(Integer, nullable=False, index=True)
    chat_id = Column(String, nullable=False)
    # PDF the quiz was limited to, or NULL for all documents of the chat.
    document = Column(String, nullable=True)

    # What was asked for (informational).
    difficulty = Column(String(20), nullable=True)
    question_type = Column(String(20), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    questions = relationship(
        "QuizQuestion",
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="QuizQuestion.position",
    )

    __table_args__ = (Index("ix_quizzes_scope", "user_id", "chat_id"),)


class QuizQuestion(Base):
    """One generated question, with its answer key."""

    __tablename__ = "quiz_questions"

    # Random (uuid4 hex): the stable question id the client sees.
    id = Column(String(32), primary_key=True)
    quiz_id = Column(
        String(32),
        ForeignKey("quizzes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position = Column(Integer, nullable=False)

    question = Column(Text, nullable=False)
    # mcq | true_false | fill_blank
    type = Column(String(20), nullable=False)
    difficulty = Column(String(20), nullable=True)
    topic = Column(Text, nullable=True)
    # JSON list for mcq, NULL otherwise.
    options = Column(Text, nullable=True)
    # JSON, so true/false stays a boolean and text stays text.
    correct_answer = Column(Text, nullable=False)
    explanation = Column(Text, nullable=True)
    source_chunk = Column(Text, nullable=True)

    quiz = relationship("Quiz", back_populates="questions")

    __table_args__ = (
        UniqueConstraint("quiz_id", "position", name="uq_quiz_question_position"),
    )


class Topic(Base):
    """A topic's stable identity, one per (user, normalized key).

    The id never changes and is what the API reports as topic_id. The original
    wording of every piece of evidence stays in learning_evidence.topic; this
    row only records which normalized key it belongs to and the first label
    that was seen for it. learning_evidence is linked to its topic through
    that key (see learning/topic_identity.py), so no column was added to the
    existing evidence table and no historical row is rewritten.
    """

    __tablename__ = "topics"

    id = Column(String(32), primary_key=True)             # uuid4 hex
    user_id = Column(Integer, nullable=False, index=True)
    normalized_key = Column(String(512), nullable=False)
    canonical_label = Column(String(120), nullable=False)  # first label seen
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "normalized_key", name="uq_topic_user_key"),
    )


class TopicAlias(Base):
    """An explicit, auditable statement that one normalized key means the same
    topic as another topic of the SAME user. Nothing creates aliases
    automatically; they exist for a later, student-driven correction feature.
    Deleting an alias undoes the merge: no evidence or topic is ever changed.
    """

    __tablename__ = "topic_aliases"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    alias_key = Column(String(512), nullable=False)
    alias_label = Column(String(120), nullable=False)      # the wording given
    topic_id = Column(String(32), ForeignKey("topics.id"), nullable=False, index=True)
    source = Column(String(20), nullable=False, default="manual")
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    topic = relationship("Topic")

    __table_args__ = (
        UniqueConstraint("user_id", "alias_key", name="uq_topic_alias_user_key"),
    )


# ---------------------------------------------------------------------------
# Phase 2.3: adaptive learning
#
# Nothing below stores mastery. Mastery is always calculated from
# learning_evidence; these tables only hold what the STUDENT chose
# (preferences, decisions) and what the backend suggested or generated.
# ---------------------------------------------------------------------------

class TopicPreference(Base):
    """How one student wants one topic taught (e.g. Mathematics: simple +
    step-by-step). A preference is a choice, never a mastery signal: nothing in
    the mastery or adaptation engines reads it as weakness."""

    __tablename__ = "topic_preferences"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    topic_id = Column(String(32), ForeignKey("topics.id"), nullable=False)
    # JSON list of style ids from learning/adaptation_config.STYLES.
    styles = Column(Text, nullable=False)
    # manual | suggestion
    source = Column(String(20), nullable=False, default="manual")
    suggestion_id = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "topic_id", name="uq_topic_preference_user_topic"),
    )


class AdaptationSuggestion(Base):
    """An explainable suggestion to teach one topic differently. Created by the
    deterministic adaptation engine, decided by the student."""

    __tablename__ = "adaptation_suggestions"

    id = Column(String(32), primary_key=True)             # uuid4 hex
    user_id = Column(Integer, nullable=False)
    topic_id = Column(String(32), ForeignKey("topics.id"), nullable=False)

    # repeated_difficulty | retention_decay | inconsistent_performance | ready_for_advanced
    pattern = Column(String(40), nullable=False)
    # pending | accepted | declined | superseded | expired
    status = Column(String(12), nullable=False, default="pending")
    # confirmed (mastery engine agrees) | preliminary (mastery not computable yet)
    evidence_level = Column(String(12), nullable=False)
    confidence = Column(String(8), nullable=False)

    recommended_styles = Column(Text, nullable=False)     # JSON list
    reasons = Column(Text, nullable=False)                # JSON list of sentences
    metrics = Column(Text, nullable=False)                # JSON: the numbers behind it

    # pattern + id of the topic's newest scored evidence: the same evidence
    # state can only ever produce one suggestion (no duplicates, no nagging).
    trigger_key = Column(String(80), nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    decided_at = Column(DateTime, nullable=True)
    # accept | keep_current
    decision = Column(String(16), nullable=True)
    applied_styles = Column(Text, nullable=True)           # JSON, when accepted
    # What the topic looked like when the student decided (for later evaluation).
    baseline = Column(Text, nullable=True)                 # JSON

    __table_args__ = (
        UniqueConstraint("user_id", "topic_id", "trigger_key", name="uq_adaptation_trigger"),
        Index("ix_adaptation_user_status", "user_id", "status"),
        Index("ix_adaptation_user_topic", "user_id", "topic_id"),
    )


class AdaptiveExplanation(Base):
    """One personalized explanation StudyPilot generated (or previewed). Kept so
    an immediate understanding check can be tied to it and so the analytics can
    tell whether an accepted adaptation was actually used."""

    __tablename__ = "adaptive_explanations"

    id = Column(String(32), primary_key=True)             # uuid4 hex
    user_id = Column(Integer, nullable=False)
    topic_id = Column(String(32), ForeignKey("topics.id"), nullable=False)
    chat_id = Column(String, nullable=False)
    document = Column(String, nullable=True)

    styles = Column(Text, nullable=False)                  # JSON list that was applied
    # explicit | suggestion | preference | default
    style_source = Column(String(12), nullable=False)
    suggestion_id = Column(String(32), nullable=True)
    is_preview = Column(Boolean, nullable=False, default=False)
    # False when the notes did not contain the answer (nothing to check).
    answer_found = Column(Boolean, nullable=False, default=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        Index("ix_adaptive_explanation_user_topic", "user_id", "topic_id"),
    )
