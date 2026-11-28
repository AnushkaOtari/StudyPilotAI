"""Removing the learning records a deleted chat owned.

Chat-owned (deleted here, only where BOTH user_id and chat_id match):
  learning_evidence      every answer, rating, check and signal recorded in the chat
  adaptive_explanations  the personalized explanations generated in the chat
  quizzes + questions    the chat's stored quizzes; their questions go with them
                         through the ORM cascade

User-wide (kept): topics, topic aliases, topic preferences and adaptation
suggestions belong to the student, not to one chat. Suggestions that rested on
the deleted evidence are brought up to date separately by
adaptation_refresh.refresh_for_user(), which expires the ones that no longer hold.

Safe to repeat: with nothing left to delete every count is 0.
"""

from sqlalchemy import delete, select

from learning.models import AdaptiveExplanation, LearningEvidence, Quiz


def delete_chat_learning_data(db, *, user_id, chat_id):
    """Delete the chat's learning records in one transaction and return what was
    removed. Raises (after rolling back) if anything fails, so the caller can
    report the error and the request can simply be retried."""
    try:
        quizzes = list(db.execute(
            select(Quiz).where(Quiz.user_id == user_id, Quiz.chat_id == chat_id)
        ).scalars())
        question_count = sum(len(q.questions) for q in quizzes)
        for quiz in quizzes:
            db.delete(quiz)                       # cascade removes its questions

        explanations = db.execute(
            delete(AdaptiveExplanation).where(
                AdaptiveExplanation.user_id == user_id, AdaptiveExplanation.chat_id == chat_id)
        ).rowcount
        evidence = db.execute(
            delete(LearningEvidence).where(
                LearningEvidence.user_id == user_id, LearningEvidence.chat_id == chat_id)
        ).rowcount
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "evidence": evidence, "adaptive_explanations": explanations,
        "quizzes": len(quizzes), "quiz_questions": question_count,
    }
