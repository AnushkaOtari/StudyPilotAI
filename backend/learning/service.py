"""Records learning evidence. No FastAPI in here: the routes check who the
user is and that the chat/document is theirs, then call these functions.
"""

import hashlib
import json
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from learning import quiz_store
from learning import topic_service
from learning.models import LearningEvidence

# ---------------------------------------------------------------- constants

SOURCE_QUIZ = "quiz"
SOURCE_FLASHCARD = "flashcard"
SOURCE_CHAT = "chat"

TYPE_QUIZ_ANSWER = "quiz_answer"
TYPE_FLASHCARD_RECALL = "flashcard_recall"
TYPE_UNDERSTANDING_CHECK = "understanding_check"
TYPE_DIFFICULTY_SIGNAL = "difficulty_signal"

# outcome -> score. A score of None means "not evidence of mastery".
QUIZ_SCORES = {"correct": 1.0, "incorrect": 0.0, "skipped": None}
FLASHCARD_SCORES = {"remembered": 1.0, "partial": 0.5, "forgot": 0.0}
CHECK_SCORES = {"understood": 1.0, "partial": 0.5, "not_understood": 0.0}

DIFFICULTIES = {"easy", "medium", "hard"}

# Topic names the quiz generator falls back to when it has no real topic.
# They carry no information, so they are not stored as a topic.
GENERIC_TOPICS = {
    "", "general", "unknown", "none", "n/a", "na", "misc", "miscellaneous",
    "other", "topic", "untitled", "(no topic)",
}

MAX_TOPIC_LENGTH = 120
MAX_TEXT_LENGTH = 2000

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class EvidenceError(ValueError):
    """The submitted evidence is not acceptable. `status_code` is for the route."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ------------------------------------------------------------------ helpers

def clean_id(value, field):
    """Attempt / session / check ids come from the client: keep them tame."""
    value = (value or "").strip() if isinstance(value, str) else ""
    if not ID_RE.fullmatch(value):
        raise EvidenceError(
            f"{field} must be 1-64 characters: letters, numbers, '_' or '-'.",
            422,
        )
    return value


def normalize_topic(topic):
    """The topic exactly as the quiz/card named it, or None.

    Nothing is inferred: a missing or generic topic stays None, so later
    phases never attribute evidence to a topic nobody identified.
    """
    if not isinstance(topic, str):
        return None
    topic = re.sub(r"\s+", " ", topic).strip()
    if topic.lower() in GENERIC_TOPICS:
        return None
    return topic[:MAX_TOPIC_LENGTH]


def normalize_difficulty(difficulty):
    if isinstance(difficulty, str) and difficulty.strip().lower() in DIFFICULTIES:
        return difficulty.strip().lower()
    return None


def question_key(question, question_id=None):
    """A stable id for a question/card within a session."""
    if question_id:
        return clean_id(question_id, "question_id")
    text = re.sub(r"\s+", " ", question or "").strip().lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _as_bool(value, field):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise EvidenceError(f"{field} must be true or false for a true/false question.", 422)


def _text(value):
    return None if value is None else str(value).strip()[:MAX_TEXT_LENGTH]


def grade_quiz_answer(question_type, selected, correct):
    """'correct', 'incorrect' or 'skipped'.

    Same rule the quiz page uses, so the stored result matches what the
    student saw: multiple choice and fill-in-the-blank compare trimmed,
    case-insensitive text; true/false compares the two booleans.
    A question left unanswered is 'skipped', not 'incorrect'.
    """
    if selected is None or (isinstance(selected, str) and not selected.strip()):
        return "skipped"

    if question_type == "true_false":
        return (
            "correct"
            if _as_bool(selected, "selected_answer") == _as_bool(correct, "correct_answer")
            else "incorrect"
        )

    same = str(selected).strip().lower() == str(correct).strip().lower()
    return "correct" if same else "incorrect"


# ---------------------------------------------------------------- recording

def record_evidence(
    db: Session,
    *,
    user_id,
    chat_id,
    document,
    source,
    evidence_type,
    session_id,
    item_key,
    outcome,
    score,
    topic=None,
    question=None,
    selected_answer=None,
    correct_answer=None,
    difficulty=None,
    commit=True,
):
    """Store one piece of evidence. Returns (row, created).

    Sending the same item of the same session again returns the row that is
    already stored (created=False) and changes nothing: it is not counted
    twice and the first answer stands.
    """
    scope = (
        LearningEvidence.user_id == user_id,
        LearningEvidence.chat_id == chat_id,
        LearningEvidence.evidence_type == evidence_type,
        LearningEvidence.session_id == session_id,
        LearningEvidence.item_key == item_key,
    )

    existing = db.execute(select(LearningEvidence).where(*scope)).scalar_one_or_none()
    if existing is not None:
        return existing, False

    topic = normalize_topic(topic)
    if topic is not None:
        # New evidence resolves its topic through the identity system: the first
        # time a topic's key is seen it gets its stable id, afterwards the same one.
        topic_service.get_or_create_topic(db, user_id=user_id, label=topic)

    row = LearningEvidence(
        user_id=user_id,
        chat_id=chat_id,
        document=document,
        source=source,
        evidence_type=evidence_type,
        session_id=session_id,
        item_key=item_key,
        topic=topic,
        question=_text(question),
        selected_answer=_text(selected_answer),
        correct_answer=_text(correct_answer),
        difficulty=normalize_difficulty(difficulty),
        outcome=outcome,
        score=score,
    )

    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        # Two identical requests raced: the other one won, so this is a duplicate.
        existing = db.execute(select(LearningEvidence).where(*scope)).scalar_one()
        return existing, False

    if commit:
        db.commit()
        db.refresh(row)
    return row, True


def record_quiz_attempt(
    db, *, user_id, chat_id, attempt_id, quiz_id, answers, claimed_document=None
):
    """Record the answers of one attempt at a stored quiz.

    The client only says WHICH question and WHAT it selected. The question, its
    type, topic, difficulty, document and correct answer all come from the quiz
    saved on the server, and the answer is graded here. Returns
    [(evidence_row, created, question), ...] in the order submitted.

    Everything is checked before anything is stored, so one bad answer stores
    nothing from the attempt.
    """
    attempt_id = clean_id(attempt_id, "attempt_id")

    quiz = quiz_store.get_user_quiz(
        db, quiz_id=quiz_id, user_id=user_id, chat_id=chat_id
    )
    if quiz is None:
        raise EvidenceError("Quiz not found.", 404)

    # A client that names a document must name the quiz's own document.
    if claimed_document is not None and claimed_document.strip() != (quiz.document or ""):
        raise EvidenceError("Quiz not found.", 404)

    questions = {q.id: q for q in quiz.questions}

    prepared = []
    for index, a in enumerate(answers, start=1):
        # A question of another quiz (or another user's quiz) is "not in this
        # quiz" - the same answer whether or not that question exists.
        q = questions.get(a["question_id"])
        if q is None:
            raise EvidenceError(
                f"Answer {index}: question_id does not belong to this quiz.", 422
            )
        try:
            selected = a.get("selected_answer")
            if (
                q.type == "mcq"
                and isinstance(selected, str)
                and selected.strip()
                and selected.strip() not in json.loads(q.options)
            ):
                raise EvidenceError("selected_answer is not one of the options.", 422)
            outcome = grade_quiz_answer(q.type, selected, json.loads(q.correct_answer))
        except EvidenceError as e:
            raise EvidenceError(f"Answer {index}: {e.message}", e.status_code)
        prepared.append((q, selected, outcome))

    results = []
    for q, selected, outcome in prepared:
        row, created = record_evidence(
            db,
            user_id=user_id,
            chat_id=quiz.chat_id,
            document=quiz.document,
            source=SOURCE_QUIZ,
            evidence_type=TYPE_QUIZ_ANSWER,
            session_id=attempt_id,
            item_key=q.id,
            outcome=outcome,
            score=QUIZ_SCORES[outcome],
            topic=q.topic,
            question=q.question,
            selected_answer=selected,
            correct_answer=json.loads(q.correct_answer),
            difficulty=q.difficulty,
            commit=False,
        )
        results.append((row, created, q))
    db.commit()
    return results


def record_flashcard_reviews(db, *, user_id, chat_id, document, session_id, reviews):
    """Record how a student rated each card in one review session.

    Only an explicit recall rating counts. A card that was generated or shown
    but never rated produces no evidence.
    """
    session_id = clean_id(session_id, "session_id")

    prepared = []
    for index, r in enumerate(reviews, start=1):
        try:
            key = question_key(r["question"], r.get("card_id"))
        except EvidenceError as e:
            raise EvidenceError(f"Review {index}: {e.message}", e.status_code)
        prepared.append((r, key))

    results = []
    for r, key in prepared:
        results.append(
            record_evidence(
                db,
                user_id=user_id,
                chat_id=chat_id,
                document=document,
                source=SOURCE_FLASHCARD,
                evidence_type=TYPE_FLASHCARD_RECALL,
                session_id=session_id,
                item_key=key,
                outcome=r["recall"],
                score=FLASHCARD_SCORES[r["recall"]],
                topic=r.get("topic"),
                question=r["question"],
                commit=False,
            )
        )
    db.commit()
    return results


def record_understanding_check(
    db, *, user_id, chat_id, document, check_id, result, topic=None, question=None
):
    """An explicit 'did you understand that?' result from the chat."""
    check = clean_id(check_id, "check_id")
    return record_evidence(
        db,
        user_id=user_id,
        chat_id=chat_id,
        document=document,
        source=SOURCE_CHAT,
        evidence_type=TYPE_UNDERSTANDING_CHECK,
        session_id=check,
        item_key=check,
        outcome=result,
        score=CHECK_SCORES[result],
        topic=topic,
        question=question,
    )


def record_difficulty_signal(
    db, *, user_id, chat_id, document, signal_id, signal, topic=None
):
    """A possible sign the student found something hard (e.g. asked for a
    simpler explanation). It is kept as a signal only: score=None, so it can
    never lower a mastery figure by itself."""
    sid = clean_id(signal_id, "signal_id")
    return record_evidence(
        db,
        user_id=user_id,
        chat_id=chat_id,
        document=document,
        source=SOURCE_CHAT,
        evidence_type=TYPE_DIFFICULTY_SIGNAL,
        session_id=sid,
        item_key=sid,
        outcome=signal,
        score=None,
        topic=topic,
    )


# ------------------------------------------------------------------ reading

def list_evidence(db, *, user_id, chat_id=None, document=None, source=None):
    """A user's evidence, oldest first. Always limited to `user_id`."""
    query = select(LearningEvidence).where(LearningEvidence.user_id == user_id)
    if chat_id is not None:
        query = query.where(LearningEvidence.chat_id == chat_id)
    if document is not None:
        query = query.where(LearningEvidence.document == document)
    if source is not None:
        query = query.where(LearningEvidence.source == source)
    query = query.order_by(LearningEvidence.id)
    return list(db.execute(query).scalars())
