"""Shared test environment for the learning-evidence and quiz-security tests.

build_env (citation_test_support.py) gives the real app with a stand-in for the
logged-in user, the embedder and Gemini, and an EMPTY stand-in for routes.quiz.
make_env adds to that:
  * a throw-away SQLite database (the real studypilot.db is never opened),
  * the REAL routes/quiz.py router, so /quiz/generate runs for real,
  * helpers to put PDFs in a chat, store quizzes, and read the database.
"""

import importlib
import json
import os
import sys

from citation_test_support import build_env, make_pdf, real_auth_database

BACKEND = os.path.dirname(os.path.abspath(__file__))

LEARNING_MODULES = (
    "routes.learning",
    "schemas.learning_schema",
    "learning.service",
    "learning.quiz_store",
    "learning.topic_identity",
    "learning.topic_service",
    "schemas.topic_schema",
    "routes.topics",
    "learning.mastery_config",
    "learning.mastery_service",
    "schemas.mastery_schema",
    "routes.mastery",
    "learning.clock",
    "learning.progress_config",
    "learning.progress_service",
    "learning.adaptation_config",
    "learning.adaptation_service",
    "learning.adaptation_refresh",
    "learning.chat_cleanup",
    "learning.adaptation_eval",
    "learning.adaptive_explain",
    "learning.recommendation_service",
    "schemas.progress_schema",
    "schemas.adaptive_schema",
    "routes.progress",
    "routes.adaptive",
    "services.flashcard_service",
    "services.quiz_services",
    "routes.flashcard",
    "routes.quiz",
)

CELLS = [[
    "Mitochondria are organelles found in most eukaryotic cells.",
    "Mitochondria produce most of the cell's ATP through cellular respiration.",
    "Cellular respiration is the process cells use to release energy from nutrients.",
    "The nucleus stores the cell's DNA and controls gene expression.",
    "Ribosomes build proteins by reading messenger RNA instructions.",
]]


# ------------------------------------------------ question definitions

FILLER_OPTIONS = ["Nucleus", "Ribosome", "Golgi apparatus", "Lysosome"]


def mcq(question="What produces ATP?", selected="Mitochondria", correct="Mitochondria", **extra):
    return {
        "question": question, "type": "mcq", "correct_answer": correct,
        "selected_answer": selected, "topic": "Cell Biology", "difficulty": "easy", **extra,
    }


def tf(question="The nucleus stores DNA.", selected=True, correct=True, **extra):
    return {"question": question, "type": "true_false", "correct_answer": correct,
            "selected_answer": selected, "topic": "Cell Biology", **extra}


def blank(question="The ____ stores DNA.", selected="nucleus", correct="nucleus", **extra):
    return {"question": question, "type": "fill_blank", "correct_answer": correct,
            "selected_answer": selected, "topic": "Cell Biology", **extra}


def generated(definition):
    """A question the way generate_quiz returns it (with its answer key)."""
    q = {
        "question": definition["question"],
        "type": definition["type"],
        "difficulty": definition.get("difficulty"),
        "topic": definition.get("topic"),
        "correct_answer": definition["correct_answer"],
        "explanation": f"Because: {definition['correct_answer']}.",
        "source_chunk": f"Source text for {definition['question']}",
    }
    if q["type"] == "mcq":
        options = [definition["correct_answer"]]
        selected = definition.get("selected_answer")
        if isinstance(selected, str) and selected.strip() and selected.strip() not in options:
            options.append(selected.strip())
        options += [o for o in FILLER_OPTIONS if o not in options]
        q["options"] = options[:4]
    return q


# ------------------------------------------------------------ environment

def make_env(tmp_path, monkeypatch):
    for name in LEARNING_MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    e = build_env(tmp_path, monkeypatch)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_module = real_auth_database(BACKEND)
    import learning.models  # noqa: F401  (registers the tables on the shared Base)

    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False}
    )
    db_module.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app = e.app_module.app
    app.dependency_overrides[db_module.get_db] = get_db

    # The real quiz router (build_env only provides an empty stand-in).
    monkeypatch.delitem(sys.modules, "routes.quiz", raising=False)
    app.include_router(importlib.import_module("routes.quiz").router)

    def pdf(chat, filename="Notes.pdf", user_id=1):
        """A chat with one PDF in that user's own upload folder."""
        folder = tmp_path / "uploads" / f"user_{user_id}" / f"chat_{chat}"
        folder.mkdir(parents=True, exist_ok=True)
        make_pdf(folder / filename, CELLS)

    def rows(user_id=None, **filters):
        from learning import service

        db = Session()
        try:
            if user_id is None:
                from learning.models import LearningEvidence

                return db.query(LearningEvidence).order_by(LearningEvidence.id).all()
            return service.list_evidence(db, user_id=user_id, **filters)
        finally:
            db.close()

    stored = {}

    def store_quiz(definitions, chat="c1", user_id=1, document=None):
        """Save a quiz straight into the database, as /quiz/generate would.
        Returns (quiz_id, [question_id, ...]). Same arguments -> same quiz."""
        from learning import quiz_store

        key = (user_id, chat, document, json.dumps(
            [{k: v for k, v in d.items() if k != "selected_answer"} for d in definitions],
            sort_keys=True,
        ))
        if key not in stored:
            db = Session()
            try:
                quiz = quiz_store.save_generated_quiz(
                    db, user_id=user_id, chat_id=chat, document=document,
                    difficulty="mixed", question_type="mixed",
                    questions=[generated(d) for d in definitions],
                )
                stored[key] = (quiz.id, [q.id for q in quiz.questions])
            finally:
                db.close()
        return stored[key]

    def submit(answers, chat="c1", attempt="a1", user_id=1, document=None, **body):
        """Store a quiz made of these question definitions (reused if it was
        stored before) and submit the selected answers by question id."""
        quiz_id, question_ids = store_quiz(answers, chat=chat, user_id=user_id, document=document)
        e.login(user_id)
        payload = {
            "chat_id": chat,
            "quiz_id": quiz_id,
            "attempt_id": attempt,
            "answers": [
                {"question_id": qid, "selected_answer": a.get("selected_answer")}
                for qid, a in zip(question_ids, answers)
            ],
            **body,
        }
        if document is not None:
            payload["document"] = document
        return e.client.post("/learning/quiz/submit", json=payload)

    e.pdf, e.rows, e.Session, e.engine = pdf, rows, Session, engine
    e.db_module, e.store_quiz, e.submit = db_module, store_quiz, submit
    return e
