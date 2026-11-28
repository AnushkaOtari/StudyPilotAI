"""Phase 2.3: the adaptive learning engine.

Real code under test: learning/adaptation_*.py, learning/adaptive_explain.py,
routes/adaptive.py, and the optional `adaptation` extension of rag/qa.py and
rag/rag_pipeline.py. Gemini is the recording fake from citation_test_support
(it sees the real prompt); retrieval, FAISS, citations are the real code.

    python -m pytest test_adaptive_learning.py -v
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from citation_test_support import GEMINI, context_blocks, faithful_model  # noqa: E402
from learning_test_support import CELLS, make_env  # noqa: E402
from progress_test_support import (  # noqa: E402
    DAY, GOOD, IMMEDIATE, SIGNAL, STRUGGLING, STRUGGLING_EARLY, add, add_many, at, freeze, get,
    topic_id_of,
)

NOT_FOUND = "I couldn't find this information in the uploaded notes."
TOPIC = "Cell Biology"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


def suggestions(env, user_id=1, **params):
    r = get(env, "/learning/adaptive/suggestions", user_id=user_id, **params)
    assert r.status_code == 200, r.text
    return r.json()["suggestions"]


def respond(env, sid, decision, user_id=1, **body):
    env.login(user_id)
    return env.client.post(f"/learning/adaptive/suggestions/{sid}/respond", json={"decision": decision, **body})


def struggling_env(env, monkeypatch, spec=STRUGGLING, topic=TOPIC, now=10 * DAY, **kw):
    env.pdf("c1")
    add_many(env, topic, spec, **kw)
    freeze(monkeypatch, now)


# ---------------------------------------------------------- decision thresholds

def test_repeated_difficulty_creates_an_explainable_suggestion(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    assert s["pattern"] == "repeated_difficulty" and s["status"] == "pending"
    assert s["evidence_level"] == "confirmed" and s["topic"] == TOPIC
    assert s["recommended_styles"] == ["step_by_step", "examples"]       # no sign the basics are shaky
    assert s["metrics"]["distinct_items"] == 6 and s["metrics"]["failing_occasions"] == 3
    text = " ".join(s["reasons"])
    assert "6 distinct questions" in text and "not an isolated mistake" in text and "mastery engine agrees" in text
    assert "never lowers your mastery" in s["note"]


def test_thin_evidence_gets_a_preliminary_suggestion_and_says_so(env, monkeypatch):
    struggling_env(env, monkeypatch, STRUGGLING_EARLY)
    [s] = suggestions(env)
    assert s["evidence_level"] == "preliminary" and s["confidence"] == "low"
    assert s["metrics"]["mastery_status"] == "insufficient_data" and s["metrics"]["mastery"] is None
    assert any("preliminary" in r for r in s["reasons"])


@pytest.mark.parametrize("label,spec", [
    ("three wrong answers (below the minimum item count)",
     [(0, "q1", 0), (48, "q2", 0), (120, "q3", 0)]),
    ("four wrong answers in one sitting (one occasion, not repeated)",
     [(0, "q1", 0), (0.1, "q2", 0), (0.2, "q3", 0), (0.3, "q4", 0)]),
    ("one wrong answer among many right ones", GOOD[:7] + [(120.1, "q8", 1)] + [(121, "q9", 0)]),
    ("accuracy exactly at the threshold",
     [(0, "q1", 0), (0.1, "q2", 1), (48, "q3", 0), (48.1, "q4", 1), (120, "q5", 0), (120.1, "q6", 1)]),
])
def test_isolated_mistakes_do_not_trigger_adaptation(env, monkeypatch, label, spec):
    struggling_env(env, monkeypatch, spec)
    assert suggestions(env) == [], label


def test_a_student_who_recovered_gets_no_suggestion(env, monkeypatch):
    struggling_env(env, monkeypatch, STRUGGLING + [
        (200, "r1", 1), (200.1, "r2", 1), (260, "r3", 1), (260.1, "r4", 1),
        (320, "r5", 1), (320.1, "r6", 1), (380, "r7", 1), (380.1, "r8", 1)], now=30 * DAY)
    assert suggestions(env) == []


def test_difficulty_signals_alone_never_trigger_adaptation(env, monkeypatch):
    env.pdf("c1")
    for i in range(10):
        add(env, TOPIC, i * 5, f"sig{i}", None, etype=SIGNAL)
    freeze(monkeypatch, 10 * DAY)
    assert suggestions(env) == []
    # ... and real evidence plus signals judges the evidence, not the signals
    add_many(env, TOPIC, GOOD)
    assert suggestions(env) == []


def test_other_patterns(env, monkeypatch):
    env.pdf("c1")
    # retention decay: learned it (accuracy fine) but later sittings do not hold up
    add_many(env, "Retention", [(0.01 * i, f"a{i}", 1) for i in range(8)]
             + [(48, "b1", 0), (48.1, "b2", 0), (120, "b3", 0), (120.1, "b4", 0)])
    # inconsistent: accuracy fine, most sittings fail narrowly
    add_many(env, "Uneven", [(0.01 * i, f"a{i}", 1) for i in range(6)]
             + [(48, "b1", 1), (48.1, "b2", 0), (120, "b3", 1), (120.1, "b4", 0), (170, "b5", 1), (170.1, "b6", 0)])
    # ready for advanced work
    add_many(env, "Strong", [(0, "s1", 1), (0.1, "s2", 1), (0.2, "s3", 1), (48, "s4", 1), (48.1, "s5", 1),
                             (120, "s6", 1), (120.1, "s7", 1), (170, "s8", 1), (170.1, "s9", 1)])
    freeze(monkeypatch, 12 * DAY)
    got = {s["topic"]: s for s in suggestions(env)}
    assert got["Retention"]["pattern"] == "retention_decay"
    assert got["Retention"]["recommended_styles"] == ["revision", "practice"]
    assert got["Uneven"]["pattern"] == "inconsistent_performance"
    assert got["Uneven"]["recommended_styles"] == ["structured", "examples"]
    assert got["Strong"]["pattern"] == "ready_for_advanced"
    assert got["Strong"]["recommended_styles"] == ["advanced", "practice"]


# ------------------------------------------------ topic-specific style choice

def test_shaky_basics_get_simpler_language_but_hard_only_difficulty_does_not(env, monkeypatch):
    env.pdf("c1")
    add_many(env, "Basics", [(h, i, sc, "easy") for h, i, sc in STRUGGLING])
    add_many(env, "Reasoning", [(0, "e1", 1, "easy"), (0.1, "e2", 1, "easy"), (0.2, "h1", 0, "hard"),
                                (0.3, "h2", 0, "hard"), (48, "h3", 0, "hard"), (48.1, "h4", 0, "hard"),
                                (120, "h5", 0, "hard"), (120.1, "h6", 0, "hard")])
    freeze(monkeypatch, 10 * DAY)
    got = {s["topic"]: s for s in suggestions(env)}
    assert got["Basics"]["recommended_styles"] == ["simpler", "step_by_step", "analogy"]
    assert any("easy questions" in r for r in got["Basics"]["reasons"])
    assert got["Reasoning"]["recommended_styles"] == ["step_by_step", "examples"]
    assert any("not look like a basics problem" in r for r in got["Reasoning"]["reasons"])


def test_a_chosen_detailed_style_is_not_overridden_by_simpler(env, monkeypatch):
    env.pdf("c1")
    add_many(env, TOPIC, [(h, i, sc, "easy") for h, i, sc in STRUGGLING])
    freeze(monkeypatch, 10 * DAY)
    env.login(1)
    assert env.client.post("/learning/adaptive/preferences", json={"topic": TOPIC, "styles": ["detailed"]}).status_code == 200
    [s] = suggestions(env)
    assert "simpler" not in s["recommended_styles"] and "detailed" not in s["recommended_styles"]
    assert any("was your decision" in r for r in s["reasons"])


def test_styles_already_in_use_are_not_suggested_again(env, monkeypatch):
    struggling_env(env, monkeypatch)
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": TOPIC, "styles": ["step_by_step", "examples"]})
    [s] = suggestions(env)
    assert s["recommended_styles"] == ["revision", "practice"]
    assert any("already use the suggested style" in r for r in s["reasons"])
    env.client.put(f"/learning/adaptive/preferences/{s['topic_id']}",
                   json={"styles": ["step_by_step", "examples", "revision", "practice"]})
    assert suggestions(env, status="pending") == []          # nothing new left to offer


# ---------------------------------------------------- preferences (topic-specific)

def test_preferences_are_per_topic_and_manual(env, monkeypatch):
    freeze(monkeypatch, 1 * DAY)
    env.login(1)
    for topic, styles in (("Mathematics", ["simpler", "step_by_step"]), ("Operating Systems", ["detailed"]),
                          ("DBMS", ["examples"])):
        r = env.client.post("/learning/adaptive/preferences", json={"topic": topic, "styles": styles})
        assert r.status_code == 200, r.text
        assert r.json()["styles"] == styles and r.json()["source"] == "manual"
        assert "never treated as a sign of weakness" in r.json()["note"]
    prefs = {p["topic"]: p for p in env.client.get("/learning/adaptive/preferences").json()["preferences"]}
    assert prefs["Mathematics"]["style_labels"] == ["Simple language", "Step-by-step"]
    assert prefs["Operating Systems"]["styles"] == ["detailed"] and prefs["DBMS"]["styles"] == ["examples"]

    # same wording (case / spacing) is the same topic: updated, not duplicated
    r = env.client.post("/learning/adaptive/preferences", json={"topic": "  mathematics ", "styles": ["analogy"]})
    assert r.json()["topic_id"] == prefs["Mathematics"]["topic_id"] and r.json()["styles"] == ["analogy"]
    assert len(env.client.get("/learning/adaptive/preferences").json()["preferences"]) == 3

    tid = prefs["DBMS"]["topic_id"]
    assert env.client.put(f"/learning/adaptive/preferences/{tid}", json={"styles": ["structured", "practice"]}).json()["styles"] == ["structured", "practice"]
    assert env.client.delete(f"/learning/adaptive/preferences/{tid}").json() == {"topic_id": tid, "deleted": True}
    assert env.client.delete(f"/learning/adaptive/preferences/{tid}").status_code == 404
    assert len(env.client.get("/learning/adaptive/preferences").json()["preferences"]) == 2


@pytest.mark.parametrize("styles", [["nonsense"], ["simpler", "detailed"], ["simpler", "advanced"], [],
                                    ["step_by_step", "examples", "analogy", "structured", "revision"], "simpler", [1]])
def test_invalid_preferences_are_rejected(env, styles):
    env.login(1)
    assert env.client.post("/learning/adaptive/preferences", json={"topic": "Math", "styles": styles}).status_code == 422
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []


def test_invalid_preference_topics_and_bodies(env):
    env.login(1)
    for body in ({"topic": "", "styles": ["simpler"]}, {"topic": "!!!", "styles": ["simpler"]},
                 {"topic": "x" * 121, "styles": ["simpler"]}, {"styles": ["simpler"]},
                 {"topic": "Math", "styles": ["simpler"], "user_id": 2}):
        assert env.client.post("/learning/adaptive/preferences", json=body).status_code == 422, body


def test_preferences_are_private_and_ids_are_validated(env):
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": "Secret", "styles": ["simpler"]})
    mine = env.client.get("/learning/adaptive/preferences").json()["preferences"][0]["topic_id"]
    env.login(2)
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []
    assert env.client.put(f"/learning/adaptive/preferences/{mine}", json={"styles": ["detailed"]}).status_code == 404
    assert env.client.delete(f"/learning/adaptive/preferences/{mine}").status_code == 404
    for bad in ("nope", "0" * 32, "a" * 300):
        assert env.client.put(f"/learning/adaptive/preferences/{bad}", json={"styles": ["detailed"]}).status_code == 404
    env.login(1)
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"][0]["styles"] == ["simpler"]
    env.login(None)
    assert env.client.get("/learning/adaptive/preferences").status_code == 401


def test_a_preference_is_never_read_as_a_weakness(env, monkeypatch):
    env.pdf("c1")
    add_many(env, TOPIC, GOOD)
    freeze(monkeypatch, 10 * DAY)
    before = get(env, "/learning/progress/topics", period="all").json()["topics"][0]
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": TOPIC, "styles": ["simpler", "step_by_step"]})
    after = get(env, "/learning/progress/topics", period="all").json()["topics"][0]
    for key in ("mastery", "level", "confidence", "dimensions", "evidence"):
        assert before[key] == after[key], key
    assert suggestions(env) == []
    assert get(env, "/learning/progress/attention", period="all").json()["topics"] == []
    recs = get(env, "/learning/recommendations").json()["recommendations"]
    assert not [r for r in recs if r["type"] in ("repeated_difficulty", "needs_revision")]


def test_styles_catalogue(env):
    body = get(env, "/learning/adaptive/styles").json()
    ids = {s["id"] for s in body["styles"]}
    assert ids == {"simpler", "detailed", "advanced", "step_by_step", "examples", "analogy", "structured",
                   "revision", "practice"} and body["max_per_topic"] == 4


# ------------------------------------------------- suggestion workflow / lifecycle

def test_suggestions_are_idempotent_and_follow_the_evidence(env, monkeypatch):
    struggling_env(env, monkeypatch)
    first = suggestions(env)
    assert len(first) == 1 and get(env, "/learning/adaptive/suggestions").json()["created"] == 0
    assert suggestions(env)[0]["suggestion_id"] == first[0]["suggestion_id"]
    assert len(suggestions(env, status="all")) == 1

    add(env, TOPIC, 9 * DAY, "q9", 0)           # newer evidence: the old suggestion is superseded
    new = suggestions(env)
    assert len(new) == 1 and new[0]["suggestion_id"] != first[0]["suggestion_id"]
    old = next(s for s in suggestions(env, status="all") if s["suggestion_id"] == first[0]["suggestion_id"])
    assert old["status"] == "superseded"
    assert env.client.post(f"/learning/adaptive/suggestions/{old['suggestion_id']}/respond",
                           json={"decision": "accept"}).status_code == 409

    for i in range(8):                         # the student recovers: the pending one expires
        add(env, TOPIC, 12 * DAY + i * 6, f"ok{i}", 1)
    assert suggestions(env) == []
    assert {s["status"] for s in suggestions(env, status="all")} == {"superseded", "expired"}


def test_refresh_false_only_reads(env, monkeypatch):
    struggling_env(env, monkeypatch)
    assert suggestions(env, refresh="false") == []
    assert suggestions(env) != []


def test_accepting_a_suggestion_records_the_choice_and_sets_the_preference(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    r = respond(env, s["suggestion_id"], "accept")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["duplicate"] is False and body["suggestion"]["status"] == "accepted"
    assert body["suggestion"]["applied_styles"] == ["step_by_step", "examples"]
    assert body["preference"]["styles"] == ["step_by_step", "examples"] and body["preference"]["source"] == "suggestion"
    base = body["suggestion"]["baseline"]
    assert base["decided_at"] == at(10 * DAY).isoformat() and base["distinct_items"] == 6 and base["accuracy"] == 16.7
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"][0]["suggestion_id"] == s["suggestion_id"]
    # mastery was not touched by the choice
    assert get(env, "/learning/progress/topics", period="all").json()["topics"][0]["evidence"]["distinct_items"] == 6


def test_accepting_only_some_of_the_suggested_styles(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    assert respond(env, s["suggestion_id"], "accept", styles=["detailed"]).status_code == 422   # not suggested
    assert respond(env, s["suggestion_id"], "accept", styles=["bogus"]).status_code == 422
    r = respond(env, s["suggestion_id"], "accept", styles=["examples"])
    assert r.json()["preference"]["styles"] == ["examples"]


def test_accepting_merges_with_existing_preferences(env, monkeypatch):
    struggling_env(env, monkeypatch)
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": TOPIC, "styles": ["analogy", "structured"]})
    [s] = suggestions(env)
    r = respond(env, s["suggestion_id"], "accept")
    assert r.json()["preference"]["styles"] == ["analogy", "structured", "step_by_step", "examples"]


def test_keeping_the_current_approach_is_recorded_and_changes_nothing(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    r = respond(env, s["suggestion_id"], "keep_current")
    body = r.json()
    assert r.status_code == 200 and body["suggestion"]["status"] == "declined"
    assert body["suggestion"]["decision"] == "keep_current" and body["preference"] is None
    assert body["suggestion"]["applied_styles"] is None and body["suggestion"]["baseline"]["distinct_items"] == 6
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []
    assert respond(env, s["suggestion_id"], "keep_current", styles=["examples"]).status_code in (200, 422)


def test_duplicate_and_conflicting_decisions(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    sid = s["suggestion_id"]
    assert respond(env, sid, "accept").json()["duplicate"] is False
    again = respond(env, sid, "accept")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert respond(env, sid, "keep_current").status_code == 409
    assert len(env.client.get("/learning/adaptive/preferences").json()["preferences"]) == 1
    for bad in ({"decision": "maybe"}, {}, {"decision": "accept", "extra": 1}, {"decision": "accept", "styles": []}):
        env.login(1)
        assert env.client.post(f"/learning/adaptive/suggestions/{sid}/respond", json=bad).status_code == 422


def test_losing_a_decision_race_is_a_409_not_a_double_decision(env, monkeypatch):
    from learning import adaptation_service as svc

    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    a, b = env.Session(), env.Session()
    stale = svc.get_suggestion(a, user_id=1, suggestion_id=s["suggestion_id"])     # session A still sees "pending"
    assert stale.status == "pending"
    won, dup = svc.respond(b, user_id=1, suggestion_id=s["suggestion_id"], decision="keep_current",
                           topic_baseline={}, now=at(10 * DAY))
    assert not dup and won.decision == "keep_current"
    with pytest.raises(svc.AdaptiveError) as lost:
        svc.respond(a, user_id=1, suggestion_id=s["suggestion_id"], decision="accept",
                    topic_baseline={}, now=at(10 * DAY))
    assert lost.value.status_code == 409
    same, dup = svc.respond(a, user_id=1, suggestion_id=s["suggestion_id"], decision="keep_current",
                            topic_baseline={}, now=at(10 * DAY))
    assert dup and same.decision == "keep_current"
    a.close(), b.close()
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []


def test_unique_trigger_prevents_duplicate_suggestions(env, monkeypatch):
    from learning.models import AdaptationSuggestion
    from sqlalchemy.exc import IntegrityError

    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    db = env.Session()
    row = db.get(AdaptationSuggestion, s["suggestion_id"])
    clone = AdaptationSuggestion(
        id="f" * 32, user_id=row.user_id, topic_id=row.topic_id, pattern=row.pattern, status="pending",
        evidence_level="confirmed", confidence="low", recommended_styles="[]", reasons="[]", metrics="{}",
        trigger_key=row.trigger_key, created_at=at(1))
    db.add(clone)
    with pytest.raises(IntegrityError):
        db.commit()
    db.close()


def test_cooldown_after_a_decision(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    respond(env, s["suggestion_id"], "keep_current")
    add_many(env, TOPIC, [(11 * DAY, "n1", 0), (11 * DAY + 0.1, "n2", 0)])
    freeze(monkeypatch, 12 * DAY)
    assert suggestions(env) == []                       # decided 2 days ago: leave the student alone
    add_many(env, TOPIC, [(25 * DAY, "n3", 0), (25 * DAY + 0.1, "n4", 0)])
    freeze(monkeypatch, 26 * DAY)                      # 16 days after the decision
    assert len(suggestions(env)) == 1


def test_suggestion_ownership_and_ids(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    sid = s["suggestion_id"]
    assert suggestions(env, user_id=2) == []
    env.pdf("c2", user_id=2)
    for method, url, body in (("get", f"/learning/adaptive/suggestions/{sid}", None),
                              ("post", f"/learning/adaptive/suggestions/{sid}/respond", {"decision": "accept"}),
                              ("post", f"/learning/adaptive/suggestions/{sid}/preview", {"chat_id": "c2"}),
                              ("get", f"/learning/adaptive/suggestions/{sid}/evaluation", None)):
        env.login(2)
        r = getattr(env.client, method)(url, **({} if body is None else {"json": body}))
        assert r.status_code == 404, url
    for bad in ("nope", "0" * 32):
        assert respond(env, bad, "accept").status_code == 404
    assert get(env, f"/learning/adaptive/suggestions/{sid}").json()["status"] == "pending"


def test_another_users_evidence_never_causes_my_suggestion(env, monkeypatch):
    env.pdf("c1", user_id=2)
    add_many(env, TOPIC, STRUGGLING, user_id=2)
    freeze(monkeypatch, 10 * DAY)
    assert suggestions(env, user_id=1) == [] and len(suggestions(env, user_id=2)) == 1


# --------------------------------------------------- personalised explanations

NOTES = CELLS


def explain_env(env, monkeypatch, responder=None):
    env.upload("c1", "Notes.pdf", NOTES)
    freeze(monkeypatch, 10 * DAY)
    GEMINI.responder = responder or faithful_model("ATP", answer="Mitochondria make ATP.")


def explain(env, user_id=1, **body):
    env.login(user_id)
    body.setdefault("chat_id", "c1")
    return env.client.post("/learning/adaptive/explain", json=body)


def test_explanation_uses_the_existing_rag_pipeline_and_keeps_citations(env, monkeypatch):
    explain_env(env, monkeypatch)
    q = "What does the mitochondria produce through cellular respiration?"
    asked = env.ask(q, "c1")
    env.rp._chat_histories.clear()

    r = explain(env, topic=TOPIC, question=q, styles=["step_by_step"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "Mitochondria make ATP." and body["grounded"] is True
    assert body["citations"] == asked["citations"] and body["citations"], "same validated citations as /ask"
    assert body["sources"] == asked["sources"] == ["Notes.pdf"]
    # the real context, labelled for this request, reached Gemini
    prompt = GEMINI.prompts[-1]
    blocks = context_blocks(prompt)
    assert blocks and all(label.startswith("S") for label, _, _ in blocks)
    assert "ATP" in " ".join(text for _, _, text in blocks)
    assert body["styles"] == {"applied": ["step_by_step"], "labels": ["Step-by-step"], "source": "explicit"}


def test_prompt_carries_the_styles_and_forbids_judging_mastery(env, monkeypatch):
    explain_env(env, monkeypatch)
    explain(env, topic=TOPIC, styles=["simpler", "analogy"])
    prompt = GEMINI.prompts[-1]
    assert "PERSONALIZED TEACHING GUIDANCE" in prompt
    assert "Use plain, everyday language" in prompt and "real-world analogy" in prompt
    assert "Do not state, estimate or comment on mastery" in prompt
    assert "Facts must come only from the CURRENT PDF CONTEXT" in prompt
    assert "I couldn't find this information in the uploaded notes." in prompt           # grounding rule intact
    assert "SOURCE_REFS" in prompt                                                       # citation protocol intact
    assert "No special teaching approach" not in prompt
    assert "Explain the topic 'Cell Biology' from my notes." in prompt


def test_the_plain_ask_endpoint_and_prompt_are_unchanged(env, monkeypatch):
    explain_env(env, monkeypatch)
    env.ask("What does the mitochondria produce through cellular respiration?", "c1")
    assert "PERSONALIZED TEACHING GUIDANCE" not in GEMINI.prompts[-1]
    from rag import qa

    legacy = qa._build_prompt("q?", "ctx", [], "normal", include_source_refs=True)
    assert "PERSONALIZED" not in legacy
    assert "Explain clearly and naturally.\n\n\nRULES:" in legacy          # byte-for-byte the old layout
    guided = qa._build_prompt("q?", "ctx", [], "normal", include_source_refs=True, teaching_guidance="G")
    assert guided.replace("\nPERSONALIZED TEACHING GUIDANCE:\nG\n", "") == legacy


def test_topic_specific_preferences_drive_the_explanations(env, monkeypatch):
    explain_env(env, monkeypatch)
    env.login(1)
    for topic, styles in (("Mathematics", ["simpler", "step_by_step"]), ("Operating Systems", ["detailed"]),
                          ("DBMS", ["examples"])):
        env.client.post("/learning/adaptive/preferences", json={"topic": topic, "styles": styles})

    seen = {}
    for topic in ("Mathematics", "Operating Systems", "DBMS", "Unrelated"):
        r = explain(env, topic=topic)
        assert r.status_code == 200
        seen[topic] = (r.json()["styles"], GEMINI.prompts[-1])
    assert seen["Mathematics"][0] == {"applied": ["simpler", "step_by_step"], "labels": ["Simple language", "Step-by-step"], "source": "preference"}
    assert "Use plain, everyday language" in seen["Mathematics"][1] and "numbered steps" in seen["Mathematics"][1]
    assert "thorough, technically complete" in seen["Operating Systems"][1] and "numbered steps" not in seen["Operating Systems"][1]
    assert "worked example" in seen["DBMS"][1] and "everyday language" not in seen["DBMS"][1]
    assert seen["Unrelated"][0]["source"] == "default" and "No special teaching approach" in seen["Unrelated"][1]


def test_explicit_styles_override_the_saved_preference(env, monkeypatch):
    explain_env(env, monkeypatch)
    env.login(1)
    env.client.post("/learning/adaptive/preferences", json={"topic": TOPIC, "styles": ["detailed"]})
    body = explain(env, topic=TOPIC, styles=["simpler"]).json()
    assert body["styles"]["applied"] == ["simpler"] and body["styles"]["source"] == "explicit"
    assert "thorough, technically complete" not in GEMINI.prompts[-1]
    assert explain(env, topic=TOPIC).json()["styles"]["source"] == "preference"


def test_explanation_sees_mastery_only_as_background_and_returns_backend_figures(env, monkeypatch):
    env.upload("c1", "Notes.pdf", NOTES)
    add_many(env, TOPIC, STRUGGLING)
    freeze(monkeypatch, 10 * DAY)
    GEMINI.responder = faithful_model("ATP")
    body = explain(env, topic=TOPIC, styles=["step_by_step"]).json()
    ctx = body["learning_context"]
    assert ctx["status"] == "ok" and ctx["mastery"] is not None and "does not assess mastery" in ctx["note"]
    prompt = GEMINI.prompts[-1]
    assert f"{ctx['mastery']:g}" not in prompt.split("PERSONALIZED TEACHING GUIDANCE:")[1].split("RULES:")[0]
    assert "'beginner'" in prompt                       # a level to pitch at, not a score
    assert "found this topic hard repeatedly" not in prompt   # only a suggestion's pattern adds that


def test_explaining_by_topic_id_and_unknown_ids(env, monkeypatch):
    explain_env(env, monkeypatch)
    add_many(env, TOPIC, GOOD)
    tid = topic_id_of(env, TOPIC)
    r = explain(env, topic_id=tid)
    assert r.status_code == 200 and r.json()["topic_id"] == tid
    for bad in ("nope", "0" * 32):
        assert explain(env, topic_id=bad).status_code == 404
    for body in ({}, {"topic": TOPIC, "topic_id": tid}, {"topic": ""}, {"topic": "!!!"}, {"topic": TOPIC, "styles": ["bogus"]},
                 {"topic": TOPIC, "styles": ["simpler", "detailed"]}, {"topic": TOPIC, "extra": 1}):
        assert explain(env, **body).status_code in (422,), body


def test_explanation_access_rules(env, monkeypatch):
    explain_env(env, monkeypatch)
    env.pdf("c9", user_id=2)
    assert explain(env, topic=TOPIC, chat_id="c9").status_code == 404            # another user's chat
    assert explain(env, topic=TOPIC, chat_id="missing").status_code == 404
    assert explain(env, topic=TOPIC, chat_id="../x").status_code in (400, 404, 422)
    assert explain(env, topic=TOPIC, document="Other.pdf").status_code == 404
    assert explain(env, topic=TOPIC, document="../Notes.pdf").status_code == 400
    assert explain(env, topic=TOPIC, document="Notes.pdf").status_code == 200
    assert explain(env, user_id=2, topic=TOPIC, chat_id="c1").status_code == 404   # user 2 has no chat c1
    env.login(None)
    assert env.client.post("/learning/adaptive/explain", json={"chat_id": "c1", "topic": TOPIC}).status_code == 401


def test_no_indexed_documents_and_model_failures(env, monkeypatch):
    env.pdf("c1")                                    # a chat folder with a PDF that was never indexed
    freeze(monkeypatch, 10 * DAY)
    assert explain(env, topic=TOPIC).status_code == 409
    env.upload("c2", "Notes.pdf", NOTES)

    def boom(prompt):
        raise RuntimeError("model down")

    GEMINI.responder = boom
    r = explain(env, topic=TOPIC, chat_id="c2")
    assert r.status_code == 502 and "model down" not in r.text
    from learning.models import AdaptiveExplanation

    db = env.Session()
    assert db.query(AdaptiveExplanation).count() == 0
    db.close()


def test_answer_not_in_the_notes_is_flagged_and_cannot_be_checked(env, monkeypatch):
    explain_env(env, monkeypatch, responder=lambda p: f"{NOT_FOUND}\nSOURCE_REFS: NONE")
    body = explain(env, topic="Quantum Gravity", styles=["analogy"]).json()
    assert body["grounded"] is False and body["citations"] == []
    assert body["understanding_check"]["available"] is False
    r = env.client.post(f"/learning/adaptive/explanations/{body['explanation_id']}/check", json={"result": "understood"})
    assert r.status_code == 409


def test_preview_changes_nothing(env, monkeypatch):
    env.upload("c1", "Notes.pdf", NOTES)
    add_many(env, TOPIC, STRUGGLING)
    freeze(monkeypatch, 10 * DAY)
    GEMINI.responder = faithful_model("ATP")
    [s] = suggestions(env)
    rows_before = len(env.rows())
    history_before = {k: list(v) for k, v in env.rp._chat_histories.items()}

    env.login(1)
    r = env.client.post(f"/learning/adaptive/suggestions/{s['suggestion_id']}/preview", json={"chat_id": "c1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"] is True and body["styles"]["applied"] == s["recommended_styles"] and body["styles"]["source"] == "suggestion"
    assert body["suggestion"]["pattern"] == "repeated_difficulty" and body["suggestion"]["reasons"]
    assert body["understanding_check"]["available"] is False
    assert "numbered steps" in GEMINI.prompts[-1] and "found this topic hard repeatedly" in GEMINI.prompts[-1]

    assert len(env.rows()) == rows_before                                       # no learning evidence
    assert env.rp._chat_histories == history_before                             # chat history untouched
    assert env.client.get("/learning/adaptive/preferences").json()["preferences"] == []
    assert get(env, f"/learning/adaptive/suggestions/{s['suggestion_id']}").json()["status"] == "pending"
    assert env.client.post(f"/learning/adaptive/explanations/{body['explanation_id']}/check",
                           json={"result": "understood"}).status_code == 409    # a preview cannot be checked

    respond(env, s["suggestion_id"], "accept")                                  # decided: nothing left to preview
    env.login(1)
    assert env.client.post(f"/learning/adaptive/suggestions/{s['suggestion_id']}/preview", json={"chat_id": "c1"}).status_code == 409


def test_a_real_explanation_joins_the_chat_history_only_when_not_a_preview(env, monkeypatch):
    explain_env(env, monkeypatch)
    explain(env, topic=TOPIC)
    [history] = env.rp._chat_histories.values()
    assert len(history) == 1 and TOPIC in history[0]["question"]


# ------------------------------------------------- immediate understanding checks

def test_immediate_check_is_identifiable_evidence_that_never_counts_toward_mastery(env, monkeypatch):
    env.upload("c1", "Notes.pdf", NOTES)
    add_many(env, TOPIC, GOOD)
    freeze(monkeypatch, 10 * DAY)
    GEMINI.responder = faithful_model("ATP")
    before = get(env, "/learning/mastery").json()["topics"][0]
    body = explain(env, topic=TOPIC, styles=["examples"]).json()
    assert body["understanding_check"]["available"] is True

    env.login(1)
    url = f"/learning/adaptive/explanations/{body['explanation_id']}/check"
    r = env.client.post(url, json={"result": "understood"})
    assert r.status_code == 200 and r.json() == {
        "explanation_id": body["explanation_id"], "outcome": "understood", "recorded": True,
        "counts_toward_mastery": False, "note": r.json()["note"]}

    [row] = [x for x in env.rows() if x.evidence_type == "adaptive_check"]
    assert (row.source, row.session_id, row.item_key, row.topic, row.score, row.outcome, row.chat_id, row.document) == (
        "chat", body["explanation_id"], "immediate_check", TOPIC, None, "understood", "c1", None)

    after = get(env, "/learning/mastery").json()["topics"][0]
    assert after["evidence"]["immediate_checks_ignored"] == 1 and before["evidence"]["immediate_checks_ignored"] == 0
    assert "1 immediate check(s)" in after["explanation"]
    for key in ("mastery", "dimensions", "confidence"):
        assert before[key] == after[key], key
    assert after["evidence"]["distinct_items"] == before["evidence"]["distinct_items"]
    assert after["evidence"]["skipped_ignored"] == before["evidence"]["skipped_ignored"]
    progress = get(env, "/learning/progress/topics", period="all").json()["topics"][0]
    assert progress["immediate_checks"] == {"total": 1, "understood": 1, "partial": 0, "not_understood": 0}


def test_many_immediate_checks_cannot_create_or_inflate_mastery(env, monkeypatch):
    env.pdf("c1")
    add_many(env, TOPIC, STRUGGLING_EARLY)                      # mastery cannot be computed yet
    for i in range(12):                                         # even if the score were set, the engine ignores the type
        add(env, TOPIC, 50 + i * 30, f"x{i}", 1.0, etype=IMMEDIATE)
    freeze(monkeypatch, 10 * DAY)
    t = get(env, "/learning/mastery").json()["topics"][0]
    assert t["status"] == "insufficient_data" and t["mastery"] is None
    assert t["evidence"]["immediate_checks_ignored"] == 12 and t["evidence"]["study_occasions"] == 2
    p = get(env, "/learning/progress/topics", period="all").json()["topics"][0]
    assert p["mastery"] is None and p["sufficiency"]["status"] == "insufficient"


def test_duplicate_and_invalid_checks(env, monkeypatch):
    explain_env(env, monkeypatch)
    body = explain(env, topic=TOPIC).json()
    url = f"/learning/adaptive/explanations/{body['explanation_id']}/check"
    env.login(1)
    assert env.client.post(url, json={"result": "understood"}).json()["recorded"] is True
    again = env.client.post(url, json={"result": "not_understood"})
    assert again.json() == {**again.json(), "recorded": False, "outcome": "understood"}     # first answer stands
    assert len([x for x in env.rows() if x.evidence_type == "adaptive_check"]) == 1
    for bad in ({"result": "great"}, {}, {"result": "understood", "score": 1}):
        assert env.client.post(url, json=bad).status_code == 422


def test_checks_are_private_and_need_a_live_chat(env, monkeypatch):
    explain_env(env, monkeypatch)
    eid = explain(env, topic=TOPIC).json()["explanation_id"]
    url = f"/learning/adaptive/explanations/{eid}/check"
    env.login(2)
    assert env.client.post(url, json={"result": "understood"}).status_code == 404
    for bad in ("nope", "0" * 32):
        env.login(1)
        assert env.client.post(f"/learning/adaptive/explanations/{bad}/check", json={"result": "understood"}).status_code == 404
    import shutil

    shutil.rmtree(env.tmp / "uploads" / "user_1" / "chat_c1")
    env.login(1)
    assert env.client.post(url, json={"result": "understood"}).status_code == 404
    assert [x for x in env.rows() if x.evidence_type == "adaptive_check"] == []


# ---------------------------------------------------------- evaluation

def accept_at_ten_days(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    assert respond(env, s["suggestion_id"], "accept").status_code == 200
    return s["suggestion_id"], s["topic_id"]


def use_adapted_explanation(env, topic_id, hours, styles=("step_by_step",), preview=False, found=True):
    from learning.models import AdaptiveExplanation

    db = env.Session()
    db.add(AdaptiveExplanation(
        id=os.urandom(16).hex(), user_id=1, topic_id=topic_id, chat_id="c1", document=None,
        styles=json.dumps(list(styles)), style_source="preference", suggestion_id=None,
        is_preview=preview, answer_found=found, created_at=at(hours)))
    db.commit()
    db.close()


def evaluation(env, sid, user_id=1):
    r = get(env, f"/learning/adaptive/suggestions/{sid}/evaluation", user_id=user_id)
    assert r.status_code == 200, r.text
    return r.json()["evaluation"]


def later_items(env, start, n_items, score, occasions=3, prefix="n"):
    for i in range(n_items):
        add(env, TOPIC, start + (i % occasions) * 30 + 0.1 * (i // occasions), f"{prefix}{i}", score)


def test_evaluation_improved_with_new_time_separated_evidence(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    later_items(env, 12 * DAY, 6, 1)
    freeze(monkeypatch, 20 * DAY)
    e = evaluation(env, sid)
    assert e["verdict"] == "improved" and e["accuracy"]["before"] == 16.7 and e["accuracy"]["after"] == 100.0
    assert e["accuracy"]["delta"] == 83.3 and e["accuracy"]["items_after"] == 6 and e["accuracy"]["occasions_after"] == 3
    assert e["evidence_nature"] == "association" and "not proof" in e["caveat"] and "association" in e["caveat"]
    assert e["usage"]["explanations_used"] == 1 and e["applied_styles"] == ["step_by_step", "examples"]
    assert e["mastery"]["before"] is not None and e["mastery"]["now"] is not None


def test_evaluation_other_verdicts(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    freeze(monkeypatch, 20 * DAY)
    later_items(env, 12 * DAY, 6, 1)
    assert evaluation(env, sid)["verdict"] == "not_applied"                   # no adapted explanation was ever used
    use_adapted_explanation(env, tid, 10 * DAY + 1, preview=True)             # previews are not use
    use_adapted_explanation(env, tid, 10 * DAY + 2, found=False)              # answers not in the notes are not use
    use_adapted_explanation(env, tid, 10 * DAY + 3, styles=("revision",))     # other styles are not this adaptation
    use_adapted_explanation(env, tid, 9 * DAY, styles=("step_by_step",))      # before accepting
    assert evaluation(env, sid)["verdict"] == "not_applied"
    use_adapted_explanation(env, tid, 10 * DAY + 4)
    assert evaluation(env, sid)["verdict"] == "improved"


def test_evaluation_declined_and_no_clear_change(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    later_items(env, 12 * DAY, 6, 0)                       # was 16.7%, now 0%: -16.7 points
    e = evaluation(env, sid)
    assert e["verdict"] == "declined" and e["accuracy"]["delta"] == -16.7


def test_evaluation_no_clear_change(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    for i in range(6):                                      # 1 of 6 right again: same as before
        add(env, TOPIC, 12 * DAY + (i % 3) * 30 + 0.1 * (i // 3), f"m{i}", 1 if i == 0 else 0)
    e = evaluation(env, sid)
    assert e["verdict"] == "no_clear_change" and e["accuracy"]["delta"] == 0.0


def test_evaluation_needs_enough_new_separated_evidence(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    later_items(env, 12 * DAY, 3, 1)                          # three items: too few
    e = evaluation(env, sid)
    assert e["verdict"] == "insufficient_evidence" and "Needs at least 4 new items" in e["explanation"]


def test_one_sitting_is_not_enough_even_with_many_items(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    later_items(env, 12 * DAY, 6, 1, occasions=1)
    e = evaluation(env, sid)
    assert e["verdict"] == "insufficient_evidence" and "Needs at least 4 new items" in e["explanation"]
    assert e["accuracy"]["items_after"] == 6 and e["accuracy"]["occasions_after"] == 1


def test_answers_within_a_day_of_accepting_are_not_counted(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    for i in range(4):                                         # same-day answers, hours apart (separate sittings)
        add(env, TOPIC, 10 * DAY + 2 + i * 3, f"soon{i}", 1)
    e = evaluation(env, sid)
    assert e["accuracy"]["items_too_soon_not_counted"] == 4 and e["accuracy"]["items_after"] == 0
    assert e["verdict"] == "insufficient_evidence"
    later_items(env, 12 * DAY, 6, 1)
    e = evaluation(env, sid)
    assert e["accuracy"]["items_after"] == 6 and e["accuracy"]["items_too_soon_not_counted"] == 4
    assert e["verdict"] == "improved"


def test_repeating_old_questions_is_not_independent_evidence(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    freeze(monkeypatch, 20 * DAY)
    for i, (_, item, _) in enumerate(STRUGGLING):             # the same six questions, now answered right
        add(env, TOPIC, 12 * DAY + (i % 3) * 30 + 0.1 * (i // 3), item, 1, session=f"again-{item}")
    e = evaluation(env, sid)
    assert e["accuracy"]["items_after"] == 0 and e["verdict"] == "insufficient_evidence"


def test_immediate_checks_are_reported_but_never_decide_the_verdict(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    from learning.models import AdaptiveExplanation

    ids = []
    for k in range(3):
        eid = os.urandom(16).hex()
        ids.append(eid)
        use_adapted_explanation(env, tid, 10 * DAY + 1 + k)
    db = env.Session()
    exp = db.query(AdaptiveExplanation).filter(AdaptiveExplanation.topic_id == tid).all()
    db.close()
    for k, e in enumerate(exp):
        add(env, TOPIC, 10 * DAY + 1 + k, "immediate_check", None, etype=IMMEDIATE, session=e.id)
    freeze(monkeypatch, 20 * DAY)
    ev = evaluation(env, sid)
    assert ev["verdict"] == "insufficient_evidence"            # three 'understood'-style checks prove nothing long-term
    chk = ev["usage"]["immediate_checks"]
    assert chk["total"] == 3 and chk["counts_toward_mastery"] is False and "not mastery" in chk["note"]


def test_only_accepted_suggestions_can_be_evaluated(env, monkeypatch):
    struggling_env(env, monkeypatch)
    [s] = suggestions(env)
    assert get(env, f"/learning/adaptive/suggestions/{s['suggestion_id']}/evaluation").status_code == 409
    respond(env, s["suggestion_id"], "keep_current")
    assert get(env, f"/learning/adaptive/suggestions/{s['suggestion_id']}/evaluation").status_code == 409


def test_effectiveness_endpoint_and_thresholds(env, monkeypatch):
    sid, tid = accept_at_ten_days(env, monkeypatch)
    use_adapted_explanation(env, tid, 10 * DAY + 1)
    later_items(env, 12 * DAY, 6, 1)
    freeze(monkeypatch, 20 * DAY)
    body = get(env, "/learning/adaptive/effectiveness").json()
    assert body["effectiveness"]["overall"]["accepted"] == 1 and body["effectiveness"]["overall"]["evaluated"] == 1
    assert body["effectiveness"]["overall"]["assessment"] == "insufficient_evidence"     # one case says nothing
    assert body["effectiveness"]["by_style"]["step_by_step"]["verdicts"]["improved"] == 1
    assert "association" in body["effectiveness"]["caveat"] and len(body["evaluations"]) == 1
    assert get(env, "/learning/adaptive/effectiveness", topic_id=tid).json()["topic_id"] == tid
    assert get(env, "/learning/adaptive/effectiveness", topic_id="0" * 32).status_code == 404
    assert get(env, "/learning/adaptive/effectiveness", user_id=2).json()["evaluations"] == []


def test_effectiveness_assessment_rules():
    from learning import adaptation_eval

    def ev(verdict, styles=("examples",)):
        return {"verdict": verdict, "applied_styles": list(styles)}

    f = adaptation_eval.effectiveness
    assert f([])["overall"]["assessment"] == "insufficient_evidence"
    assert f([ev("improved")] * 2)["overall"]["assessment"] == "insufficient_evidence"
    assert f([ev("improved")] * 3)["overall"]["assessment"] == "appears_helpful"
    assert f([ev("improved")] * 3 + [ev("no_clear_change")] * 2)["overall"]["assessment"] == "appears_helpful"
    assert f([ev("improved")] * 3 + [ev("declined")] * 2)["overall"]["assessment"] == "inconclusive"
    assert f([ev("improved")] + [ev("no_clear_change")] * 2)["overall"]["assessment"] == "inconclusive"
    mixed = f([ev("improved", ("examples",))] * 3 + [ev("declined", ("analogy",))] * 3 + [ev("not_applied", ("analogy",))])
    assert mixed["by_style"]["examples"]["assessment"] == "appears_helpful"
    assert mixed["by_style"]["analogy"]["assessment"] == "inconclusive"
    assert mixed["by_style"]["analogy"]["verdicts"]["not_applied"] == 1 and mixed["evidence_nature"] == "association"


# ------------------------------------------------------------- compatibility

def test_existing_endpoints_still_work_after_adaptive_features(env, monkeypatch):
    env.upload("c1", "Notes.pdf", NOTES)
    freeze(monkeypatch, 10 * DAY)
    GEMINI.responder = faithful_model("ATP")
    body = env.ask("What does the mitochondria produce through cellular respiration?", "c1")
    assert set(body) == {"question", "answer", "sources", "citations"} and body["citations"]
    env.login(1)
    assert env.client.post("/learning/understanding-check", json={
        "chat_id": "c1", "check_id": "chk1", "result": "understood", "topic": TOPIC}).status_code == 200
    assert env.client.post("/learning/signals", json={
        "chat_id": "c1", "signal_id": "sig1", "signal": "simplify_request", "topic": TOPIC}).status_code == 200
    t = get(env, "/learning/mastery").json()["topics"][0]
    assert t["evidence"]["by_type"]["understanding_check"]["items"] == 1       # old check type still counts
    assert t["evidence"]["difficulty_signals_ignored"] == 1 and t["evidence"]["immediate_checks_ignored"] == 0
