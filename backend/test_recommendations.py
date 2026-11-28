"""Phase 2.3: explainable, deterministic revision recommendations.

    python -m pytest test_recommendations.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env  # noqa: E402
from progress_test_support import DAY, GOOD, STRUGGLING, STRUGGLING_EARLY, add_many, freeze, get  # noqa: E402

STRONG = [(0, "s1", 1), (0.1, "s2", 1), (0.2, "s3", 1), (48, "s4", 1), (48.1, "s5", 1),
          (120, "s6", 1), (120.1, "s7", 1), (170, "s8", 1), (170.1, "s9", 1)]
MIDDLING = [(0, "m1", 1), (0.1, "m2", 0), (0.2, "m3", 0), (0.3, "m4", 1),
            (48, "m5", 0), (48.1, "m6", 1), (120, "m7", 0), (120.1, "m8", 1)]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    e = make_env(tmp_path, monkeypatch)
    e.pdf("c1")
    return e


def recs(env, **params):
    r = get(env, "/learning/recommendations", **params)
    assert r.status_code == 200, r.text
    return r.json()


def by(body, kind):
    return [r for r in body["recommendations"] if r["type"] == kind]


def test_repeated_difficulty_is_the_top_recommendation(env, monkeypatch):
    add_many(env, "Hard Topic", STRUGGLING)
    add_many(env, "Fine Topic", GOOD)
    freeze(monkeypatch, 10 * DAY)
    body = recs(env)
    first = body["recommendations"][0]
    assert first["type"] == "repeated_difficulty" and first["topic"] == "Hard Topic" and first["priority"] == "high"
    assert first["evidence"]["suggested_styles"] == ["step_by_step", "examples"]
    assert first["evidence"]["evidence_level"] == "confirmed" and first["confidence"] in ("low", "medium", "high")
    assert any("not an isolated mistake" in r for r in first["reasons"]) and first["suggested_actions"]
    assert not by(body, "needs_revision")                    # no duplicate for the same topic
    assert body["summary"]["repeated_difficulty"] == 1


def test_needs_revision_for_low_mastery_without_repeated_difficulty(env, monkeypatch):
    add_many(env, "Middling", MIDDLING)             # 50% accuracy: not "repeated difficulty", but below proficient
    freeze(monkeypatch, 10 * DAY)
    [r] = by(recs(env), "needs_revision")
    assert r["topic"] == "Middling" and r["evidence"]["mastery"] < 60 and "below proficient" in r["reasons"][0]
    assert r["priority"] in ("high", "medium") and r["confidence"] != "none"
    assert not by(recs(env), "repeated_difficulty")


def test_improving_ready_for_advanced_and_spaced_revision(env, monkeypatch):
    add_many(env, "Strong", STRONG)                              # last activity on day 7
    add_many(env, "Rusty", [(h + 20 * 24 - 20 * 24, i, s) for h, i, s in GOOD])   # solid, then left alone
    freeze(monkeypatch, 8 * DAY)
    body = recs(env)
    ready = by(body, "ready_for_advanced")
    assert [r["topic"] for r in ready] == ["Strong"] and ready[0]["priority"] == "low"
    assert ready[0]["confidence"] in ("medium", "high")
    assert "Strong" not in [r["topic"] for r in by(body, "spaced_revision")]

    freeze(monkeypatch, 30 * DAY)                                # three weeks later: due for a refresher
    body = recs(env)
    spaced = {r["topic"]: r for r in by(body, "spaced_revision")}
    assert set(spaced) == {"Strong", "Rusty"}
    assert spaced["Strong"]["evidence"]["revision_interval_days"] == 14 and spaced["Strong"]["evidence"]["days_since_activity"] >= 14
    assert spaced["Rusty"]["evidence"]["revision_interval_days"] == 7
    assert not by(body, "ready_for_advanced")                   # refresh before moving on


def test_improving_topics_are_celebrated_with_measured_evidence(env, monkeypatch):
    add_many(env, "Climbing", MIDDLING)
    add_many(env, "Climbing", [(20 * DAY + o + 0.1 * k, f"n{o}{k}", 1) for o in (0, 48, 96) for k in range(3)])
    freeze(monkeypatch, 45 * DAY)         # the 30-day period starts on day 15
    body = recs(env)
    [r] = by(body, "improving")
    assert r["topic"] == "Climbing" and r["priority"] == "low" and r["evidence"]["trend"] == "improving"
    assert "Mastery went from" in r["reasons"][0]


def test_declining_topic_needs_revision_even_if_still_proficient(env, monkeypatch):
    add_many(env, "Slipping", [(h, i, 1) for h, i, _ in GOOD])
    add_many(env, "Slipping", [(20 * DAY + o + 0.1 * k, f"n{o}{k}", 0 if k else 1) for o in (0, 48, 96) for k in range(3)])
    freeze(monkeypatch, 45 * DAY)         # the 30-day period starts on day 15
    body = recs(env)
    revision = by(body, "needs_revision")
    assert [r["topic"] for r in revision] == ["Slipping"] and revision[0]["priority"] == "high"
    assert any("decline" in x for x in revision[0]["reasons"])


def test_insufficient_evidence_gets_no_verdict_only_what_is_missing(env, monkeypatch):
    add_many(env, "Thin", [(0, "t1", 0), (0.1, "t2", 0)])
    freeze(monkeypatch, 10 * DAY)
    body = recs(env)
    assert [r["type"] for r in body["recommendations"]] == ["needs_more_evidence"]
    r = body["recommendations"][0]
    assert r["evidence"]["mastery"] is None and r["evidence"]["status"] == "insufficient_data"
    assert len(r["reasons"]) == 3 and "No score is shown" in r["suggested_actions"][0]
    assert r["confidence"] == "none" and r["priority"] == "low"


def test_preliminary_difficulty_is_flagged_as_such(env, monkeypatch):
    add_many(env, "Early", STRUGGLING_EARLY)
    freeze(monkeypatch, 10 * DAY)
    [r] = by(recs(env), "repeated_difficulty")
    assert r["evidence"]["evidence_level"] == "preliminary" and r["evidence"]["status"] == "insufficient_data"
    assert any("preliminary" in x for x in r["reasons"])


def test_the_same_evidence_always_gives_the_same_recommendations(env, monkeypatch):
    for name, spec in (("B Topic", STRUGGLING), ("A Topic", STRUGGLING), ("C Topic", MIDDLING), ("D Topic", STRONG)):
        add_many(env, name, spec)
    freeze(monkeypatch, 10 * DAY)
    first, second = recs(env), recs(env)
    first.pop("generated_at"), second.pop("generated_at")
    assert first == second
    order = [(r["type"], r["topic"]) for r in first["recommendations"]]
    assert order[:2] == [("repeated_difficulty", "A Topic"), ("repeated_difficulty", "B Topic")]   # ties: by name
    priorities = [r["priority"] for r in first["recommendations"]]
    assert priorities == sorted(priorities, key=["high", "medium", "low"].index)


def test_no_evidence_no_recommendations(env, monkeypatch):
    freeze(monkeypatch, 10 * DAY)
    body = recs(env)
    assert body["recommendations"] == [] and body["summary"] == {}


def test_recommendations_follow_the_scope_and_isolation(env, monkeypatch):
    env.pdf("c1", "B.pdf")
    env.pdf("c9", user_id=2)
    add_many(env, "Doc A Topic", STRUGGLING, document="Notes.pdf")
    add_many(env, "Doc B Topic", STRUGGLING, document="B.pdf")
    add_many(env, "Other Users Topic", STRUGGLING, user_id=2, chat="c9")
    freeze(monkeypatch, 10 * DAY)
    assert {r["topic"] for r in recs(env)["recommendations"]} == {"Doc A Topic", "Doc B Topic"}
    scoped = recs(env, chat_id="c1", document="B.pdf")
    assert {r["topic"] for r in scoped["recommendations"]} == {"Doc B Topic"}
    assert scoped["scope"] == {"type": "document", "chat_id": "c1", "document": "B.pdf"}
    assert get(env, "/learning/recommendations", chat_id="c9").status_code == 404
    assert "Other Users Topic" not in str(recs(env))
    assert {r["topic"] for r in recs(env, user_id=2)["recommendations"]} == {"Other Users Topic"}


def test_recommendations_never_come_from_a_preference(env, monkeypatch):
    add_many(env, "Strong", GOOD)
    freeze(monkeypatch, 10 * DAY)
    base = recs(env)["recommendations"]
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": "Strong", "styles": ["simpler", "step_by_step"]})
    assert recs(env)["recommendations"] == base


def test_dashboard_embeds_the_same_recommendations(env, monkeypatch):
    add_many(env, "Hard Topic", STRUGGLING)
    freeze(monkeypatch, 10 * DAY)
    dash = get(env, "/learning/progress/dashboard", period="all").json()
    assert dash["recommendations"] == recs(env)["recommendations"]
    assert dash["attention"][0]["topic"] == "Hard Topic"
    assert dash["adaptation"] == {"pending_suggestions": 0, "topic_preferences": 0}
    get(env, "/learning/adaptive/suggestions")
    assert get(env, "/learning/progress/dashboard", period="all").json()["adaptation"]["pending_suggestions"] == 1
