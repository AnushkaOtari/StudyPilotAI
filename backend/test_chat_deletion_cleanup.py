"""P0: deleting a chat removes the learning records that chat owned.

The real DELETE /chats/{chat_id} route, learning/chat_cleanup.py and the
existing mastery / progress / suggestion code run against a throw-away
database. Chat-owned: learning_evidence, adaptive_explanations, quizzes and
their questions (matched on user_id AND chat_id). User-wide and kept: topics,
aliases, topic preferences and suggestions.

    python -m pytest test_chat_deletion_cleanup.py -v
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env, mcq  # noqa: E402
from progress_test_support import DAY, GOOD, IMMEDIATE, STRUGGLING, add, add_many, at, freeze, get  # noqa: E402


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    e = make_env(tmp_path, monkeypatch)
    for chat in ("c1", "c2"):
        e.pdf(chat)
    e.pdf("c1", user_id=2)
    freeze(monkeypatch, 10 * DAY)
    return e


def count(env, model, **filters):
    db = env.Session()
    try:
        return db.query(model).filter_by(**filters).count()
    finally:
        db.close()


def delete(env, chat="c1", user_id=1):
    env.login(user_id)
    return env.client.delete(f"/chats/{chat}")


def explanation(env, topic_id, chat, user_id=1):
    from learning.models import AdaptiveExplanation

    db = env.Session()
    db.add(AdaptiveExplanation(
        id=os.urandom(16).hex(), user_id=user_id, topic_id=topic_id, chat_id=chat, document=None,
        styles=json.dumps(["examples"]), style_source="explicit", suggestion_id=None,
        is_preview=False, answer_found=True, created_at=at(1)))
    db.commit()
    db.close()


def seed(env):
    """User 1: chats c1 and c2. User 2: a chat that is also called c1."""
    add_many(env, "Only In C1", STRUGGLING, chat="c1")
    add_many(env, "Only In C2", STRUGGLING, chat="c2")
    add_many(env, "Shared Topic", GOOD, chat="c1")
    add_many(env, "Shared Topic", [(h, f"x{i}", s) for h, i, s in GOOD], chat="c2")
    add(env, "Only In C1", 7 * DAY, "immediate_check", None, etype=IMMEDIATE, chat="c1")
    add_many(env, "Other Users Topic", GOOD, chat="c1", user_id=2)
    # two quizzes for user 1 (one per chat), one for user 2's c1
    env.store_quiz([mcq("Q in c1?"), mcq("Second in c1?")], chat="c1")
    env.store_quiz([mcq("Q in c2?")], chat="c2")
    env.store_quiz([mcq("User two quiz?")], chat="c1", user_id=2)
    env.login(1)
    env.client.get("/learning/topics")                       # registers topic identities
    env.login(2)
    env.client.get("/learning/topics")
    ids = {t["canonical_topic"]: t["topic_id"] for t in
           (env.client.get("/learning/topics").json()["topics"])}
    env.login(1)
    mine = {t["canonical_topic"]: t["topic_id"] for t in env.client.get("/learning/topics").json()["topics"]}
    explanation(env, mine["Only In C1"], "c1")
    explanation(env, mine["Only In C2"], "c2")
    explanation(env, ids["Other Users Topic"], "c1", user_id=2)
    return mine


def snapshot(env):
    from learning.models import (
        AdaptationSuggestion, AdaptiveExplanation, LearningEvidence, Quiz, QuizQuestion, Topic,
        TopicAlias, TopicPreference)

    out = {}
    for name, model in (("evidence", LearningEvidence), ("explanations", AdaptiveExplanation), ("quizzes", Quiz),
                        ("topics", Topic), ("aliases", TopicAlias), ("prefs", TopicPreference),
                        ("suggestions", AdaptationSuggestion)):
        for user in (1, 2):
            out[f"{name}.u{user}"] = count(env, model, user_id=user)
    out["questions"] = count(env, QuizQuestion)
    return out


# --------------------------------------------------------------- what is deleted

def test_only_this_users_records_of_this_chat_are_deleted(env):
    seed(env)
    env.login(1)
    env.client.get("/learning/adaptive/suggestions")        # suggestions exist before the deletion
    before = snapshot(env)
    r = delete(env, "c1")
    assert r.status_code == 200, r.text
    after = snapshot(env)

    from learning.models import AdaptiveExplanation, LearningEvidence, Quiz

    assert count(env, LearningEvidence, user_id=1, chat_id="c1") == 0
    assert count(env, AdaptiveExplanation, user_id=1, chat_id="c1") == 0
    assert count(env, Quiz, user_id=1, chat_id="c1") == 0
    # user 1's other chat, and user 2's chat with the SAME id, are untouched
    assert count(env, LearningEvidence, user_id=1, chat_id="c2") == 6 + 8
    assert count(env, LearningEvidence, user_id=2, chat_id="c1") == 8
    assert count(env, AdaptiveExplanation, user_id=1, chat_id="c2") == 1
    assert count(env, AdaptiveExplanation, user_id=2, chat_id="c1") == 1
    assert count(env, Quiz, user_id=1, chat_id="c2") == 1 and count(env, Quiz, user_id=2, chat_id="c1") == 1
    for key in before:
        if key.startswith("evidence.u1"):
            assert after[key] == before[key] - (6 + 8 + 1)       # struggling + shared + immediate check
        elif key == "explanations.u1":
            assert after[key] == before[key] - 1
        elif key == "quizzes.u1":
            assert after[key] == before[key] - 1
        elif key == "questions":
            assert after[key] == before[key] - 2                  # the two questions of user 1's c1 quiz
        else:
            assert after[key] == before[key], key                 # everything else, incl. user 2, is identical


def test_questions_of_deleted_quizzes_do_not_linger(env):
    seed(env)
    delete(env, "c1")
    from learning.models import Quiz, QuizQuestion

    db = env.Session()
    live = {q.id for q in db.query(Quiz).all()}
    assert {q.quiz_id for q in db.query(QuizQuestion).all()} <= live
    db.close()


def test_topics_aliases_preferences_and_suggestions_are_kept(env):
    from learning import topic_service

    mine = seed(env)
    env.login(1)
    assert env.client.post("/learning/adaptive/preferences", json={"topic": "Only In C1", "styles": ["examples"]}).status_code == 200
    db = env.Session()
    topic_service.add_alias(db, user_id=1, alias_label="C1 Only", topic_id=mine["Only In C1"])
    db.close()
    env.client.get("/learning/adaptive/suggestions")
    before = snapshot(env)
    assert before["prefs.u1"] == 1 and before["aliases.u1"] == 1 and before["suggestions.u1"] >= 1

    assert delete(env, "c1").status_code == 200
    after = snapshot(env)
    for key in ("topics.u1", "aliases.u1", "prefs.u1", "suggestions.u1", "topics.u2", "prefs.u2"):
        assert after[key] == before[key], key
    env.login(1)
    assert {t["canonical_topic"] for t in env.client.get("/learning/topics").json()["topics"]} >= {"Only In C1"}
    prefs = env.client.get("/learning/adaptive/preferences").json()["preferences"]
    assert [p["topic"] for p in prefs] == ["Only In C1"]
    assert prefs[0]["topic_id"] == mine["Only In C1"]


# ---------------------------------------------------------------- idempotency

def test_deleting_twice_is_safe_and_changes_nothing_more(env):
    seed(env)
    assert delete(env, "c1").status_code == 200
    first = snapshot(env)
    again = delete(env, "c1")
    assert again.status_code == 200 and again.json()["success"] is True
    assert snapshot(env) == first


def test_the_cleanup_service_reports_what_it_removed_and_then_zeros(env):
    from learning.chat_cleanup import delete_chat_learning_data

    seed(env)
    db = env.Session()
    assert delete_chat_learning_data(db, user_id=1, chat_id="c1") == {
        "evidence": 15, "adaptive_explanations": 1, "quizzes": 1, "quiz_questions": 2}
    assert delete_chat_learning_data(db, user_id=1, chat_id="c1") == {
        "evidence": 0, "adaptive_explanations": 0, "quizzes": 0, "quiz_questions": 0}
    assert delete_chat_learning_data(db, user_id=1, chat_id="never-existed") == {
        "evidence": 0, "adaptive_explanations": 0, "quizzes": 0, "quiz_questions": 0}
    db.close()
    assert count(env, __import__("learning.models", fromlist=["x"]).LearningEvidence, user_id=2, chat_id="c1") == 8


def test_a_failed_cleanup_is_an_error_that_can_be_retried(env, monkeypatch):
    seed(env)
    before = snapshot(env)
    real = env.app_module.delete_chat_learning_data
    calls = []

    def flaky(db, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(db, **kw)

    monkeypatch.setattr(env.app_module, "delete_chat_learning_data", flaky)
    assert delete(env, "c1").status_code == 500
    assert snapshot(env) == before                       # nothing half-deleted
    assert delete(env, "c1").status_code == 200          # the retry finishes the job
    assert snapshot(env)["evidence.u1"] < before["evidence.u1"]


def test_a_rollback_inside_the_cleanup_leaves_the_data_whole(env, monkeypatch):
    """A failure in the middle of the cleanup transaction undoes the part already done."""
    from learning import chat_cleanup

    seed(env)
    before = snapshot(env)
    db = env.Session()
    original = db.commit

    def boom():
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        chat_cleanup.delete_chat_learning_data(db, user_id=1, chat_id="c1")
    monkeypatch.setattr(db, "commit", original)
    db.close()
    assert snapshot(env) == before


# ------------------------------------------------------------------- ownership

def test_another_user_cannot_delete_my_chats_records(env):
    seed(env)
    before = snapshot(env)
    assert delete(env, "c2", user_id=2).status_code == 200        # user 2 has no chat c2: nothing of user 1's goes
    after = snapshot(env)
    assert after == before
    assert delete(env, "c1", user_id=2).status_code == 200        # user 2's own c1
    after = snapshot(env)
    assert after["evidence.u1"] == before["evidence.u1"] and after["evidence.u2"] == 0
    assert after["quizzes.u1"] == before["quizzes.u1"] and after["quizzes.u2"] == 0
    assert after["explanations.u1"] == before["explanations.u1"] and after["explanations.u2"] == 0


def test_unauthenticated_delete_removes_nothing(env):
    seed(env)
    before = snapshot(env)
    env.login(None)
    assert env.client.delete("/chats/c1").status_code == 401
    assert snapshot(env) == before


@pytest.mark.parametrize("bad", ["../c1", "c1%2F..", "a b", ".."])
def test_invalid_chat_ids_delete_nothing(env, bad):
    seed(env)
    before = snapshot(env)
    assert delete(env, bad).status_code in (400, 404, 405, 422)
    assert snapshot(env) == before


# -------------------------------------- mastery / progress after the deletion

def test_mastery_and_progress_after_deletion_reflect_only_what_is_left(env):
    seed(env)
    env.login(1)
    mastery_before = {t["topic"]: t for t in env.client.get("/learning/mastery").json()["topics"]}
    assert set(mastery_before) == {"Only In C1", "Only In C2", "Shared Topic"}
    c2_alone = env.client.get("/learning/mastery", params={"chat_id": "c2"}).json()["topics"]

    assert delete(env, "c1").status_code == 200
    env.login(1)
    body = env.client.get("/learning/mastery").json()
    after = {t["topic"]: t for t in body["topics"]}
    assert set(after) == {"Only In C2", "Shared Topic"}
    # overall now equals the engine run on chat c2 alone: the mastery formula is unchanged
    assert {t["topic"]: (t["mastery"], t["evidence"]["distinct_items"]) for t in c2_alone} == {
        t["topic"]: (t["mastery"], t["evidence"]["distinct_items"]) for t in body["topics"]}
    assert after["Shared Topic"]["evidence"]["distinct_items"] == 8             # c1's 8 items are gone
    assert after["Only In C2"]["mastery"] == mastery_before["Only In C2"]["mastery"]

    assert env.client.get("/learning/mastery", params={"chat_id": "c1"}).status_code == 410

    progress = {t["topic"]: t for t in get(env, "/learning/progress/topics", period="all").json()["topics"]}
    assert set(progress) == {"Only In C2", "Shared Topic"}
    assert progress["Shared Topic"]["evidence"]["distinct_items"] == 8
    docs = get(env, "/learning/progress/documents", period="all").json()["documents"]
    assert {d["chat_id"] for d in docs} == {"c2"}
    activity = get(env, "/learning/progress/activity", period="all").json()["activity"]["summary"]
    assert activity["total"] == 14                                           # c2 only: 6 + 8
    history = get(env, "/learning/progress/history", period="all").json()["points"]
    assert history[-1]["evidence_to_date"]["rows"] == 14
    # the other user is untouched
    assert {t["topic"] for t in get(env, "/learning/mastery", user_id=2).json()["topics"]} == {"Other Users Topic"}


# ------------------------------------------------------------- suggestions

def test_suggestions_that_rested_on_deleted_evidence_expire(env):
    seed(env)
    env.login(1)
    pending = {s["topic"]: s for s in env.client.get("/learning/adaptive/suggestions").json()["suggestions"]}
    assert set(pending) == {"Only In C1", "Only In C2"}
    c2_suggestion = pending["Only In C2"]["suggestion_id"]

    assert delete(env, "c1").status_code == 200
    env.login(1)
    states = {s["suggestion_id"]: s for s in env.client.get(
        "/learning/adaptive/suggestions", params={"status": "all", "refresh": "false"}).json()["suggestions"]}
    assert states[pending["Only In C1"]["suggestion_id"]]["status"] == "expired"
    assert states[c2_suggestion]["status"] == "pending"                       # still true: same evidence
    still = env.client.get("/learning/adaptive/suggestions", params={"refresh": "false"}).json()["suggestions"]
    assert [s["topic"] for s in still] == ["Only In C2"]


def test_decided_suggestions_are_not_rewritten_by_a_deletion(env):
    seed(env)
    env.login(1)
    s = {x["topic"]: x for x in env.client.get("/learning/adaptive/suggestions").json()["suggestions"]}["Only In C1"]
    env.client.post(f"/learning/adaptive/suggestions/{s['suggestion_id']}/respond", json={"decision": "accept"})
    assert delete(env, "c1").status_code == 200
    env.login(1)
    kept = env.client.get(f"/learning/adaptive/suggestions/{s['suggestion_id']}").json()
    assert kept["status"] == "accepted" and kept["applied_styles"] == s["recommended_styles"]
    prefs = env.client.get("/learning/adaptive/preferences").json()["preferences"]
    assert [p["topic"] for p in prefs] == ["Only In C1"]


def test_a_failing_suggestion_refresh_does_not_fail_the_deletion(env, monkeypatch, capsys):
    seed(env)

    def boom(db, user_id):
        raise RuntimeError("refresh broke")

    monkeypatch.setattr(env.app_module, "refresh_for_user", boom)
    r = delete(env, "c1")
    assert r.status_code == 200 and r.json()["success"] is True
    assert snapshot(env)["evidence.u1"] == 14 and "refresh broke" in capsys.readouterr().out
    # nothing is lost: the next suggestions request brings them up to date
    env.login(1)
    assert [s["topic"] for s in env.client.get("/learning/adaptive/suggestions").json()["suggestions"]] == ["Only In C2"]


def test_deleting_a_chat_does_not_invent_suggestions_for_unrelated_users(env):
    seed(env)
    delete(env, "c1")
    env.login(2)
    assert env.client.get("/learning/adaptive/suggestions", params={"refresh": "false"}).json()["suggestions"] == []
