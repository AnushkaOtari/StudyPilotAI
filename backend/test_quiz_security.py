"""Phase 1.1: the backend is the source of truth for quiz answers.

Real code under test: routes/quiz.py (/quiz/generate), routes/learning.py
(/learning/quiz/submit), learning/{models,quiz_store,service}.py and
schemas/learning_schema.py. Faked: the logged-in user, the embedder and Gemini.
The database is a throw-away SQLite file.

    python -m pytest test_quiz_security.py -v
"""

import json
import os
import shutil
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from citation_test_support import GEMINI  # noqa: E402
from learning_test_support import CELLS, blank, make_env, mcq, tf  # noqa: E402

BACKEND = os.path.dirname(os.path.abspath(__file__))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


GENERATED = [
    {
        "question": "What produces ATP?", "type": "mcq", "difficulty": "easy", "topic": "Cell Biology",
        "options": ["Mitochondria", "Nucleus", "Ribosome", "Golgi apparatus"],
        "correct_answer": "Mitochondria",
        "explanation": "Mitochondria make most of the cell's ATP.",
        "source_chunk": "Mitochondria produce most of the cell's ATP",
    },
    {
        "question": "The nucleus stores DNA.", "type": "true_false", "difficulty": "medium",
        "topic": "Cell Biology", "correct_answer": True,
        "explanation": "DNA is kept in the nucleus.", "source_chunk": "The nucleus stores the cell's DNA",
    },
    {
        "question": "Ribosomes build ____.", "type": "fill_blank", "difficulty": "hard",
        "topic": "Protein Synthesis", "correct_answer": "proteins",
        "explanation": "Ribosomes read mRNA to build proteins.", "source_chunk": "Ribosomes build proteins",
    },
]


def generate(env, user_id=1, chat="c1", **body):
    env.login(user_id)
    return env.client.post("/quiz/generate", json={"chat_id": chat, "num_questions": 3, **body})


def stored_quizzes(env):
    from learning.models import Quiz

    db = env.Session()
    try:
        return db.query(Quiz).order_by(Quiz.created_at).all(), db
    finally:
        pass


def send(env, quiz_id, answers, chat="c1", attempt="a1", user_id=1, **body):
    env.login(user_id)
    return env.client.post("/learning/quiz/submit", json={
        "chat_id": chat, "quiz_id": quiz_id, "attempt_id": attempt, "answers": answers, **body,
    })


def pick(question_id, selected):
    return {"question_id": question_id, "selected_answer": selected}


@pytest.fixture()
def generated(env):
    """A quiz made through the real /quiz/generate route."""
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: json.dumps(GENERATED)
    r = generate(env)
    assert r.status_code == 200, r.text
    questions = r.json()
    return env, questions[0]["quiz_id"], questions, r


# ------------------------------------------------- 1. generation stores it

def test_generation_stores_the_questions_and_correct_answers_on_the_server(generated):
    env, quiz_id, questions, _ = generated
    from learning.models import Quiz, QuizQuestion

    db = env.Session()
    quiz = db.get(Quiz, quiz_id)
    assert (quiz.user_id, quiz.chat_id, quiz.document) == (1, "c1", None)
    stored = db.query(QuizQuestion).filter_by(quiz_id=quiz_id).order_by(QuizQuestion.position).all()

    assert len(stored) == 3
    assert [q.id for q in stored] == [q["question_id"] for q in questions]
    assert [json.loads(q.correct_answer) for q in stored] == ["Mitochondria", True, "proteins"]
    assert [q.type for q in stored] == ["mcq", "true_false", "fill_blank"]
    assert [q.difficulty for q in stored] == ["easy", "medium", "hard"]
    assert [q.topic for q in stored] == ["Cell Biology", "Cell Biology", "Protein Synthesis"]
    assert stored[0].question == "What produces ATP?"
    # generate_quiz shuffles the options; the stored order is the one the student was shown
    assert sorted(json.loads(stored[0].options)) == sorted(GENERATED[0]["options"])
    assert json.loads(stored[0].options) == questions[0]["options"]
    assert stored[1].explanation == "DNA is kept in the nucleus."
    assert stored[2].source_chunk == "Ribosomes build proteins"
    db.close()


def test_every_generated_quiz_and_question_gets_its_own_id(env):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: json.dumps(GENERATED)

    first, second = generate(env).json(), generate(env).json()

    ids = {q["quiz_id"] for q in first} | {q["quiz_id"] for q in second}
    assert len(ids) == 2
    assert len({q["question_id"] for q in first + second}) == 6
    assert len({q["quiz_id"] for q in first}) == 1


def test_a_quiz_limited_to_a_pdf_remembers_that_document(env):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: json.dumps(GENERATED)

    r = generate(env, pdf_name="Cells.pdf")

    assert r.status_code == 200 and isinstance(r.json(), list), r.text
    from learning.models import Quiz

    db = env.Session()
    assert db.get(Quiz, r.json()[0]["quiz_id"]).document == "Cells.pdf"
    db.close()


@pytest.mark.parametrize("pdf_name", ["Missing.pdf", "../Cells.pdf", "Cells"])
def test_a_quiz_cannot_be_tied_to_a_pdf_that_is_not_in_the_chat(env, pdf_name):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: json.dumps(GENERATED)

    r = generate(env, pdf_name=pdf_name)

    assert "error" in r.json()
    from learning.models import Quiz

    db = env.Session()
    assert db.query(Quiz).count() == 0
    db.close()


def test_a_failed_generation_stores_no_quiz(env):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: "this is not json"

    r = generate(env)

    assert "error" in r.json() if isinstance(r.json(), dict) else False
    from learning.models import Quiz, QuizQuestion

    db = env.Session()
    assert (db.query(Quiz).count(), db.query(QuizQuestion).count()) == (0, 0)
    db.close()


def test_generating_a_quiz_records_no_learning_evidence(generated):
    env = generated[0]
    assert env.rows() == []


# --------------------------------------- 2. the response has no answer key

def test_the_generate_response_does_not_expose_correct_answers(generated):
    _, _, questions, response = generated

    assert len(questions) == 3
    for q in questions:
        assert not {"correct_answer", "explanation", "source_chunk", "is_correct"} & set(q)
        assert q["quiz_id"] and q["question_id"]
    # Nothing of the answer key anywhere in the raw response either.
    assert "proteins" not in response.text.replace("Ribosomes build ____.", "")
    assert "kept in the nucleus" not in response.text


def test_the_generate_response_keeps_the_fields_the_quiz_page_needs(generated):
    _, _, questions, _ = generated

    assert [q["question"] for q in questions] == [g["question"] for g in GENERATED]
    assert [q["type"] for q in questions] == ["mcq", "true_false", "fill_blank"]
    assert [q["difficulty"] for q in questions] == ["easy", "medium", "hard"]
    assert [q["topic"] for q in questions] == ["Cell Biology", "Cell Biology", "Protein Synthesis"]
    assert sorted(questions[0]["options"]) == sorted(GENERATED[0]["options"])
    assert "options" not in questions[1]


# ------------------------------------ 3 + 4. correct and incorrect answers

def test_a_correct_answer_is_graded_correct_by_the_server(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[0]["question_id"], "Mitochondria"),
                            pick(qs[1]["question_id"], True),
                            pick(qs[2]["question_id"], "Proteins ")])

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["quiz_id"] == quiz_id
    assert [x["outcome"] for x in body["results"]] == ["correct"] * 3
    assert [x["score"] for x in body["results"]] == [1.0] * 3
    assert [row.outcome for row in env.rows(1)] == ["correct"] * 3


def test_an_incorrect_answer_is_graded_incorrect_by_the_server(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[0]["question_id"], "Nucleus"),
                            pick(qs[1]["question_id"], False),
                            pick(qs[2]["question_id"], "lipids")])

    assert [x["outcome"] for x in r.json()["results"]] == ["incorrect"] * 3
    assert [x["score"] for x in r.json()["results"]] == [0.0] * 3
    rows = env.rows(1)
    assert [row.outcome for row in rows] == ["incorrect"] * 3
    # the stored correct answer is the server's, not anything the client said
    assert [row.correct_answer for row in rows] == ["Mitochondria", "True", "proteins"]


def test_the_verified_result_reveals_the_answer_and_explanation_after_submitting(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[0]["question_id"], "Nucleus")])

    [item] = r.json()["results"]
    assert item["question_id"] == qs[0]["question_id"]
    assert item["selected_answer"] == "Nucleus"
    assert item["correct_answer"] == "Mitochondria"
    assert item["explanation"] == "Mitochondria make most of the cell's ATP."
    assert item["source_chunk"] == "Mitochondria produce most of the cell's ATP"
    assert item["recorded"] is True


def test_a_true_false_answer_keeps_its_boolean_type_in_the_result(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[1]["question_id"], False)])

    assert r.json()["results"][0]["correct_answer"] is True


def test_the_recorded_evidence_comes_from_the_stored_question(generated):
    env, quiz_id, qs, _ = generated

    send(env, quiz_id, [pick(qs[2]["question_id"], "proteins")])

    [row] = env.rows(1)
    assert (row.question, row.topic, row.difficulty) == ("Ribosomes build ____.", "Protein Synthesis", "hard")
    assert (row.chat_id, row.document, row.item_key) == ("c1", None, qs[2]["question_id"])


def test_a_choice_that_is_not_one_of_the_options_is_rejected(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[0]["question_id"], "Something invented")])

    assert r.status_code == 422
    assert env.rows() == []


# ------------------------------------------ 5 + 6. tampering cannot help

@pytest.mark.parametrize("field, value", [
    ("correct_answer", "Nucleus"),
    ("correct_answer", True),
    ("is_correct", True),
    ("is_correct", False),
    ("score", 1.0),
    ("outcome", "correct"),
    ("type", "fill_blank"),
    ("question", "A different question?"),
    ("topic", "Forged topic"),
    ("user_id", 2),
])
def test_a_client_supplied_answer_key_or_verdict_is_rejected_and_stores_nothing(generated, field, value):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [{**pick(qs[0]["question_id"], "Nucleus"), field: value}])

    assert r.status_code == 422, r.text
    assert env.rows() == []


@pytest.mark.parametrize("field, value", [
    ("correct_answer", "Nucleus"),
    ("is_correct", True),
    ("user_id", 2),
])
def test_tampering_at_the_top_level_of_the_request_is_rejected_too(generated, field, value):
    env, quiz_id, qs, _ = generated

    env.login(1)
    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1", field: value,
        "answers": [pick(qs[0]["question_id"], "Nucleus")],
    })

    assert r.status_code == 422
    assert env.rows() == []


def test_a_forged_correct_answer_cannot_turn_a_wrong_answer_into_a_correct_one(generated):
    """The tamper is refused outright; resubmitting honestly is graded by the server."""
    env, quiz_id, qs, _ = generated
    q = qs[0]["question_id"]

    forged = send(env, quiz_id, [{**pick(q, "Nucleus"), "correct_answer": "Nucleus", "is_correct": True}])
    honest = send(env, quiz_id, [pick(q, "Nucleus")])

    assert forged.status_code == 422
    assert honest.json()["results"][0]["outcome"] == "incorrect"
    assert [row.outcome for row in env.rows(1)] == ["incorrect"]


def test_a_forged_is_correct_cannot_turn_a_right_answer_into_a_wrong_one(generated):
    env, quiz_id, qs, _ = generated

    forged = send(env, quiz_id, [{**pick(qs[0]["question_id"], "Mitochondria"), "is_correct": False}])
    honest = send(env, quiz_id, [pick(qs[0]["question_id"], "Mitochondria")])

    assert forged.status_code == 422
    assert honest.json()["results"][0]["outcome"] == "correct"


def test_the_old_client_graded_payload_is_refused_and_not_used_as_a_fallback(env):
    """The Phase 1 payload carried the question, type and correct answer. It must
    not be accepted, whether or not a quiz exists."""
    env.pdf("c1")
    env.login(1)

    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "attempt_id": "a1",
        "answers": [mcq(selected="Nucleus", correct="Nucleus")],
    })

    assert r.status_code == 422
    assert env.rows() == []


# ------------------------------------------------------- 7. other users

def test_a_user_cannot_submit_answers_for_another_users_quiz(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)
    quiz_id, [q1] = env.store_quiz([mcq()], chat="c1", user_id=1)

    # user 2 has a chat with the very same id, so only the quiz owner check can stop them
    r = send(env, quiz_id, [pick(q1, "Mitochondria")], chat="c1", user_id=2)

    assert r.status_code == 404
    assert r.json()["detail"] == "Quiz not found."
    assert env.rows() == []


def test_another_users_quiz_looks_the_same_as_one_that_does_not_exist(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)
    quiz_id, [q1] = env.store_quiz([mcq()], user_id=1)

    other = send(env, quiz_id, [pick(q1, "Mitochondria")], user_id=2)
    missing = send(env, "f" * 32, [pick(q1, "Mitochondria")], user_id=2)

    assert (other.status_code, other.json()) == (missing.status_code, missing.json())


def test_the_owner_can_still_submit_after_someone_else_tried(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)
    quiz_id, [q1] = env.store_quiz([mcq()], user_id=1)
    send(env, quiz_id, [pick(q1, "Nucleus")], user_id=2)

    r = send(env, quiz_id, [pick(q1, "Mitochondria")], user_id=1)

    assert r.status_code == 200
    assert [(x.user_id, x.outcome) for x in env.rows()] == [(1, "correct")]


def test_a_quiz_is_not_usable_from_another_chat(env):
    env.pdf("c1")
    env.pdf("c2")
    quiz_id, [q1] = env.store_quiz([mcq()], chat="c1")

    r = send(env, quiz_id, [pick(q1, "Mitochondria")], chat="c2")

    assert r.status_code == 404
    assert env.rows() == []


def test_a_quiz_for_one_document_is_not_usable_with_another(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c1", "B.pdf")
    quiz_id, [q1] = env.store_quiz([mcq()], document="A.pdf")

    wrong = send(env, quiz_id, [pick(q1, "Mitochondria")], document="B.pdf")
    right = send(env, quiz_id, [pick(q1, "Mitochondria")], document="A.pdf")
    omitted = send(env, quiz_id, [pick(q1, "Mitochondria")], attempt="a2")

    assert wrong.status_code == 404
    assert right.status_code == 200 and omitted.status_code == 200
    assert {x.document for x in env.rows(1)} == {"A.pdf"}   # the quiz's document, always


def test_a_users_quiz_ids_cannot_be_guessed_from_another_account(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)
    ids = [env.store_quiz([mcq(f"Q{i}")], user_id=1)[0] for i in range(3)]

    assert len(set(ids)) == 3
    assert all(len(i) == 32 and int(i, 16) >= 0 for i in ids)   # random uuid4 hex, not a counter


# --------------------------------------------- 8. wrong quiz for a question

def test_a_question_cannot_be_submitted_under_the_wrong_quiz_id(env):
    env.pdf("c1")
    quiz_a, [qa] = env.store_quiz([mcq("Question of quiz A")])
    quiz_b, [qb] = env.store_quiz([mcq("Question of quiz B")])

    r = send(env, quiz_b, [pick(qa, "Mitochondria")])

    assert r.status_code == 422
    assert "does not belong to this quiz" in r.json()["detail"]
    assert env.rows() == []
    # the right pairing works
    assert send(env, quiz_b, [pick(qb, "Mitochondria")]).status_code == 200


def test_another_users_question_id_cannot_be_smuggled_into_my_quiz(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)
    _, [theirs] = env.store_quiz([mcq("Their question")], user_id=2)
    mine, [my_q] = env.store_quiz([mcq("My question")], user_id=1)

    r = send(env, mine, [pick(my_q, "Mitochondria"), pick(theirs, "Mitochondria")])

    assert r.status_code == 422
    assert env.rows() == []   # all or nothing


def test_an_unknown_question_id_is_rejected_the_same_way(env):
    env.pdf("c1")
    quiz_id, [q1] = env.store_quiz([mcq()])

    unknown = send(env, quiz_id, [pick("0" * 32, "Mitochondria")])

    assert unknown.status_code == 422
    assert "does not belong to this quiz" in unknown.json()["detail"]


def test_one_bad_question_rejects_the_whole_attempt(env):
    env.pdf("c1")
    quiz_id, [q1, q2] = env.store_quiz([mcq("Q1"), mcq("Q2")])

    r = send(env, quiz_id, [pick(q1, "Mitochondria"), pick("nope", "x"), pick(q2, "Mitochondria")])

    assert r.status_code == 422 and "Answer 2" in r.json()["detail"]
    assert env.rows() == []


# ------------------------------------------------------ 9. duplicates

def test_resubmitting_an_attempt_is_not_counted_twice(generated):
    env, quiz_id, qs, _ = generated
    answers = [pick(qs[0]["question_id"], "Nucleus"), pick(qs[1]["question_id"], True)]
    send(env, quiz_id, answers)

    r = send(env, quiz_id, answers)

    assert (r.json()["recorded"], r.json()["duplicates"]) == (0, 2)
    assert len(env.rows(1)) == 2


def test_a_resend_cannot_overwrite_the_first_verified_result(generated):
    env, quiz_id, qs, _ = generated
    q = qs[0]["question_id"]
    send(env, quiz_id, [pick(q, "Nucleus")])

    r = send(env, quiz_id, [pick(q, "Mitochondria")])

    assert r.json()["duplicates"] == 1
    assert [x.outcome for x in env.rows(1)] == ["incorrect"]
    assert env.rows(1)[0].selected_answer == "Nucleus"


def test_a_new_attempt_at_the_same_quiz_is_recorded_separately(generated):
    env, quiz_id, qs, _ = generated
    q = qs[0]["question_id"]
    send(env, quiz_id, [pick(q, "Nucleus")], attempt="first")

    r = send(env, quiz_id, [pick(q, "Mitochondria")], attempt="retry")

    assert (r.json()["recorded"], r.json()["duplicates"]) == (1, 0)
    assert [(x.session_id, x.outcome) for x in env.rows(1)] == [("first", "incorrect"), ("retry", "correct")]


def test_the_database_refuses_a_duplicate_even_without_the_service(generated):
    from sqlalchemy.exc import IntegrityError

    from learning.models import LearningEvidence

    env, quiz_id, qs, _ = generated
    send(env, quiz_id, [pick(qs[0]["question_id"], "Mitochondria")])
    db = env.Session()
    db.add(LearningEvidence(
        user_id=1, chat_id="c1", source="quiz", evidence_type="quiz_answer",
        session_id="a1", item_key=qs[0]["question_id"], outcome="incorrect", score=0.0,
    ))
    with pytest.raises(IntegrityError):
        db.commit()
    db.close()


# ----------------------------------------------------- 10. skipped

def test_skipped_questions_are_recorded_but_not_scored(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [pick(qs[0]["question_id"], None),
                            pick(qs[1]["question_id"], None),
                            pick(qs[2]["question_id"], "   ")])

    assert [x["outcome"] for x in r.json()["results"]] == ["skipped"] * 3
    assert [x["score"] for x in r.json()["results"]] == [None] * 3
    assert [row.score for row in env.rows(1)] == [None] * 3
    # the verified answer is still shown so the student can learn from it
    assert r.json()["results"][0]["correct_answer"] == "Mitochondria"


def test_an_omitted_selected_answer_is_skipped(generated):
    env, quiz_id, qs, _ = generated
    env.login(1)

    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1",
        "answers": [{"question_id": qs[0]["question_id"]}],
    })

    assert r.json()["results"][0]["outcome"] == "skipped"


def test_a_skipped_question_does_not_block_answering_it_in_a_later_attempt(generated):
    env, quiz_id, qs, _ = generated
    send(env, quiz_id, [pick(qs[0]["question_id"], None)], attempt="first")

    r = send(env, quiz_id, [pick(qs[0]["question_id"], "Mitochondria")], attempt="second")

    assert r.json()["results"][0]["outcome"] == "correct"


# ------------------------------------------------------ the whole round trip

def test_a_student_can_generate_answer_and_review_a_quiz(generated):
    env, quiz_id, qs, _ = generated

    r = send(env, quiz_id, [
        pick(qs[0]["question_id"], "Mitochondria"),
        pick(qs[1]["question_id"], False),
        pick(qs[2]["question_id"], None),
    ])

    assert r.status_code == 200
    assert [x["outcome"] for x in r.json()["results"]] == ["correct", "incorrect", "skipped"]
    assert [x["question_id"] for x in r.json()["results"]] == [q["question_id"] for q in qs]
    assert (r.json()["recorded"], r.json()["duplicates"]) == (3, 0)


def test_submitting_needs_a_login(generated):
    env, quiz_id, qs, _ = generated
    env.login(None)

    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1",
        "answers": [pick(qs[0]["question_id"], "Mitochondria")],
    })

    assert r.status_code == 401
    assert env.rows() == []


def test_generating_needs_a_login(env):
    env.upload("c1", "Cells.pdf", CELLS)
    env.login(None)

    r = env.client.post("/quiz/generate", json={"chat_id": "c1", "num_questions": 3})

    assert r.status_code == 401


# ---------------------------------------------------- database / existing data

def test_the_quiz_tables_are_added_to_an_existing_database_without_touching_it(env, tmp_path, monkeypatch):
    """Start-up only creates what is missing. Uses a COPY of the real studypilot.db
    when it is present, otherwise a small database with the same users table."""
    path = tmp_path / "existing.db"
    real = os.path.join(BACKEND, "studypilot.db")
    if os.path.exists(real):
        shutil.copyfile(real, path)
    else:
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, hashed_password TEXT, created_at TEXT)")
        old.execute("INSERT INTO users VALUES (1, 'Anushka', 'a@example.com', 'x', '2026-01-01')")
        old.commit()
        old.close()

    before = sqlite3.connect(path)
    users_before = before.execute("SELECT * FROM users ORDER BY id").fetchall()
    schema_before = before.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()
    before.close()

    monkeypatch.setattr(env.db_module, "DATABASE_URL", f"sqlite:///{path}")
    for _ in range(2):   # a second start-up must change nothing
        env.db_module.get_engine.__wrapped__().dispose()

    after = sqlite3.connect(path)
    tables = {r[0] for r in after.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    quiz_cols = {r[1] for r in after.execute("PRAGMA table_info(quizzes)")}
    question_cols = {r[1] for r in after.execute("PRAGMA table_info(quiz_questions)")}
    indexes = {r[1] for r in after.execute("PRAGMA index_list(quizzes)")} | \
              {r[1] for r in after.execute("PRAGMA index_list(quiz_questions)")}
    foreign_keys = [(r[2], r[3], r[4]) for r in after.execute("PRAGMA foreign_key_list(quiz_questions)")]
    users_after = after.execute("SELECT * FROM users ORDER BY id").fetchall()
    schema_after = after.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()
    after.close()

    assert {"quizzes", "quiz_questions", "learning_evidence"} <= tables
    assert users_after == users_before and schema_after == schema_before
    assert {"id", "user_id", "chat_id", "document", "difficulty", "question_type", "created_at"} <= quiz_cols
    assert {"id", "quiz_id", "position", "question", "type", "difficulty", "topic", "options",
            "correct_answer", "explanation", "source_chunk"} <= question_cols
    assert {"ix_quizzes_scope", "ix_quizzes_user_id", "ix_quiz_questions_quiz_id"} <= indexes
    assert ("quizzes", "quiz_id", "id") in foreign_keys


def test_the_real_database_file_is_never_opened_by_the_tests(env):
    real = os.path.join(BACKEND, "studypilot.db")
    if not os.path.exists(real):
        pytest.skip("no studypilot.db next to the tests")
    before = os.stat(real).st_mtime_ns

    env.pdf("c1")
    env.submit([mcq()])

    assert os.stat(real).st_mtime_ns == before


def test_a_question_position_is_unique_within_its_quiz(env):
    from sqlalchemy.exc import IntegrityError

    from learning.models import QuizQuestion

    quiz_id, _ = env.store_quiz([mcq()])
    db = env.Session()
    db.add(QuizQuestion(id="x" * 32, quiz_id=quiz_id, position=0, question="Dup", type="mcq",
                        correct_answer='"a"'))
    with pytest.raises(IntegrityError):
        db.commit()
    db.close()


def test_deleting_a_quiz_removes_its_questions_but_not_the_evidence(env):
    from learning.models import Quiz, QuizQuestion

    env.pdf("c1")
    env.submit([mcq("Q1"), mcq("Q2")])
    quiz_id = env.store_quiz([mcq("Q1"), mcq("Q2")])[0]

    db = env.Session()
    db.delete(db.get(Quiz, quiz_id))
    db.commit()

    assert db.query(QuizQuestion).filter_by(quiz_id=quiz_id).count() == 0
    assert len(env.rows(1)) == 2
    db.close()


def test_the_new_routes_are_part_of_the_app(env):
    paths = set(env.app_module.app.openapi()["paths"])

    assert {"/quiz/generate", "/quiz/feedback", "/learning/quiz/submit"} <= paths
