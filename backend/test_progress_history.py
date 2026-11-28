"""Phase 2.3: learning progress history and analytics APIs.

Real code under test: learning/progress_service.py, routes/progress.py and the
Phase 2.1 mastery engine they reuse. Evidence is written with chosen timestamps
into a throw-away database and the routes' clock is frozen.

    python -m pytest test_progress_history.py -v
"""

import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env  # noqa: E402
from progress_test_support import (  # noqa: E402
    CARD, DAY, GOOD, QUIZ, SIGNAL, STRUGGLING, T0, add, add_many, at, freeze, get, topic_id_of,
)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    e = make_env(tmp_path, monkeypatch)
    e.pdf("c1")
    return e


def topic_row(body, label="Cell Biology"):
    return next(t for t in body["topics"] if t["topic"] == label)


# ------------------------------------------------------------ history accuracy

def test_history_points_are_the_state_at_that_moment(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/progress/history", period="all", granularity="day").json()
    by_day = {p["as_of"][:10]: p for p in body["points"]}

    # Day 0 (only the first sitting existed): not enough evidence, so no score.
    first = body["points"][0]
    assert first["status"] == "insufficient_data" and first["mastery"] is None
    # Day 5 onwards the engine has 3 occasions, 8 items and 2+ delayed items: a score.
    last = body["points"][-1]
    assert last["status"] in ("ok",) and last["mastery"] is not None
    # Cumulative evidence only ever grows.
    seen = [p["evidence_to_date"]["rows"] for p in body["points"]]
    assert seen == sorted(seen) and seen[0] < seen[-1] == 8
    assert by_day  # sampled daily


def test_a_point_equals_the_engine_run_on_the_evidence_up_to_it(env, monkeypatch):
    from learning import mastery_service

    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 10 * DAY)
    topic_id = topic_id_of(env, "Cell Biology")
    r = get(env, "/learning/progress/history", period="all", granularity="day", topic_id=topic_id)
    assert r.status_code == 200, r.text
    body = r.json()
    rows = env.rows(1)
    for p in body["points"]:
        up_to = [r for r in rows if r.created_at <= __import__("datetime").datetime.fromisoformat(p["as_of"])]
        expected = mastery_service.calculate_one_topic(up_to, "Cell Biology") if up_to else None
        if expected is None:
            assert p["status"] == "no_evidence"
        else:
            assert p["status"] == expected["status"] and p["mastery"] == expected["mastery"], p["as_of"]


def test_later_evidence_never_changes_an_earlier_point(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 20 * DAY)
    url = "/learning/progress/history"
    before = get(env, url, period="all", granularity="day").json()["points"]
    add_many(env, "Cell Biology", [(8 * DAY, "w1", 0), (8 * DAY + 0.1, "w2", 0),
                                   (10 * DAY, "w3", 0), (10 * DAY + 0.1, "w4", 0)])
    after = get(env, url, period="all", granularity="day").json()["points"]
    cutoff = at(8 * DAY).isoformat()
    old_before = [p for p in before if p["as_of"] < cutoff]
    old_after = [p for p in after if p["as_of"] < cutoff]
    strip = lambda ps: [{k: v for k, v in p.items() if k != "evidence_to_date"} for p in ps]
    assert old_before and strip(old_before) == strip(old_after)
    assert before[-1]["mastery"] != after[-1]["mastery"]        # only the later points moved


def test_a_merge_made_later_does_not_rewrite_earlier_history(env, monkeypatch):
    from learning import topic_service

    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Cell Bio", [(h + 1, f"b{i}", s) for i, (h, _, s) in enumerate(GOOD)])
    freeze(monkeypatch, 30 * DAY)
    cell = topic_id_of(env, "Cell Biology")
    db = env.Session()
    alias = topic_service.add_alias(db, user_id=1, alias_label="Cell Bio", topic_id=cell)
    alias.created_at = at(20 * DAY)                      # the merge happened on day 20
    db.commit()
    db.close()

    pts = get(env, "/learning/progress/history", period="all", granularity="day", topic_id=cell).json()["points"]
    early = next(p for p in pts if p["as_of"][:10] == at(8 * DAY).isoformat()[:10])
    late = pts[-1]
    assert early["distinct_items"] == 8          # only "Cell Biology" evidence existed as that topic
    assert late["distinct_items"] == 16          # after the merge both spellings count


def test_period_and_granularity_validation(env, monkeypatch):
    freeze(monkeypatch, 10 * DAY)
    assert get(env, "/learning/progress/history", period="1y").status_code == 422
    assert get(env, "/learning/progress/history", granularity="hourly").status_code == 422
    r = get(env, "/learning/progress/history", period="90d", granularity="day")
    assert r.status_code == 422                         # 91 points > the maximum
    ok = get(env, "/learning/progress/history", period="90d")
    assert ok.status_code == 200 and ok.json()["granularity"] == "week"


# ------------------------------------------------------------- overall figure

def test_overall_is_partial_when_few_topics_are_assessed(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    for name in ("Genetics", "Evolution", "Ecology"):
        add_many(env, name, [(0, "a1", 1), (0.1, "a2", 1)])      # too little evidence
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/progress/dashboard", period="all").json()
    overall = body["overall"]
    assert overall["status"] == "partial" and overall["mastery"] is None
    assert overall["topics"] == 4 and overall["topics_with_mastery"] == 1
    assert overall["assessed_topics_average"] is not None and overall["coverage"] == 25.0
    assert "Only 1 of 4" in overall["reason"]


def test_overall_is_ok_when_enough_topics_are_assessed(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Genetics", GOOD)
    add_many(env, "Ecology", [(0, "a1", 1)])
    freeze(monkeypatch, 10 * DAY)
    overall = get(env, "/learning/progress/dashboard", period="all").json()["overall"]
    assert overall["status"] == "ok" and overall["mastery"] is not None and overall["level"]
    assert overall["by_confidence"]


def test_no_evidence_gives_no_percentages(env, monkeypatch):
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/progress/dashboard").json()
    assert body["overall"]["status"] == "insufficient_data" and body["overall"]["mastery"] is None
    assert body["topics"] == [] and body["recommendations"] == []
    assert body["recent_performance"]["accuracy"] is None


# -------------------------------------------------------------- document-wise

def test_documents_are_kept_apart(env, monkeypatch):
    env.pdf("c1", "A.pdf")
    env.pdf("c1", "B.pdf")
    add_many(env, "Cell Biology", GOOD, document="A.pdf")
    add_many(env, "Cell Biology", [(h, i, 0) for h, i, _ in GOOD], document="B.pdf")
    add_many(env, "Cell Biology", [(h, i, 1) for h, i, _ in GOOD], document=None)   # whole-chat quizzes
    freeze(monkeypatch, 10 * DAY)

    docs = get(env, "/learning/progress/documents", period="all").json()["documents"]
    by_doc = {d["document"]: d for d in docs}
    assert set(by_doc) == {"A.pdf", "B.pdf", None}
    a, b, whole = by_doc["A.pdf"], by_doc["B.pdf"], by_doc[None]
    assert a["overall"]["topics_with_mastery"] == b["overall"]["topics_with_mastery"] == 1
    assert b["topics"][0]["mastery"] < a["topics"][0]["mastery"] < whole["topics"][0]["mastery"]
    assert a["evidence"]["rows"] == b["evidence"]["rows"] == whole["evidence"]["rows"] == 8
    assert all(d["document_available"] for d in docs if d["document"])


def test_document_scope_on_topic_analytics(env, monkeypatch):
    env.pdf("c1", "A.pdf")
    env.pdf("c1", "B.pdf")
    add_many(env, "Cell Biology", GOOD, document="A.pdf")
    add_many(env, "Genetics", GOOD, document="B.pdf")
    freeze(monkeypatch, 10 * DAY)
    r = get(env, "/learning/progress/topics", chat_id="c1", document="A.pdf", period="all").json()
    assert [t["topic"] for t in r["topics"]] == ["Cell Biology"]
    assert r["scope"] == {"type": "document", "chat_id": "c1", "document": "A.pdf"}


def test_documents_in_a_chat_include_pdfs_without_evidence(env, monkeypatch):
    env.pdf("c1", "Empty.pdf")
    add_many(env, "Cell Biology", GOOD, document="Notes.pdf")
    freeze(monkeypatch, 10 * DAY)
    docs = get(env, "/learning/progress/documents", chat_id="c1", period="all").json()["documents"]
    empty = next(d for d in docs if d["document"] == "Empty.pdf")
    assert empty["overall"]["status"] == "insufficient_data" and empty["topics"] == []
    assert empty["evidence"]["rows"] == 0 and empty["evidence"]["last_activity"] is None


# --------------------------------------------------------------------- trends

def test_improving_topic_by_mastery(env, monkeypatch):
    add_many(env, "Cell Biology", [(0, "q1", 1), (0.1, "q2", 0), (0.2, "q3", 0), (0.3, "q4", 1),
                                   (48, "q5", 0), (48.1, "q6", 1), (120, "q7", 0), (120.1, "q8", 0)])
    # Within the last 30 days: clearly better work on new items, on separate days.
    base = 20 * DAY
    add_many(env, "Cell Biology", [(base + o + 0.1 * k, f"n{o}{k}", 1) for o in (0, 48, 96) for k in range(3)])
    freeze(monkeypatch, 45 * DAY)        # the period starts on day 15, after the first batch
    t = topic_row(get(env, "/learning/progress/topics", period="30d").json())
    assert t["trend"]["basis"] == "mastery" and t["trend"]["direction"] == "improving"
    assert t["trend"]["delta"] >= 5 and t["trend"]["to"] == t["mastery"]

    improved = get(env, "/learning/progress/improved", period="30d").json()["topics"]
    assert [x["topic"] for x in improved] == ["Cell Biology"]


def test_declining_topic_by_mastery(env, monkeypatch):
    add_many(env, "Cell Biology", [(h, i, 1) for h, i, _ in GOOD])
    base = 20 * DAY
    add_many(env, "Cell Biology", [(base + o + 0.1 * k, f"n{o}{k}", 0) for o in (0, 48, 96) for k in range(3)])
    freeze(monkeypatch, 45 * DAY)
    t = topic_row(get(env, "/learning/progress/topics", period="30d").json())
    assert t["trend"]["direction"] == "declining" and t["trend"]["delta"] <= -5
    attention = get(env, "/learning/progress/attention", period="30d").json()["topics"]
    assert attention and attention[0]["topic"] == "Cell Biology"
    assert any("decline" in r for r in attention[0]["reasons"])


def test_stagnating_topic(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 40 * DAY)       # nothing new in the last 30 days: mastery unchanged
    # (both ends need a score: the start of the period is day 10, after the evidence)
    t = topic_row(get(env, "/learning/progress/topics", period="30d").json())
    assert t["trend"]["direction"] == "stagnating" and t["trend"]["delta"] == 0
    assert get(env, "/learning/progress/improved", period="30d").json()["topics"] == []


def test_trend_falls_back_to_accuracy_and_says_so(env, monkeypatch):
    add_many(env, "Cell Biology", [(0, "q1", 1), (0.1, "q2", 1), (0.2, "q3", 1), (0.3, "q4", 1)])
    add_many(env, "Cell Biology", [(35 * DAY + 0.1 * k, f"n{k}", 0) for k in range(4)])
    freeze(monkeypatch, 40 * DAY)
    t = topic_row(get(env, "/learning/progress/topics", period="30d").json())
    assert t["status"] == "insufficient_data"          # only 2 occasions
    assert t["trend"]["basis"] == "accuracy" and t["trend"]["direction"] == "declining"
    assert "accuracy" in t["trend"]["reason"]


def test_trend_is_insufficient_without_evidence_on_both_sides(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD[:4])
    freeze(monkeypatch, 40 * DAY)
    t = topic_row(get(env, "/learning/progress/topics", period="30d").json())
    assert t["trend"]["direction"] == "insufficient_data" and t["trend"]["delta"] is None


# ------------------------------------------------ recent vs long term, sufficiency

def test_recent_performance_is_separate_from_long_term_mastery(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Cell Biology", [(60 * DAY + 0.1 * k, f"r{k}", 0) for k in range(5)])
    freeze(monkeypatch, 61 * DAY)
    t = topic_row(get(env, "/learning/progress/topics", period="all").json())
    assert t["recent_performance"]["status"] == "ok" and t["recent_performance"]["accuracy"] == 0.0
    assert t["recent_performance"]["window_days"] == 14
    assert t["mastery"] is not None          # long-term score is the engine's, not the recent accuracy
    dash = get(env, "/learning/progress/dashboard", period="all").json()
    assert dash["recent_performance"]["accuracy"] == 0.0
    assert dash["long_term"]["basis"].startswith("Phase 2.1")


def test_recent_performance_needs_enough_items(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 120 * DAY / 24 + 24)        # a day after the last answer
    t = topic_row(get(env, "/learning/progress/topics", period="all").json())
    assert t["recent_performance"]["items"] == 8
    freeze(monkeypatch, 100 * DAY)
    t = topic_row(get(env, "/learning/progress/topics", period="all").json())
    assert t["recent_performance"]["accuracy"] is None and t["recent_performance"]["items"] == 0
    assert "Needs at least" in t["recent_performance"]["reason"]


def test_evidence_sufficiency_is_explicit(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Genetics", [(0, "g1", 1), (0.1, "g2", 1)])
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/progress/topics", period="all").json()
    ok, thin = topic_row(body), topic_row(body, "Genetics")
    assert ok["sufficiency"] == {"status": "sufficient", "confidence": ok["confidence"]["level"], "missing": []}
    assert thin["sufficiency"]["status"] == "insufficient" and thin["mastery"] is None
    assert len(thin["sufficiency"]["missing"]) == 3 and thin["level"] is None
    assert thin["evidence"]["distinct_items"] == 2
    assert body["summary"]["with_mastery"] == 1 and body["summary"]["insufficient_data"] == 1
    # Topics without enough evidence are not "needing attention": no verdict without evidence.
    assert get(env, "/learning/progress/attention", period="all").json()["topics"] == []


def test_topic_without_a_name_is_counted_not_attributed(env, monkeypatch):
    add_many(env, None, [(0, "x1", 1), (0.1, "x2", 0)])
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/progress/topics", period="all").json()
    assert body["topics"] == [] and body["scored_evidence_without_topic"] == 2


# ------------------------------------------------------------------- activity

def test_activity_counts_types_and_what_counts_toward_mastery(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add(env, "Cell Biology", 1, "c1", 1.0, etype=CARD)
    add(env, "Cell Biology", 2, "sig", None, etype=SIGNAL)
    add(env, "Cell Biology", 3, "skip", None)                       # skipped quiz answer
    freeze(monkeypatch, 10 * DAY)
    a = get(env, "/learning/progress/activity", period="all").json()["activity"]
    s = a["summary"]
    assert s["total"] == 11 and s["by_type"]["quiz_answer"] == 9
    assert s["by_type"]["flashcard_recall"] == 1 and s["by_type"]["difficulty_signal"] == 1
    assert s["by_source"] == {"quiz": 9, "flashcard": 1, "chat": 1}
    assert s["counts_toward_mastery"] == 9 and s["not_mastery_evidence"] == 2
    assert s["study_occasions"] == 6 and s["active_days"] == 3      # day 0 (4 separate sittings), 2, 5
    assert sum(b["total"] for b in a["timeline"]) == 11


def test_activity_respects_the_period(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 10 * DAY)
    assert get(env, "/learning/progress/activity", period="7d").json()["activity"]["summary"]["total"] == 2
    assert get(env, "/learning/progress/activity", period="30d").json()["activity"]["summary"]["total"] == 8


# ------------------------------------------------------- reasons for a change

def test_changes_explain_why_mastery_moved(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Cell Biology", [(20 * DAY + o + 0.1 * k, f"n{o}{k}", 1) for o in (0, 48, 96) for k in range(3)])
    freeze(monkeypatch, 45 * DAY)
    tid = topic_id_of(env, "Cell Biology")
    ch = get(env, f"/learning/progress/topics/{tid}/changes", period="30d").json()["changes"]
    assert ch["mastery_delta"] is not None and ch["mastery_delta"] > 0
    assert ch["new_evidence"]["scored_items_first_answered"] == 9
    assert ch["new_evidence"]["showed_understanding"] == 9
    assert {d["dimension"] for d in ch["dimensions"]} == {"accuracy", "consistency", "retention"}
    assert any("new item(s)" in r for r in ch["reasons"]) and any("rose" in r for r in ch["reasons"])


def test_changes_with_no_new_evidence(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 40 * DAY)
    tid = topic_id_of(env, "Cell Biology")
    ch = get(env, f"/learning/progress/topics/{tid}/changes", period="30d").json()["changes"]
    assert ch["new_evidence"]["rows"] == 0 and ch["mastery_delta"] == 0
    assert "No new evidence" in ch["reasons"][0]


def test_repeat_answers_are_called_out_in_the_reasons(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add(env, "Cell Biology", 20 * DAY, "q1", 1, session="again")       # same question again
    freeze(monkeypatch, 45 * DAY)
    tid = topic_id_of(env, "Cell Biology")
    ch = get(env, f"/learning/progress/topics/{tid}/changes", period="30d").json()["changes"]
    assert ch["new_evidence"]["repeat_answers_not_counted"] == 1
    assert ch["new_evidence"]["scored_items_first_answered"] == 0


# ---------------------------------------------------------------- topic detail

def test_topic_detail_bundles_analysis_history_and_documents(env, monkeypatch):
    env.pdf("c1", "A.pdf")
    add_many(env, "Cell Biology", GOOD, document="A.pdf")
    add_many(env, "Cell Biology", GOOD, chat="c1", document="Notes.pdf")
    freeze(monkeypatch, 10 * DAY)
    tid = topic_id_of(env, "Cell Biology")
    body = get(env, f"/learning/progress/topics/{tid}", period="all").json()
    assert body["topic"]["topic_id"] == tid and body["topic"]["status"] in ("ok", "insufficient_data")
    assert "_observations" not in body["topic"]
    assert len(body["history"]) >= 2 and body["granularity"] == "day"
    assert {d["document"] for d in body["by_document"]} == {"A.pdf", "Notes.pdf"}
    assert body["adaptation"] == {"preference": None, "pending_suggestion_id": None}
    assert body["changes"]["reasons"]


def test_topic_with_no_evidence_in_scope_is_insufficient_not_zero(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Genetics", GOOD, chat="c2")
    env.pdf("c2")
    freeze(monkeypatch, 10 * DAY)
    tid = topic_id_of(env, "Genetics")
    body = get(env, f"/learning/progress/topics/{tid}", chat_id="c1", period="all").json()
    assert body["topic"]["status"] == "insufficient_data" and body["topic"]["mastery"] is None
    assert body["topic"]["trend"]["direction"] == "insufficient_data"


# ----------------------------------------------------- isolation and invalid ids

def test_other_users_data_never_appears(env, monkeypatch):
    env.pdf("c9", user_id=2)
    add_many(env, "Secret Topic", GOOD, user_id=2, chat="c9")
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 10 * DAY)
    for url in ("/learning/progress/topics", "/learning/progress/dashboard", "/learning/recommendations"):
        text = get(env, url, period="all").text if "recomm" not in url else get(env, url).text
        assert "Secret Topic" not in text, url
    assert '"chat_id":"c9"' not in get(env, "/learning/progress/documents", period="all").text

    secret = topic_id_of(env, "Secret Topic", user_id=2)
    for url in (f"/learning/progress/topics/{secret}", f"/learning/progress/topics/{secret}/changes"):
        assert get(env, url).status_code == 404
    assert get(env, "/learning/progress/history", topic_id=secret).status_code == 404
    # ... and it is real for its owner
    assert get(env, f"/learning/progress/topics/{secret}", user_id=2).status_code == 200


def test_chat_and_document_ownership(env, monkeypatch):
    env.pdf("c9", user_id=2)
    freeze(monkeypatch, 10 * DAY)
    for url in ("/learning/progress/dashboard", "/learning/progress/topics", "/learning/progress/history",
                "/learning/progress/activity", "/learning/progress/attention", "/learning/progress/improved",
                "/learning/recommendations"):
        assert get(env, url, chat_id="c9").status_code == 404, url          # another user's chat
        assert get(env, url, chat_id="nope").status_code == 404, url        # no such chat
        assert get(env, url, chat_id="../x").status_code in (400, 404, 422), url
        assert get(env, url, document="Notes.pdf").status_code == 422, url  # document needs chat_id
        assert get(env, url, chat_id="c1", document="Other.pdf").status_code == 404, url
        assert get(env, url, chat_id="c1", document="../Notes.pdf").status_code == 400, url
    assert get(env, "/learning/progress/documents", chat_id="c9").status_code == 404


def test_invalid_topic_ids(env, monkeypatch):
    freeze(monkeypatch, 10 * DAY)
    for bad in ("nope", "0" * 32, "%00", "a" * 200):
        assert get(env, f"/learning/progress/topics/{bad}").status_code == 404, bad
        assert get(env, f"/learning/progress/topics/{bad}/changes").status_code == 404, bad


def test_authentication_is_required(env):
    env.login(None)
    for url in ("/learning/progress/dashboard", "/learning/progress/topics", "/learning/progress/documents",
                "/learning/progress/history", "/learning/progress/activity", "/learning/recommendations"):
        assert env.client.get(url).status_code == 401, url


def test_deleted_chat_is_left_out_of_overall_progress(env, monkeypatch):
    env.pdf("gone")
    add_many(env, "Cell Biology", GOOD)
    add_many(env, "Vanished", GOOD, chat="gone")
    freeze(monkeypatch, 10 * DAY)
    assert "Vanished" in get(env, "/learning/progress/topics", period="all").text
    import shutil

    shutil.rmtree(env.tmp / "uploads" / "user_1" / "chat_gone")
    assert "Vanished" not in get(env, "/learning/progress/topics", period="all").text


# ----------------------------------------------- backward compatibility

def test_existing_mastery_endpoints_keep_their_contract(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    freeze(monkeypatch, 10 * DAY)
    body = get(env, "/learning/mastery").json()
    assert set(body) == {"scope", "topics", "summary", "scored_evidence_without_topic", "requirements"}
    t = body["topics"][0]
    assert t["status"] == "ok" and t["evidence"]["immediate_checks_ignored"] == 0
    assert {"scored_observations", "distinct_items", "skipped_ignored"} <= set(t["evidence"])
    # progress analytics reuse, never change, the engine's numbers
    p = topic_row(get(env, "/learning/progress/topics", period="all").json())
    assert p["mastery"] == t["mastery"] and p["confidence"] == t["confidence"]


def test_evidence_table_is_unchanged_by_reading_progress(env, monkeypatch):
    add_many(env, "Cell Biology", GOOD)
    before = [(r.id, r.topic, r.score, r.created_at) for r in env.rows()]
    freeze(monkeypatch, 10 * DAY)
    for url in ("/learning/progress/dashboard", "/learning/progress/topics", "/learning/progress/history",
                "/learning/progress/documents", "/learning/progress/activity", "/learning/recommendations"):
        assert get(env, url, period="all").status_code in (200,), url
    assert [(r.id, r.topic, r.score, r.created_at) for r in env.rows()] == before
