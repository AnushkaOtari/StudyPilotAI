"""P1: adaptation is checked automatically after quiz / flashcard evidence.

Real code: routes/learning.py (/quiz/submit, /flashcards/review),
learning/adaptation_refresh.py and the existing adaptation rules. A spy on
refresh_for_user counts how often the check really runs. The earlier study
occasions are seeded with chosen timestamps; the submissions under test are
real requests.

    python -m pytest test_adaptation_triggers.py -v
"""

import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env, mcq  # noqa: E402
from progress_test_support import DAY, add_many, freeze, get  # noqa: E402

TOPIC = "Cell Biology"
# Three failed items over two sittings: just below the "repeated difficulty" minimum of 4 items.
ALMOST = [(0, "q1", 0), (0.1, "q2", 0), (48, "q3", 0)]
WRONG = "Ribosome"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    e = make_env(tmp_path, monkeypatch)
    e.pdf("c1")
    e.pdf("c1", user_id=2)
    freeze(monkeypatch, 10 * DAY)
    return e


@pytest.fixture()
def spy(env, monkeypatch):
    module = sys.modules["learning.adaptation_refresh"]
    calls, real = [], module.refresh_for_user

    def counted(db, user_id):
        calls.append(user_id)
        return real(db, user_id)

    monkeypatch.setattr(module, "refresh_for_user", counted)
    return calls


def wrong(n, prefix="Wrong", **extra):
    return [mcq(f"{prefix} question {i}?", selected=WRONG, **extra) for i in range(n)]


def pending(env, user_id=1):
    r = get(env, "/learning/adaptive/suggestions", user_id=user_id, refresh="false")
    assert r.status_code == 200, r.text
    return r.json()["suggestions"]


def review(env, reviews, session="s1", user_id=1):
    env.login(user_id)
    return env.client.post("/learning/flashcards/review", json={
        "chat_id": "c1", "session_id": session, "reviews": reviews})


def card(i, recall="forgot", topic=TOPIC):
    return {"question": f"Card {i}?", "recall": recall, **({"topic": topic} if topic else {})}


# ---------------------------------------------------------------- successful

def test_a_quiz_that_shows_repeated_difficulty_creates_a_suggestion(env, spy):
    add_many(env, TOPIC, ALMOST)
    assert pending(env) == []
    r = env.submit(wrong(2), attempt="a1")
    assert r.status_code == 200 and r.json()["recorded"] == 2
    assert spy == [1]
    [s] = pending(env)
    assert s["pattern"] == "repeated_difficulty" and s["status"] == "pending" and s["topic"] == TOPIC
    assert s["metrics"]["distinct_items"] == 5 and s["reasons"]


def test_preferences_change_only_when_the_student_accepts(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit(wrong(2), attempt="a1")
    [s] = pending(env)
    env.login(1)
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []
    r = env.client.post(f"/learning/adaptive/suggestions/{s['suggestion_id']}/respond", json={"decision": "accept"})
    assert r.status_code == 200
    prefs = env.client.get("/learning/adaptive/preferences").json()["preferences"]
    assert [p["styles"] for p in prefs] == [s["recommended_styles"]]


def test_flashcard_ratings_trigger_it_too(env, spy):
    add_many(env, TOPIC, ALMOST)
    r = review(env, [card(1), card(2)])
    assert r.status_code == 200 and r.json()["recorded"] == 2
    assert spy == [1]
    [s] = pending(env)
    assert s["pattern"] == "repeated_difficulty" and s["metrics"]["distinct_items"] == 5


def test_the_check_runs_once_per_batch_not_once_per_answer(env, spy):
    add_many(env, TOPIC, ALMOST)
    assert env.submit(wrong(4), attempt="a1").status_code == 200
    assert spy == [1]
    assert review(env, [card(i) for i in range(5)], session="s2").status_code == 200
    assert spy == [1, 1]


def test_a_batch_with_one_scoring_answer_among_skipped_ones_still_checks(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit([mcq("Skipped one?", selected=None), mcq("Scored one?", selected=WRONG)], attempt="a1")
    assert spy == [1]


# --------------------------------------------------- thresholds / no new rules

def test_below_the_thresholds_nothing_is_suggested(env, spy):
    add_many(env, TOPIC, [(0, "q1", 0), (0.1, "q2", 0)])
    assert env.submit(wrong(1), attempt="a1").status_code == 200
    assert spy == [1]                                   # the rules ran ...
    assert pending(env) == []                           # ... and the existing thresholds said no
    get(env, "/learning/adaptive/suggestions")
    assert pending(env, ) == []


def test_good_answers_create_no_suggestion(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit([mcq(f"Right {i}?") for i in range(4)], attempt="a1")
    assert spy == [1] and pending(env) == []


# ---------------------------------------------------------------- duplicates

def test_duplicate_only_submissions_do_not_refresh(env, spy):
    add_many(env, TOPIC, ALMOST)
    answers = wrong(2)
    assert env.submit(answers, attempt="a1").json()["recorded"] == 2
    assert spy == [1]
    again = env.submit(answers, attempt="a1")
    assert again.status_code == 200 and again.json()["recorded"] == 0 and again.json()["duplicates"] == 2
    assert spy == [1]

    assert review(env, [card(1), card(2)], session="s1").json()["recorded"] == 2
    assert spy == [1, 1]
    assert review(env, [card(1), card(2)], session="s1").json()["duplicates"] == 2
    assert spy == [1, 1]
    assert len(pending(env)) == 1                       # still exactly one suggestion


def test_a_batch_with_one_new_item_among_duplicates_checks_once(env, spy):
    add_many(env, TOPIC, ALMOST)
    review(env, [card(1), card(2)], session="s1")
    assert spy == [1]
    r = review(env, [card(1), card(2), card(3)], session="s1")
    assert (r.json()["recorded"], r.json()["duplicates"]) == (1, 2)
    assert spy == [1, 1]


# ----------------------------------------------------------- ignored evidence

def test_evidence_the_mastery_engine_ignores_never_triggers(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit([mcq("A?", selected=None), mcq("B?", selected=None)], attempt="skip")   # skipped: no score
    env.submit(wrong(3, topic=None), attempt="notopic")                                # no topic to attach to
    review(env, [card(1, topic=None), card(2, topic=None)], session="s-notopic")
    env.login(1)
    assert env.client.post("/learning/understanding-check", json={
        "chat_id": "c1", "check_id": "k1", "result": "not_understood", "topic": TOPIC}).status_code == 200
    assert env.client.post("/learning/signals", json={
        "chat_id": "c1", "signal_id": "g1", "signal": "simplify_request", "topic": TOPIC}).status_code == 200
    assert spy == []
    assert pending(env) == []


def test_which_rows_count_toward_a_refresh():
    from learning.adaptation_refresh import counts_toward_adaptation as counts

    def row(**kw):
        base = dict(score=0.0, evidence_type="quiz_answer", topic="T")
        return SimpleNamespace(**{**base, **kw})

    assert counts(row(), True) and counts(row(evidence_type="flashcard_recall", score=1.0), True)
    assert not counts(row(), False)                                    # duplicate
    assert not counts(row(score=None), True)                           # skipped
    assert not counts(row(topic=None), True) and not counts(row(topic=""), True)
    for ignored in ("understanding_check", "difficulty_signal", "adaptive_check"):
        assert not counts(row(evidence_type=ignored, score=0.0), True), ignored


def test_rejected_submissions_do_not_refresh(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.login(1)
    assert env.client.post("/learning/quiz/submit", json={
        "chat_id": "c1", "quiz_id": "0" * 32, "attempt_id": "a", "answers": [
            {"question_id": "x", "selected_answer": "y"}]}).status_code == 404
    assert review(env, [{"question": "Q?", "recall": "nonsense"}]).status_code == 422
    assert review(env, [card(1)], user_id=3).status_code == 404            # a chat that is not theirs
    env.login(None)
    assert env.client.post("/learning/flashcards/review", json={
        "chat_id": "c1", "session_id": "s", "reviews": [card(1)]}).status_code == 401
    assert spy == [] and env.rows(1)[-1].item_key == "q3"                  # nothing new stored


# -------------------------------------------- failures never break submissions

def test_a_failing_refresh_does_not_fail_the_quiz_submission(env, monkeypatch, capsys):
    add_many(env, TOPIC, ALMOST)
    module = sys.modules["learning.adaptation_refresh"]

    def boom(db, user_id):
        raise RuntimeError("adaptation exploded")

    with monkeypatch.context() as m:
        m.setattr(module, "refresh_for_user", boom)
        r = env.submit(wrong(2), attempt="a1")
    assert r.status_code == 200
    body = r.json()
    assert body["recorded"] == 2 and body["duplicates"] == 0 and len(body["results"]) == 2
    assert [x["outcome"] for x in body["results"]] == ["incorrect", "incorrect"]
    logged = capsys.readouterr().out
    assert "Adaptation refresh failed for user 1" in logged and "adaptation exploded" in logged
    assert len([x for x in env.rows(1) if x.chat_id == "c1"]) == len(ALMOST) + 2     # the evidence stays

    # the next normal request still works and brings the suggestions up to date
    r = get(env, "/learning/adaptive/suggestions")
    assert r.status_code == 200 and [s["pattern"] for s in r.json()["suggestions"]] == ["repeated_difficulty"]


def test_a_failing_refresh_does_not_fail_the_flashcard_review(env, monkeypatch, capsys):
    add_many(env, TOPIC, ALMOST)
    module = sys.modules["learning.adaptation_refresh"]
    monkeypatch.setattr(module, "refresh_for_user", lambda db, user_id: 1 / 0)
    r = review(env, [card(1), card(2)])
    assert r.status_code == 200 and r.json()["recorded"] == 2
    assert "Adaptation refresh failed" in capsys.readouterr().out
    assert len(env.rows(1)) == len(ALMOST) + 2


def test_a_refresh_that_dies_half_way_leaves_the_evidence_and_no_partial_suggestion(env, monkeypatch):
    from learning.models import AdaptationSuggestion

    add_many(env, TOPIC, ALMOST)
    module = sys.modules["learning.adaptation_refresh"]

    def half_done(db, *, user_id, topics, now):
        topic_id = topics[0][0]["topic_id"]
        db.add(AdaptationSuggestion(
            id="e" * 32, user_id=user_id, topic_id=topic_id, pattern="repeated_difficulty", status="pending",
            evidence_level="confirmed", confidence="low", recommended_styles="[]", reasons="[]", metrics="{}",
            trigger_key="half", created_at=now))
        db.flush()
        raise RuntimeError("died after the flush")

    monkeypatch.setattr(module.adaptation, "refresh_suggestions", half_done)
    assert env.submit(wrong(2), attempt="a1").status_code == 200
    db = env.Session()
    assert db.query(AdaptationSuggestion).count() == 0          # rolled back
    db.close()
    assert len(env.rows(1)) == len(ALMOST) + 2                   # the committed evidence is intact


# ------------------------------- idempotency, cooldown and statuses preserved

def test_more_failing_evidence_supersedes_instead_of_duplicating(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit(wrong(2), attempt="a1")
    [first] = pending(env)
    env.submit(wrong(2, prefix="More"), attempt="a2")
    [second] = pending(env)
    assert second["suggestion_id"] != first["suggestion_id"]
    states = {s["suggestion_id"]: s["status"] for s in get(
        env, "/learning/adaptive/suggestions", status="all", refresh="false").json()["suggestions"]}
    assert states == {first["suggestion_id"]: "superseded", second["suggestion_id"]: "pending"}
    assert get(env, "/learning/adaptive/suggestions").json()["created"] == 0      # an explicit refresh adds nothing


def test_the_cooldown_after_a_decision_still_applies_to_automatic_checks(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit(wrong(2), attempt="a1")
    [s] = pending(env)
    env.login(1)
    env.client.post(f"/learning/adaptive/suggestions/{s['suggestion_id']}/respond", json={"decision": "keep_current"})
    env.submit(wrong(3, prefix="After"), attempt="a2")
    assert spy == [1, 1]                                  # it ran ...
    assert pending(env) == []                              # ... but the student was just asked: no new suggestion
    assert [x["status"] for x in get(env, "/learning/adaptive/suggestions", status="all", refresh="false").json()["suggestions"]] == ["declined"]


def test_an_automatic_suggestion_is_retired_when_the_evidence_no_longer_supports_it(env, spy):
    add_many(env, TOPIC, ALMOST)
    env.submit(wrong(2), attempt="a1")
    [first] = pending(env)
    env.submit([mcq(f"Right {i}?") for i in range(12)], attempt="a2")
    states = {s["suggestion_id"]: s for s in get(
        env, "/learning/adaptive/suggestions", status="all", refresh="false").json()["suggestions"]}
    assert states[first["suggestion_id"]]["status"] in ("expired", "superseded")   # existing lifecycle rules
    assert [s for s in pending(env) if s["pattern"] == "repeated_difficulty"] == []


def test_one_users_submission_never_creates_suggestions_for_another(env, spy):
    add_many(env, TOPIC, ALMOST)
    add_many(env, TOPIC, ALMOST, user_id=2)
    env.submit(wrong(2), attempt="a1", user_id=1)
    assert spy == [1] and len(pending(env, 1)) == 1 and pending(env, 2) == []
