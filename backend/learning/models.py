from datetime import datetime

from sqlalchemy import (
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
