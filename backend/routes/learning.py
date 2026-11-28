import json
import os
import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import service
from learning.adaptation_refresh import refresh_after_evidence
from rag.rag_pipeline import is_chat_deleting
from schemas.learning_schema import (
    DifficultySignal,
    EvidenceResponse,
    FlashcardReviewSubmission,
    QuizSubmission,
    QuizSubmissionResponse,
    UnderstandingCheck,
)

router = APIRouter(prefix="/learning", tags=["Learning Evidence"])

# Must match BASE_UPLOAD_FOLDER in app.py. A chat belongs to the logged-in user
# only if it has an upload folder under THAT user's own directory.
BASE_UPLOAD_FOLDER = "uploads"
SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


# -----------------------------
# Helpers
# -----------------------------

def check_chat_context(user_id, chat_id, document):
    """The chat must be this user's, and the document (if given) must be a
    PDF in that chat. Another user's chat looks exactly like a missing one.
    """
    if not SAFE_SEGMENT_RE.fullmatch(str(chat_id)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid chat id.",
        )

    if is_chat_deleting(user_id, chat_id):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This chat has been deleted.",
        )

    folder = os.path.join(
        BASE_UPLOAD_FOLDER, f"user_{user_id}", f"chat_{chat_id}"
    )

    if not os.path.isdir(folder):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat not found.",
        )

    if document is None:
        return None

    document = document.strip()
    if (
        not document
        or os.path.basename(document) != document
        or not document.lower().endswith(".pdf")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="document must be a PDF file name such as 'notes.pdf'.",
        )

    if not os.path.isfile(os.path.join(folder, document)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not found in this chat.",
        )

    return document


def _respond(session_id, results):
    """Turn [(row, created), ...] into the API response."""
    return {
        "session_id": session_id,
        "recorded": sum(1 for _, created in results if created),
        "duplicates": sum(1 for _, created in results if not created),
        "results": [
            {
                "item_key": row.item_key,
                "outcome": row.outcome,
                "score": row.score,
                "recorded": created,
            }
            for row, created in results
        ],
    }


def _run(action):
    try:
        return action()
    except service.EvidenceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


# -----------------------------
# Endpoints
# -----------------------------
# The user id always comes from the login token, never from the request body.

@router.post("/quiz/submit", response_model=QuizSubmissionResponse)
def submit_quiz(
    request: QuizSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record a finished quiz attempt (generating a quiz records nothing).

    Answers are graded on the server against the answer key saved when the quiz
    was generated. The request cannot carry an answer key or a verdict.
    """
    # The chat must still be this user's. The document is not taken from the
    # request: the quiz knows which PDF it was about.
    check_chat_context(current_user.id, request.chat_id, None)

    results = _run(
        lambda: service.record_quiz_attempt(
            db,
            user_id=current_user.id,
            chat_id=request.chat_id,
            attempt_id=request.attempt_id,
            quiz_id=request.quiz_id,
            answers=[a.model_dump() for a in request.answers],
            claimed_document=request.document,
        )
    )

    submitted = {a.question_id: a.selected_answer for a in request.answers}
    response = {
        "quiz_id": request.quiz_id,
        "session_id": request.attempt_id.strip(),
        "recorded": sum(1 for _, created, _ in results if created),
        "duplicates": sum(1 for _, created, _ in results if not created),
        "results": [
            {
                "item_key": row.item_key,
                "question_id": q.id,
                "outcome": row.outcome,
                "score": row.score,
                "recorded": created,
                "selected_answer": submitted.get(q.id),
                "correct_answer": json.loads(q.correct_answer),
                "explanation": q.explanation,
                "source_chunk": q.source_chunk,
            }
            for row, created, q in results
        ],
    }

    # The evidence is saved. Check the adaptation rules once for the whole
    # attempt; this never fails the submission (see refresh_after_evidence).
    refresh_after_evidence(
        db, user_id=current_user.id, results=[(row, created) for row, created, _ in results]
    )
    return response


@router.post("/flashcards/review", response_model=EvidenceResponse)
def review_flashcards(
    request: FlashcardReviewSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record how the student rated flashcards in a review session."""
    document = check_chat_context(current_user.id, request.chat_id, request.document)

    results = _run(
        lambda: service.record_flashcard_reviews(
            db,
            user_id=current_user.id,
            chat_id=request.chat_id,
            document=document,
            session_id=request.session_id,
            reviews=[r.model_dump() for r in request.reviews],
        )
    )
    response = _respond(request.session_id.strip(), results)
    # The evidence is saved: check the adaptation rules once for the whole review.
    refresh_after_evidence(db, user_id=current_user.id, results=results)
    return response


@router.post("/understanding-check", response_model=EvidenceResponse)
def understanding_check(
    request: UnderstandingCheck,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record the result of an explicit understanding check in the chat."""
    document = check_chat_context(current_user.id, request.chat_id, request.document)

    result = _run(
        lambda: service.record_understanding_check(
            db,
            user_id=current_user.id,
            chat_id=request.chat_id,
            document=document,
            check_id=request.check_id,
            result=request.result,
            topic=request.topic,
            question=request.question,
        )
    )
    return _respond(request.check_id.strip(), [result])


@router.post("/signals", response_model=EvidenceResponse)
def difficulty_signal(
    request: DifficultySignal,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record a possible difficulty signal (e.g. a request for a simpler
    explanation). It is never scored, so it cannot lower mastery by itself."""
    document = check_chat_context(current_user.id, request.chat_id, request.document)

    result = _run(
        lambda: service.record_difficulty_signal(
            db,
            user_id=current_user.id,
            chat_id=request.chat_id,
            document=document,
            signal_id=request.signal_id,
            signal=request.signal,
            topic=request.topic,
        )
    )
    return _respond(request.signal_id.strip(), [result])
