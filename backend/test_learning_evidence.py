"""Tests for Phase 1 of Adaptive Learning: the Performance Analyzer.

Phase 1.1 made quiz grading server-side, so the quiz tests here submit by
quiz id / question id against a quiz stored in the database. The security
guarantees themselves are in test_quiz_security.py.

Real code under test: learning/{models,service,quiz_store}.py, routes/learning.py,
routes/quiz.py, schemas/learning_schema.py, the router wiring in app.py and the
table creation in auth/database.py. The upload folders are the real ones (the
same check the Knowledge Graph routes use for chat ownership).
Faked (see citation_test_support.py): the logged-in user, the embedder and
Gemini. The database is a throw-away SQLite file in the test's temp folder:
the real studypilot.db is never opened.

    python -m pytest test_learning_evidence.py -v
"""

import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from citation_test_support import GEMINI  # noqa: E402
from learning_test_support import CELLS, blank, make_env, mcq, tf  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


def submit(env, answers, **kwargs):
    """Store a quiz made of `answers` and submit the selected answers to it."""
    return env.submit(answers, **kwargs)


def review(env, reviews, chat="c1", session="s1", user_id=1, **body):
    env.login(user_id)
    return env.client.post(
        "/learning/flashcards/review",
        json={"chat_id": chat, "session_id": session, "reviews": reviews, **body},
    )


def check(env, result="understood", chat="c1", check_id="k1", user_id=1, **body):
    env.login(user_id)
    return env.client.post(
        "/learning/understanding-check",
        json={"chat_id": chat, "check_id": check_id, "result": result, **body},
    )


def signal(env, chat="c1", signal_id="g1", user_id=1, **body):
    env.login(user_id)
    return env.client.post(
        "/learning/signals",
        json={"chat_id": chat, "signal_id": signal_id, "signal": "simplify_request", **body},
    )


# ------------------------------------------------------------ quiz: outcomes

def test_correct_answer_is_recorded_with_its_full_context(env):
    env.pdf("c1", "Notes.pdf")

    r = submit(env, [mcq()], document="Notes.pdf")

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["session_id"], body["recorded"], body["duplicates"]) == ("a1", 1, 0)
    assert body["results"][0]["outcome"] == "correct"
    assert body["results"][0]["score"] == 1.0

    [row] = env.rows(1)
    assert row.user_id == 1
    assert row.chat_id == "c1"
    assert row.document == "Notes.pdf"
    assert (row.source, row.evidence_type) == ("quiz", "quiz_answer")
    assert row.session_id == "a1"
    assert row.item_key == body["results"][0]["question_id"]
    assert row.topic == "Cell Biology"
    assert row.question == "What produces ATP?"
    assert row.selected_answer == "Mitochondria"
    assert row.correct_answer == "Mitochondria"
    assert row.difficulty == "easy"
    assert (row.outcome, row.score) == ("correct", 1.0)
    assert row.created_at is not None


def test_incorrect_answer_is_recorded_as_incorrect(env):
    env.pdf("c1")

    r = submit(env, [mcq(selected="Nucleus")])

    assert r.json()["results"][0]["outcome"] == "incorrect"
    [row] = env.rows(1)
    assert (row.outcome, row.score) == ("incorrect", 0.0)
    assert row.selected_answer == "Nucleus"
    assert row.correct_answer == "Mitochondria"


def test_grading_matches_the_quiz_page(env):
    env.pdf("c1")
    answers = [
        mcq("Q1", selected="  mitochondria ", correct="Mitochondria"),      # trim + case
        tf("Q2", selected=True, correct=True),
        tf("Q3", selected=False, correct=True),
        tf("Q4", selected="false", correct=False),                          # text booleans
        blank("Q5", selected="  NUCLEUS", correct="nucleus"),
        blank("Q6", selected="nuclei", correct="nucleus"),                  # exact match only
    ]

    r = submit(env, answers)

    assert r.status_code == 200, r.text
    assert [x["outcome"] for x in r.json()["results"]] == [
        "correct", "correct", "incorrect", "correct", "correct", "incorrect",
    ]


def test_an_unanswered_question_is_skipped_and_not_scored(env):
    env.pdf("c1")

    r = submit(env, [mcq(selected=None), blank("Q2", selected="   ")])

    assert [x["outcome"] for x in r.json()["results"]] == ["skipped", "skipped"]
    assert all(x["score"] is None for x in r.json()["results"])
    assert all(row.score is None for row in env.rows(1))


def test_missing_or_generic_topics_are_not_invented(env):
    env.pdf("c1")
    answers = [
        mcq("Q1", topic="  Cell   Biology "),
        mcq("Q2", topic="General"),
        mcq("Q3", topic=""),
        mcq("Q4", topic=None),
        {k: v for k, v in mcq("Q5").items() if k != "topic"},
    ]

    submit(env, answers)

    assert [row.topic for row in env.rows(1)] == ["Cell Biology", None, None, None, None]


def test_only_known_difficulties_are_kept(env):
    env.pdf("c1")

    submit(env, [mcq("Q1", difficulty="HARD"), mcq("Q2", difficulty="impossible"), mcq("Q3", difficulty=None)])

    assert [row.difficulty for row in env.rows(1)] == ["hard", None, None]


def test_all_documents_is_stored_without_a_document(env):
    env.pdf("c1")

    submit(env, [mcq()])  # a quiz over all documents

    assert env.rows(1)[0].document is None


# ------------------------------------------------- quiz: attempts, duplicates

def test_a_second_attempt_is_counted_separately(env):
    env.pdf("c1")

    submit(env, [mcq(selected="Nucleus")], attempt="first")
    r = submit(env, [mcq(selected="Mitochondria")], attempt="second")

    assert (r.json()["recorded"], r.json()["duplicates"]) == (1, 0)
    rows = env.rows(1)
    assert [(x.session_id, x.outcome) for x in rows] == [("first", "incorrect"), ("second", "correct")]


def test_resending_the_same_attempt_is_not_counted_twice(env):
    env.pdf("c1")
    answers = [mcq("Q1"), mcq("Q2"), tf("Q3")]
    submit(env, answers)

    r = submit(env, answers)

    assert r.status_code == 200
    assert (r.json()["recorded"], r.json()["duplicates"]) == (0, 3)
    assert all(x["recorded"] is False for x in r.json()["results"])
    assert len(env.rows(1)) == 3


def test_the_first_answer_stands_if_a_resend_differs(env):
    env.pdf("c1")
    submit(env, [mcq(selected="Nucleus")])

    r = submit(env, [mcq(selected="Mitochondria")])

    assert r.json()["duplicates"] == 1
    assert r.json()["results"][0]["outcome"] == "incorrect"  # what is stored, not what was resent
    assert [x.outcome for x in env.rows(1)] == ["incorrect"]


def test_only_the_new_questions_of_a_partly_repeated_attempt_are_recorded(env):
    env.pdf("c1")
    quiz_id, [q1, q2] = env.store_quiz([mcq("Q1"), mcq("Q2")])
    env.login(1)

    def send(*ids):
        return env.client.post("/learning/quiz/submit", json={
            "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1",
            "answers": [{"question_id": i, "selected_answer": "Mitochondria"} for i in ids],
        })

    send(q1)
    r = send(q1, q2)

    assert (r.json()["recorded"], r.json()["duplicates"]) == (1, 1)
    assert len(env.rows(1)) == 2


def test_the_same_question_twice_in_one_request_counts_once(env):
    env.pdf("c1")
    quiz_id, [q1] = env.store_quiz([mcq("Same question?")])
    env.login(1)

    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1",
        "answers": [{"question_id": q1, "selected_answer": "Mitochondria"},
                    {"question_id": q1, "selected_answer": "Nucleus"}],
    })

    assert (r.json()["recorded"], r.json()["duplicates"]) == (1, 1)
    assert [x.outcome for x in env.rows(1)] == ["correct"]   # the first answer stands


def test_a_lost_race_is_treated_as_a_duplicate(env):
    """Two identical requests at once: the database constraint decides."""
    from learning import service

    env.pdf("c1")
    submit(env, [mcq()])
    [existing] = env.rows(1)
    db = env.Session()
    real_execute = db.execute
    calls = {"n": 0}

    class Nothing:
        def scalar_one_or_none(self):
            return None

    def blind_first_lookup(*args, **kwargs):
        calls["n"] += 1
        return Nothing() if calls["n"] == 1 else real_execute(*args, **kwargs)

    db.execute = blind_first_lookup
    try:
        row, created = service.record_evidence(
            db, user_id=1, chat_id="c1", document=None, source="quiz",
            evidence_type="quiz_answer", session_id="a1",
            item_key=existing.item_key,
            outcome="correct", score=1.0,
        )
    finally:
        db.close()

    assert created is False
    assert row.outcome == "correct"
    assert len(env.rows(1)) == 1


def test_generating_a_quiz_records_no_learning_evidence(env):
    env.upload("c1", "Cells.pdf", CELLS)
    quiz = [{
        "question": "What produces ATP?", "type": "mcq", "difficulty": "easy", "topic": "Cells",
        "options": ["Mitochondria", "Nucleus", "Ribosome", "Golgi"], "correct_answer": "Mitochondria",
        "explanation": "Mitochondria make ATP.", "source_chunk": "Mitochondria produce most of the cell's ATP",
    }]
    GEMINI.responder = lambda prompt: json.dumps(quiz)
    env.login(1)

    r = env.client.post("/quiz/generate", json={"chat_id": "c1", "num_questions": 1})

    assert r.status_code == 200, r.text
    assert r.json()[0]["question"] == "What produces ATP?"
    assert env.rows() == []


# ------------------------------------------------------------ quiz: bad input

def test_a_bad_answer_stores_nothing_from_the_whole_attempt(env):
    env.pdf("c1")

    r = submit(env, [mcq("Good question"), tf("Bad question", selected="maybe", correct=True)])

    assert r.status_code == 422
    assert "Answer 2" in r.json()["detail"]
    assert env.rows() == []


@pytest.mark.parametrize("body", [
    {"answers": []},                                                    # nothing to record
    {"answers": [{"question_id": "q", "selected_answer": "x"}] * 101},  # too many
    {"answers": [{"selected_answer": "x"}]},                            # no question id
    {"answers": [{"question_id": "", "selected_answer": "x"}]},
    {"answers": [{"question_id": "q", "selected_answer": ["x"]}]},      # not a text/boolean answer
    {"attempt_id": ""},
    {"attempt_id": "has spaces"},
    {"attempt_id": "../../etc"},
    {"attempt_id": "x" * 65},
    {"quiz_id": ""},
    {"quiz_id": "x" * 65},
])
def test_invalid_quiz_submissions_are_rejected(env, body):
    env.pdf("c1")
    quiz_id, [q1] = env.store_quiz([mcq()])
    env.login(1)
    payload = {"chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1",
               "answers": [{"question_id": q1, "selected_answer": "Mitochondria"}], **body}

    r = env.client.post("/learning/quiz/submit", json=payload)

    assert r.status_code == 422, r.text
    assert env.rows() == []


def test_a_missing_chat_id_quiz_id_or_body_is_rejected(env):
    env.login(1)
    answers = [{"question_id": "q", "selected_answer": "x"}]

    assert env.client.post("/learning/quiz/submit", json={"quiz_id": "q", "attempt_id": "a1", "answers": answers}).status_code == 422
    assert env.client.post("/learning/quiz/submit", json={"chat_id": "c1", "attempt_id": "a1", "answers": answers}).status_code == 422
    assert env.client.post("/learning/quiz/submit", json={}).status_code == 422
    assert env.client.post("/learning/quiz/submit").status_code == 422

# ---------------------------------------------------------------- flashcards

def test_flashcard_recall_outcomes_are_recorded(env):
    env.pdf("c1")

    r = review(env, [
        {"question": "What do mitochondria make?", "recall": "remembered"},
        {"question": "Where is DNA stored?", "recall": "partial"},
        {"question": "What do ribosomes build?", "recall": "forgot"},
    ], document="Notes.pdf")

    assert r.status_code == 200, r.text
    assert [(x["outcome"], x["score"]) for x in r.json()["results"]] == [
        ("remembered", 1.0), ("partial", 0.5), ("forgot", 0.0),
    ]
    rows = env.rows(1)
    assert [x.source for x in rows] == ["flashcard"] * 3
    assert {x.evidence_type for x in rows} == {"flashcard_recall"}
    assert {x.session_id for x in rows} == {"s1"}
    assert {x.document for x in rows} == {"Notes.pdf"}
    assert rows[0].question == "What do mitochondria make?"
    assert all(x.created_at is not None for x in rows)


def test_flashcards_have_no_topic_unless_one_is_given(env):
    env.pdf("c1")

    review(env, [
        {"question": "Card one?", "recall": "remembered"},
        {"question": "Card two?", "recall": "forgot", "topic": "Cell Biology"},
    ])

    assert [x.topic for x in env.rows(1)] == [None, "Cell Biology"]


def test_a_card_is_identified_by_its_id_or_by_its_question(env):
    env.pdf("c1")

    r = review(env, [
        {"question": "Card one?", "recall": "remembered", "card_id": "card-1"},
        {"question": "Other wording", "recall": "forgot", "card_id": "card-1"},   # same id: duplicate
        {"question": "No id here", "recall": "remembered"},
        {"question": "  NO   ID here ", "recall": "forgot"},                       # same text: duplicate
    ])

    assert (r.json()["recorded"], r.json()["duplicates"]) == (2, 2)


def test_resending_a_review_session_is_not_counted_twice(env):
    env.pdf("c1")
    cards = [{"question": "Card one?", "recall": "remembered"}, {"question": "Card two?", "recall": "forgot"}]
    review(env, cards)

    r = review(env, cards)

    assert (r.json()["recorded"], r.json()["duplicates"]) == (0, 2)
    assert len(env.rows(1)) == 2


def test_each_review_session_counts_on_its_own(env):
    env.pdf("c1")
    card = [{"question": "Card one?", "recall": "forgot"}]
    review(env, card, session="monday")

    r = review(env, [{"question": "Card one?", "recall": "remembered"}], session="friday")

    assert r.json()["recorded"] == 1
    assert [(x.session_id, x.outcome) for x in env.rows(1)] == [("monday", "forgot"), ("friday", "remembered")]


def test_generating_or_showing_flashcards_records_nothing(env):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: json.dumps(
        {"flashcards": [{"question": "What do mitochondria make?", "answer": "ATP."}]}
    )
    env.login(1)

    r = env.client.post("/flashcards/generate", json={"chat_id": "c1"})

    assert r.status_code == 200, r.text
    assert len(r.json()["flashcards"]) == 1
    assert env.rows() == []


@pytest.mark.parametrize("review_item", [
    {"question": "Card?", "recall": "seen"},            # showing a card is not recall
    {"question": "Card?", "recall": "displayed"},
    {"question": "Card?"},                              # no rating at all
    {"question": "Card?", "recall": ""},
    {"question": "", "recall": "remembered"},
    {"recall": "remembered"},
    {"question": "Card?", "recall": "remembered", "card_id": "bad id!"},
])
def test_invalid_flashcard_reviews_are_rejected(env, review_item):
    env.pdf("c1")

    r = review(env, [review_item])

    assert r.status_code == 422
    assert env.rows() == []


def test_empty_or_oversized_review_lists_are_rejected(env):
    env.pdf("c1")

    assert review(env, []).status_code == 422
    assert review(env, [{"question": f"Q{i}?", "recall": "forgot"} for i in range(101)]).status_code == 422
    assert review(env, [{"question": "Q?", "recall": "forgot"}], session="").status_code == 422


# --------------------------------------------------------------------- chat

def test_understanding_check_results_are_recorded(env):
    env.pdf("c1")

    for index, result in enumerate(["understood", "partial", "not_understood"]):
        r = check(env, result, check_id=f"k{index}", topic="Cell Biology",
                  question="Can you explain how mitochondria make ATP?", document="Notes.pdf")
        assert r.status_code == 200, r.text

    rows = env.rows(1)
    assert [(x.outcome, x.score) for x in rows] == [
        ("understood", 1.0), ("partial", 0.5), ("not_understood", 0.0),
    ]
    assert {(x.source, x.evidence_type) for x in rows} == {("chat", "understanding_check")}
    assert {x.topic for x in rows} == {"Cell Biology"}
    assert {x.document for x in rows} == {"Notes.pdf"}
    assert rows[0].question == "Can you explain how mitochondria make ATP?"


def test_an_understanding_check_without_a_topic_is_not_given_one(env):
    env.pdf("c1")

    check(env, "not_understood")

    assert env.rows(1)[0].topic is None


def test_the_same_understanding_check_is_not_counted_twice(env):
    env.pdf("c1")
    check(env, "not_understood", check_id="k1")

    r = check(env, "understood", check_id="k1")

    assert (r.json()["recorded"], r.json()["duplicates"]) == (0, 1)
    assert [x.outcome for x in env.rows(1)] == ["not_understood"]


def test_asking_for_a_simpler_explanation_is_only_a_signal_and_never_scored(env):
    env.pdf("c1")

    r = signal(env, topic="Cell Biology")

    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["score"] is None
    [row] = env.rows(1)
    assert (row.source, row.evidence_type, row.outcome) == ("chat", "difficulty_signal", "simplify_request")
    assert row.score is None  # cannot lower mastery by itself
    assert row.topic == "Cell Biology"


def test_difficulty_signals_do_not_change_the_scored_evidence(env):
    env.pdf("c1")
    check(env, "understood", check_id="k1", topic="Cell Biology")

    for i in range(5):
        signal(env, signal_id=f"g{i}", topic="Cell Biology")

    scored = [x for x in env.rows(1) if x.score is not None]
    assert [(x.outcome, x.score) for x in scored] == [("understood", 1.0)]
    assert len([x for x in env.rows(1) if x.score is None]) == 5


def test_the_same_difficulty_signal_is_not_counted_twice(env):
    env.pdf("c1")
    signal(env, signal_id="g1")

    r = signal(env, signal_id="g1")

    assert r.json()["duplicates"] == 1
    assert len(env.rows(1)) == 1


def test_ordinary_chat_questions_are_not_learning_evidence(env):
    env.upload("c1", "Cells.pdf", CELLS)
    GEMINI.responder = lambda prompt: "Mitochondria produce ATP."

    env.ask("What do mitochondria do?", "c1")
    env.ask("Explain it more simply, I don't get it", "c1")

    assert env.rows() == []


@pytest.mark.parametrize("make_request", [
    lambda env: check(env, "confused"),            # not a defined result
    lambda env: check(env, ""),
    lambda env: check(env, "understood", check_id=""),
    lambda env: check(env, "understood", check_id="bad id"),
    lambda env: check(env, "understood", question="x" * 2001),
    lambda env: signal(env, signal="wrong_answer"),   # a signal can never be a wrong answer
    lambda env: signal(env, signal_id="bad id!"),
    lambda env: signal(env, signal=""),
])
def test_invalid_chat_evidence_is_rejected(env, make_request):
    env.pdf("c1")

    r = make_request(env)

    assert r.status_code == 422
    assert env.rows() == []



# ----------------------------------------------------------- user isolation

def test_evidence_belongs_to_the_logged_in_user_not_the_request_body(env):
    env.pdf("c1")
    quiz_id, [q1] = env.store_quiz([mcq()])
    env.login(1)

    r = env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "a1", "user_id": 2,
        "answers": [{"question_id": q1, "selected_answer": "Mitochondria"}],
    })

    assert r.status_code == 422          # a user id in the body is not accepted at all
    assert env.rows() == []

    ok = submit(env, [mcq()], user_id=1)
    assert ok.status_code == 200
    assert {x.user_id for x in env.rows()} == {1}


def test_one_user_cannot_record_evidence_in_another_users_chat(env):
    env.pdf("c1", user_id=1)
    env.pdf("other", filename="Mine.pdf", user_id=2)

    for response in (
        submit(env, [mcq()], chat="c1", user_id=2),
        review(env, [{"question": "Q?", "recall": "forgot"}], chat="c1", user_id=2),
        check(env, "understood", chat="c1", user_id=2),
        signal(env, chat="c1", user_id=2),
    ):
        assert response.status_code == 404
        assert response.json()["detail"] == "Chat not found."

    assert env.rows() == []


def test_two_users_can_use_the_same_ids_without_clashing(env):
    env.pdf("c1", user_id=1)
    env.pdf("c1", user_id=2)

    first = submit(env, [mcq(selected="Nucleus")], attempt="a1", user_id=1)
    second = submit(env, [mcq(selected="Mitochondria")], attempt="a1", user_id=2)

    assert (first.json()["recorded"], second.json()["recorded"]) == (1, 1)
    assert [x.outcome for x in env.rows(1)] == ["incorrect"]
    assert [x.outcome for x in env.rows(2)] == ["correct"]
    # and neither can read the other's evidence through the service
    assert env.rows(3) == []


def test_evidence_endpoints_need_a_login(env):
    env.pdf("c1")
    env.login(None)

    for path, body in [
        ("/learning/quiz/submit", {"chat_id": "c1", "quiz_id": "q", "attempt_id": "a",
                                   "answers": [{"question_id": "x", "selected_answer": "y"}]}),
        ("/learning/flashcards/review", {"chat_id": "c1", "session_id": "s", "reviews": [{"question": "Q?", "recall": "forgot"}]}),
        ("/learning/understanding-check", {"chat_id": "c1", "check_id": "k", "result": "understood"}),
        ("/learning/signals", {"chat_id": "c1", "signal_id": "g", "signal": "simplify_request"}),
    ]:
        assert env.client.post(path, json=body).status_code == 401

    assert env.rows() == []


# ------------------------------------------------- chat / document isolation

def test_a_chat_that_does_not_exist_is_rejected(env):
    r = submit(env, [mcq()], chat="never-created")

    assert r.status_code == 404
    assert env.rows() == []


@pytest.mark.parametrize("chat", ["../other", "a b", "c1/../c2", "x;y"])
def test_an_unsafe_chat_id_is_rejected(env, chat):
    r = submit(env, [mcq()], chat=chat)

    assert r.status_code in (400, 404)
    assert env.rows() == []


def test_a_document_that_is_not_the_quizs_document_is_rejected(env):
    env.pdf("c1", "Notes.pdf")
    env.pdf("c1", "Other.pdf")
    submit_ok = submit(env, [mcq("QA")], document="Notes.pdf", attempt="ok")
    assert submit_ok.status_code == 200

    quiz_id, [q1] = env.store_quiz([mcq("QA")], document="Notes.pdf")
    env.login(1)
    for document in ("Other.pdf", "Missing.pdf", "../Notes.pdf", "notes.txt", "  "):
        r = env.client.post("/learning/quiz/submit", json={
            "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": "again", "document": document,
            "answers": [{"question_id": q1, "selected_answer": "Mitochondria"}],
        })
        assert r.status_code == 404, document
        assert r.json()["detail"] == "Quiz not found."

    assert len(env.rows(1)) == 1   # only the first, valid attempt


def test_the_same_attempt_id_in_two_chats_is_recorded_separately(env):
    env.pdf("c1")
    env.pdf("c2")

    submit(env, [mcq()], chat="c1", attempt="same")
    r = submit(env, [mcq()], chat="c2", attempt="same")

    assert r.json()["recorded"] == 1
    assert len(env.rows(1, chat_id="c1")) == 1
    assert len(env.rows(1, chat_id="c2")) == 1


def test_evidence_can_be_told_apart_by_chat_and_document(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c1", "B.pdf")
    env.pdf("c2", "A.pdf")

    submit(env, [mcq("QA")], chat="c1", attempt="1", document="A.pdf")
    submit(env, [mcq("QB")], chat="c1", attempt="2", document="B.pdf")
    submit(env, [mcq("QC")], chat="c2", attempt="3", document="A.pdf")
    submit(env, [mcq("QD")], chat="c1", attempt="4")                      # all documents

    assert [x.question for x in env.rows(1, chat_id="c1")] == ["QA", "QB", "QD"]
    assert [x.question for x in env.rows(1, chat_id="c1", document="A.pdf")] == ["QA"]
    assert [x.question for x in env.rows(1, chat_id="c2", document="A.pdf")] == ["QC"]
    assert [x.question for x in env.rows(1, chat_id="c1", document="B.pdf")] == ["QB"]


def test_evidence_types_do_not_collide_on_the_same_ids(env):
    env.pdf("c1")

    submit(env, [mcq("Q?")], attempt="same")
    review(env, [{"question": "Q?", "recall": "forgot", "card_id": "x"}], session="same")
    check(env, "understood", check_id="x")
    r = signal(env, signal_id="x")

    assert r.json()["recorded"] == 1
    assert [x.evidence_type for x in env.rows(1)] == [
        "quiz_answer", "flashcard_recall", "understanding_check", "difficulty_signal",
    ]


# ----------------------------------------------------------- service helpers

@pytest.mark.parametrize("question_type, selected, correct, expected", [
    ("mcq", "A", "a", "correct"),
    ("mcq", " A ", "A", "correct"),
    ("mcq", "B", "A", "incorrect"),
    ("mcq", None, "A", "skipped"),
    ("mcq", "", "A", "skipped"),
    ("true_false", True, True, "correct"),
    ("true_false", False, True, "incorrect"),
    ("true_false", "TRUE", True, "correct"),
    ("true_false", True, "false", "incorrect"),
    ("fill_blank", "Nucleus ", "nucleus", "correct"),
    ("fill_blank", "the nucleus", "nucleus", "incorrect"),
    ("fill_blank", None, "nucleus", "skipped"),
])
def test_grade_quiz_answer(question_type, selected, correct, expected):
    from learning.service import grade_quiz_answer

    assert grade_quiz_answer(question_type, selected, correct) == expected


def test_grade_rejects_a_true_false_answer_that_is_not_a_boolean():
    from learning.service import EvidenceError, grade_quiz_answer

    with pytest.raises(EvidenceError):
        grade_quiz_answer("true_false", "maybe", True)
    with pytest.raises(EvidenceError):
        grade_quiz_answer("true_false", True, "perhaps")


@pytest.mark.parametrize("topic, expected", [
    ("Cell Biology", "Cell Biology"),
    ("  Cell \n Biology  ", "Cell Biology"),
    ("General", None), ("general", None), ("N/A", None), ("Unknown", None),
    ("", None), ("   ", None), (None, None), (123, None),
])
def test_normalize_topic(topic, expected):
    from learning.service import normalize_topic

    assert normalize_topic(topic) == expected


def test_a_very_long_topic_is_cut_to_fit():
    from learning.service import MAX_TOPIC_LENGTH, normalize_topic

    assert len(normalize_topic("t" * 1000)) == MAX_TOPIC_LENGTH


def test_question_keys_are_stable_and_ignore_spacing_and_case():
    from learning.service import question_key

    assert question_key("What is ATP?") == question_key("  what   is ATP? ")
    assert question_key("What is ATP?") != question_key("What is DNA?")
    assert question_key("anything", "my-id") == "my-id"


# ------------------------------------------------------ database / migration

def test_the_table_is_added_to_an_existing_database_without_touching_it(env, tmp_path, monkeypatch):
    """Start-up creates only what is missing: the real studypilot.db keeps its users."""
    path = tmp_path / "existing.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, hashed_password TEXT, created_at TEXT)")
    old.execute("INSERT INTO users VALUES (1, 'Anushka', 'a@example.com', 'x', '2026-01-01')")
    old.execute("INSERT INTO users VALUES (2, 'Other', 'o@example.com', 'y', '2026-01-02')")
    old.commit()
    old.close()

    monkeypatch.setattr(env.db_module, "DATABASE_URL", f"sqlite:///{path}")
    for _ in range(2):  # a second start-up must change nothing
        engine = env.db_module.get_engine.__wrapped__()
        engine.dispose()

    check_db = sqlite3.connect(path)
    tables = {r[0] for r in check_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    users = check_db.execute("SELECT id, name, email FROM users ORDER BY id").fetchall()
    columns = {r[1] for r in check_db.execute("PRAGMA table_info(learning_evidence)")}
    check_db.close()

    assert "learning_evidence" in tables
    assert users == [(1, "Anushka", "a@example.com"), (2, "Other", "o@example.com")]
    assert {"user_id", "chat_id", "document", "source", "evidence_type", "session_id",
            "item_key", "topic", "question", "selected_answer", "correct_answer",
            "difficulty", "outcome", "score", "created_at"} <= columns


def test_the_database_itself_refuses_a_duplicate(env):
    """Even if the service were bypassed, the unique constraint holds."""
    from sqlalchemy.exc import IntegrityError

    from learning.models import LearningEvidence

    def make():
        return LearningEvidence(
            user_id=1, chat_id="c1", source="quiz", evidence_type="quiz_answer",
            session_id="a1", item_key="k", outcome="correct", score=1.0,
        )

    db = env.Session()
    db.add(make())
    db.commit()
    db.add(make())
    with pytest.raises(IntegrityError):
        db.commit()
    db.close()


def test_the_router_is_part_of_the_app(env):
    paths = set(env.app_module.app.openapi()["paths"])

    assert {
        "/learning/quiz/submit", "/learning/flashcards/review",
        "/learning/understanding-check", "/learning/signals",
    } <= paths

