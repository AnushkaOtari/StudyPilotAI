from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import quiz_store
from routes.learning import check_chat_context
from schemas.quiz_schema import QuizRequest, QuizFeedbackRequest
from services.quiz_services import generate_quiz, get_quiz_feedback

router = APIRouter(prefix="/quiz", tags=["Quiz"])

@router.post("/generate")
def generate_quiz_route(
    request: QuizRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):

    # A quiz limited to one PDF must name a PDF that really is in this chat,
    # because that name is stored with the quiz as its document context.
    document = None
    if request.pdf_name:
        try:
            document = check_chat_context(
                current_user.id, request.chat_id, request.pdf_name
            )
        except HTTPException as e:
            return {"error": e.detail}

    try:
        quiz = generate_quiz(
            pdf_name=request.pdf_name,
            user_id=current_user.id,
            chat_id=request.chat_id,
            num_questions=request.num_questions,
            difficulty=request.difficulty,
            question_type=request.question_type
        )
    except Exception as e:
        print(f"Unexpected error in /quiz/generate: {e}")
        return {
            "error": "Something went wrong while generating your quiz. Please try again."
        }

    # generate_quiz returns an {"error": ...} dict when it could not make a quiz.
    if not isinstance(quiz, list):
        return quiz

    # The server keeps the answer key. The student gets the questions with a
    # quiz id and question ids, but not the correct answers or explanations;
    # those are returned by /learning/quiz/submit once they have answered.
    try:
        saved = quiz_store.save_generated_quiz(
            db,
            user_id=current_user.id,
            chat_id=request.chat_id,
            document=document,
            difficulty=request.difficulty,
            question_type=request.question_type,
            questions=quiz,
        )
        return quiz_store.public_questions(saved)
    except Exception as e:
        db.rollback()
        print(f"Could not save generated quiz: {e}")
        return {
            "error": "Something went wrong while generating your quiz. Please try again."
        }

@router.post("/feedback")
def quiz_feedback_route(request: QuizFeedbackRequest):
    try:
        feedback = get_quiz_feedback(request.results)
    except Exception as e:
        print(f"Unexpected error in /quiz/feedback: {e}")
        return {"feedback": "Great effort! Keep reviewing your study materials to strengthen your understanding."}
    return {"feedback": feedback}

