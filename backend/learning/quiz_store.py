"""Server-side storage of generated quizzes.

Saving a quiz is NOT learning activity: it records nothing in
learning_evidence. Evidence is only recorded when the student submits answers.
"""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from learning.models import Quiz, QuizQuestion

# What the student may see BEFORE submitting. The correct answer, the
# explanation (it usually states the answer) and the source quote stay on the
# server until the answers are submitted.
PUBLIC_FIELDS = ("question", "type", "difficulty", "topic")


def save_generated_quiz(
    db: Session, *, user_id, chat_id, document, difficulty, question_type, questions
) -> Quiz:
    """Store a generated quiz (already validated by generate_quiz) with its
    answer key. `questions` are the dicts generate_quiz returns. Commits."""
    quiz = Quiz(
        id=uuid.uuid4().hex,
        user_id=user_id,
        chat_id=chat_id,
        document=document,
        difficulty=difficulty,
        question_type=question_type,
    )

    for position, q in enumerate(questions):
        options = q.get("options") if q["type"] == "mcq" else None
        quiz.questions.append(
            QuizQuestion(
                id=uuid.uuid4().hex,
                position=position,
                question=q["question"],
                type=q["type"],
                difficulty=q.get("difficulty"),
                topic=q.get("topic"),
                options=None if options is None else json.dumps(options),
                correct_answer=json.dumps(q["correct_answer"]),
                explanation=q.get("explanation"),
                source_chunk=q.get("source_chunk"),
            )
        )

    db.add(quiz)
    db.commit()
    db.refresh(quiz)
    return quiz


def public_questions(quiz: Quiz):
    """The quiz as the student receives it: same list-of-questions shape as
    before, plus quiz_id and question_id, and without the answer key."""
    result = []
    for q in quiz.questions:
        item = {"quiz_id": quiz.id, "question_id": q.id}
        item["question"] = q.question
        item["type"] = q.type
        item["difficulty"] = q.difficulty
        item["topic"] = q.topic
        if q.options is not None:
            item["options"] = json.loads(q.options)
        result.append(item)
    return result


def get_user_quiz(db: Session, *, quiz_id, user_id, chat_id):
    """The quiz, only if it belongs to this user and this chat. Anyone else's
    quiz looks exactly like a quiz that does not exist."""
    if not isinstance(quiz_id, str):
        return None
    return db.execute(
        select(Quiz)
        .options(selectinload(Quiz.questions))
        .where(Quiz.id == quiz_id, Quiz.user_id == user_id, Quiz.chat_id == chat_id)
    ).scalar_one_or_none()
