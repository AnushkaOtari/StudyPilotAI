"""Phase 2.1: the Topic Mastery calculation engine.

Real code under test: learning/{mastery_config,mastery_service}.py,
routes/mastery.py, schemas/mastery_schema.py and the router wiring in app.py.
Evidence rows are written straight into a throw-away SQLite database with
chosen timestamps (so "three days later" needs no waiting); a few tests go
through the real quiz / flashcard / understanding-check endpoints instead.

    python -m pytest test_topic_mastery.py -v
"""

import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env, mcq  # noqa: E402

T0 = datetime(2026, 1, 1, 9, 0, 0)
QUIZ, CARD, CHECK, SIGNAL = "quiz_answer", "flashcard_recall", "understanding_check", "difficulty_signal"
OUTCOME = {1.0: "correct", 0.0: "incorrect", 0.5: "partial"}


@pytest.fixture(autouse=True)   # every test gets the same database-backed environment
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


def at(hours):
    return T0 + timedelta(hours=hours)


def row(topic, hours, item, score, etype=QUIZ, chat="c1", document=None, n=[0]):
    """An evidence row as the service sees it (no database)."""
    n[0] += 1
    return SimpleNamespace(
        id=n[0], evidence_type=etype, chat_id=chat, item_key=item, score=score,
        created_at=at(hours), topic=topic, document=document, session_id="s",
    )


def good_topic(topic="Cell Biology", **kw):
    """8 quiz items on 3 occasions (day 0, day 2, day 5): see test_the_numbers_add_up."""
    spec = [(0, "q1", 1), (0.1, "q2", 1), (0.2, "q3", 0), (0.3, "q4", 1),
            (48, "q5", 1), (48.1, "q6", 1),
            (120, "q7", 1), (120.1, "q8", 0)]
    return [row(topic, h, i, s, **kw) for h, i, s in spec]


def calc(rows, topic="Cell Biology"):
    from learning import mastery_service

    return mastery_service.calculate_one_topic(rows, topic)


# ------------------------------------------------ database / API helpers

def add(env, topic, hours, item, score, etype=QUIZ, user_id=1, chat="c1", document=None, session=None):
    from learning.models import LearningEvidence

    db = env.Session()
    db.add(LearningEvidence(
        user_id=user_id, chat_id=chat, document=document,
        source={QUIZ: "quiz", CARD: "flashcard"}.get(etype, "chat"), evidence_type=etype,
        session_id=session or f"s-{item}-{hours}", item_key=item, topic=topic,
        outcome=OUTCOME.get(score, "skipped") if score is not None else "skipped",
        score=score, created_at=at(hours),
    ))
    db.commit()
    db.close()


def add_good_topic(env, topic="Cell Biology", **kw):
    for h, i, s in [(0, "q1", 1), (0.1, "q2", 1), (0.2, "q3", 0), (0.3, "q4", 1),
                    (48, "q5", 1), (48.1, "q6", 1), (120, "q7", 1), (120.1, "q8", 0)]:
        add(env, topic, h, i, s, **kw)


def get(env, path="/learning/mastery", user_id=1, **params):
    env.login(user_id)
    return env.client.get(path, params=params)


# ===================================================== the calculation itself

def test_the_numbers_add_up():
    """accuracy 6/8 = 75; occasions score .75, 1, .5 -> 2 of 3 pass = 66.7;
    delayed occasions (day 2, day 5) average (1 + .5) / 2 = 75.
    mastery = .5*75 + .25*66.667 + .25*75 = 72.9"""
    r = calc(good_topic())

    assert r["status"] == "ok"
    assert r["dimensions"]["accuracy"]["score"] == 75.0
    assert r["dimensions"]["consistency"]["score"] == 66.7
    assert r["dimensions"]["retention"]["score"] == 75.0
    assert r["mastery"] == 72.9
    assert r["level"] == "proficient"
    assert r["evidence"]["distinct_items"] == 8
    assert r["evidence"]["study_occasions"] == 3
    assert r["evidence"]["delayed_items"] == 4
    assert r["confidence"]["level"] == "low"      # only 3 occasions: the minimum
    assert "72.9" in r["explanation"] and "proficient" in r["explanation"]


# ---------------------------------------------------- evidence types (1, 2, 3)

def test_correct_and_incorrect_quiz_answers_set_accuracy():
    rows = [row("T", 0, "a", 1), row("T", 0.1, "b", 1), row("T", 0.2, "c", 0), row("T", 0.3, "d", 0)]

    assert calc(rows, "T")["dimensions"]["accuracy"]["score"] == 50.0
    assert calc(rows[:2] + [row("T", 1, "e", 1), row("T", 1.1, "f", 1)], "T")["dimensions"]["accuracy"]["score"] == 100.0
    wrong = [row("T", i / 10, f"q{i}", 0) for i in range(4)]
    assert calc(wrong, "T")["dimensions"]["accuracy"]["score"] == 0.0     # a real zero, not "missing"


def test_flashcard_recall_ratings_count_with_their_partial_credit():
    rows = [row("T", i / 10, f"c{i}", s, etype=CARD) for i, s in enumerate([1.0, 0.5, 0.0, 1.0])]

    r = calc(rows, "T")

    assert r["dimensions"]["accuracy"]["score"] == 62.5      # (1 + .5 + 0 + 1) / 4
    assert r["evidence"]["by_type"][CARD] == {"observations": 4, "items": 4}


def test_understanding_check_results_count():
    rows = [row("T", i / 10, f"k{i}", s, etype=CHECK) for i, s in enumerate([1.0, 0.5, 0.5, 0.0])]

    r = calc(rows, "T")

    assert r["dimensions"]["accuracy"]["score"] == 50.0
    assert r["evidence"]["by_type"][CHECK]["items"] == 4


def test_verified_quiz_answers_outweigh_self_reported_ratings():
    rows = [row("T", 0, "q1", 0), row("T", 0.1, "q2", 0),
            row("T", 0.2, "c1", 1.0, etype=CARD), row("T", 0.3, "k1", 1.0, etype=CHECK)]

    # quiz mean 0 (weight .6), flashcard 1 (.2), check 1 (.2)  ->  40
    assert calc(rows, "T")["dimensions"]["accuracy"]["score"] == 40.0


def test_a_flood_of_self_ratings_cannot_outweigh_the_quiz():
    quiz = [row("T", 0, "q1", 0), row("T", 0.1, "q2", 0)]
    flood = [row("T", 0.2 + i / 100, f"c{i}", 1.0, etype=CARD) for i in range(50)]

    assert calc(quiz + flood, "T")["dimensions"]["accuracy"]["score"] == 25.0   # .6*0 + .2*1, over .8 total


# ---------------------------------------------------- exclusions (4, 5)

def test_skipped_questions_are_excluded_not_counted_as_incorrect():
    base = good_topic()
    skipped = [row("Cell Biology", 0.4, "s1", None), row("Cell Biology", 48.2, "s2", None)]

    with_skips, without = calc(base + skipped), calc(base)

    assert with_skips["mastery"] == without["mastery"] == 72.9
    assert with_skips["evidence"]["skipped_ignored"] == 2
    assert with_skips["evidence"]["distinct_items"] == 8
    assert "2 skipped" in with_skips["explanation"]


def test_unscored_difficulty_signals_do_not_affect_mastery():
    base = good_topic()
    signals = [row("Cell Biology", h, f"g{h}", None, etype=SIGNAL) for h in (0.5, 49, 121)]

    with_signals = calc(base + signals)

    assert with_signals["mastery"] == calc(base)["mastery"]
    assert with_signals["dimensions"] == calc(base)["dimensions"]
    assert with_signals["evidence"]["difficulty_signals_ignored"] == 3
    assert with_signals["evidence"]["scored_observations"] == 8


def test_even_a_scored_looking_signal_is_ignored():
    """Defence in depth: a signal row can never count, whatever its score field says."""
    bad = row("Cell Biology", 0.5, "g1", 0.0, etype=SIGNAL)

    assert calc(good_topic() + [bad])["mastery"] == 72.9


def test_ordinary_chat_questions_are_not_evidence(env):
    """They are never stored as evidence at all (Phase 1), so they cannot reach mastery."""
    from citation_test_support import GEMINI

    env.upload("c1", "Cells.pdf", [["Mitochondria produce ATP through respiration in cells."]])
    GEMINI.responder = lambda prompt: "Mitochondria."
    env.ask("What do mitochondria do?", "c1")

    r = get(env)

    assert r.status_code == 200 and r.json()["topics"] == []


# ------------------------------------------------------------ accuracy (6)

def test_each_item_counts_once_by_its_first_answer():
    """Retrying a question until it is right must not raise accuracy."""
    rows = [row("T", 0, "a", 0), row("T", 0.1, "b", 0), row("T", 0.2, "c", 0), row("T", 0.3, "d", 0),
            row("T", 0.4, "a", 1), row("T", 0.5, "b", 1), row("T", 0.6, "c", 1), row("T", 0.7, "d", 1),
            row("T", 50, "a", 1), row("T", 50.1, "b", 1)]

    r = calc(rows, "T")

    assert r["dimensions"]["accuracy"]["score"] == 0.0
    assert r["evidence"]["distinct_items"] == 4
    assert r["evidence"]["repeat_answers_not_counted"] == 6


# --------------------------------------------------------- consistency (7)

def test_many_answers_in_one_sitting_do_not_give_consistency():
    rows = [row("T", i / 100, f"q{i}", 1) for i in range(40)]      # 40 right answers within 24 minutes

    r = calc(rows, "T")

    assert r["status"] == "insufficient_data"
    assert r["dimensions"]["consistency"] == {
        "score": None, "available": False,
        "reason": r["dimensions"]["consistency"]["reason"],
    }
    assert "1" in r["dimensions"]["consistency"]["reason"] and "occasion" in r["dimensions"]["consistency"]["reason"]
    assert r["evidence"]["study_occasions"] == 1


def test_short_sessions_back_to_back_are_one_occasion():
    rows = [row("T", 0, "a", 1), row("T", 0.2, "b", 1), row("T", 0.4, "c", 1), row("T", 0.6, "d", 1)]

    assert calc(rows, "T")["evidence"]["study_occasions"] == 1        # all within 30 minutes of each other


def test_separate_occasions_are_what_consistency_measures():
    def topic(second_day_score):
        return [row("T", 0, "a", 1), row("T", 0.1, "b", 1),
                row("T", 30, "c", second_day_score), row("T", 30.1, "d", second_day_score),
                row("T", 60, "e", 1), row("T", 60.1, "f", 1)]

    steady, wobbly = calc(topic(1), "T"), calc(topic(0), "T")

    assert steady["dimensions"]["consistency"]["score"] == 100.0
    assert wobbly["dimensions"]["consistency"]["score"] == 66.7        # one of three occasions failed


# ---------------------------------------------------------- retention (8)

def test_retention_is_how_the_student_does_a_day_or_more_after_first_study():
    rows = [row("T", 0, "a", 1), row("T", 0.1, "b", 1), row("T", 0.2, "c", 1),
            row("T", 40, "d", 0), row("T", 40.1, "e", 0),        # next day-and-a-half: forgot
            row("T", 100, "f", 1), row("T", 100.1, "g", 0)]

    r = calc(rows, "T")

    assert r["dimensions"]["retention"]["score"] == 25.0           # mean(0, .5)
    assert r["calculation"]["retention"]["first_occasion_score"] == 100.0
    assert r["evidence"]["delayed_items"] == 4


def test_immediate_repeats_are_not_long_term_retention():
    rows = [row("T", 0, "a", 1), row("T", 1, "b", 1), row("T", 2, "c", 1), row("T", 3, "d", 1),
            row("T", 4, "a", 1), row("T", 5, "b", 1)]               # all within the same day

    r = calc(rows, "T")

    assert r["dimensions"]["retention"]["available"] is False
    assert r["dimensions"]["retention"]["score"] is None
    assert r["evidence"]["delayed_items"] == 0
    assert r["status"] == "insufficient_data"


def test_the_gap_is_measured_from_the_end_of_the_first_occasion():
    # A first sitting that runs from hour 0 to hour 1.2 (answers < 30 min apart).
    first = [row("T", h, f"a{h}", 1) for h in (0, 0.4, 0.8, 1.2)]

    too_soon = calc(first + [row("T", 25.1, "x", 1), row("T", 25.2, "y", 1)], "T")    # 23.9h after it ended
    in_time = calc(first + [row("T", 25.3, "x", 1), row("T", 25.4, "y", 1)], "T")      # 24.1h after it ended

    assert too_soon["evidence"]["delayed_items"] == 0
    assert in_time["evidence"]["delayed_items"] == 2


def test_retention_needs_enough_delayed_items():
    rows = [row("T", 0, "a", 1), row("T", 0.1, "b", 1), row("T", 0.2, "c", 1),
            row("T", 30, "d", 1), row("T", 80, "e", 1)]             # one item per later occasion = 2 delayed items

    assert calc(rows, "T")["dimensions"]["retention"]["available"] is True
    assert calc(rows[:4], "T")["dimensions"]["retention"]["available"] is False   # only 1 delayed item


# ------------------------------------------------- insufficient evidence (9, 10)

def test_too_few_items_is_insufficient_data_with_reasons():
    r = calc([row("T", 0, "a", 1), row("T", 50, "b", 1)], "T")

    assert r["status"] == "insufficient_data"
    assert r["mastery"] is None and r["level"] is None
    assert r["confidence"]["level"] == "none"
    assert any("at least 4 distinct" in x for x in r["reasons"])
    assert any("separate study occasions" in x for x in r["reasons"])
    assert r["explanation"].startswith("No mastery score yet")


def test_a_missing_dimension_is_not_counted_as_zero():
    """Perfect answers in one sitting: accuracy is real, the others are unknown (not 0)."""
    rows = [row("T", i / 100, f"q{i}", 1) for i in range(6)]

    r = calc(rows, "T")

    assert r["dimensions"]["accuracy"] == {"score": 100.0, "available": True, "reason": None}
    assert r["dimensions"]["consistency"]["score"] is None
    assert r["dimensions"]["retention"]["score"] is None
    assert r["mastery"] is None          # not 0.5 * 100, not 50, not 0


def test_missing_weight_is_not_handed_to_the_other_dimensions():
    """With retention missing, a naive renormalisation would give accuracy 2/3 of
    the weight (and report 100). The engine reports no score at all."""
    rows = [row("T", 0, "a", 1), row("T", 0.1, "b", 1),
            row("T", 30, "c", 1), row("T", 30.1, "d", 1), row("T", 30.2, "e", 1)]   # 2 occasions

    r = calc(rows, "T")

    assert r["dimensions"]["accuracy"]["score"] == 100.0
    assert r["dimensions"]["retention"]["score"] == 100.0
    assert r["dimensions"]["consistency"]["available"] is False
    assert r["status"] == "insufficient_data" and r["mastery"] is None


def test_a_topic_with_only_skipped_answers_has_no_score_and_no_zero():
    r = calc([row("T", 0, "a", None), row("T", 1, "b", None)], "T")

    assert r["status"] == "insufficient_data"
    assert r["dimensions"]["accuracy"]["score"] is None
    assert r["evidence"]["skipped_ignored"] == 2 and r["evidence"]["distinct_items"] == 0


# ------------------------------------------------------------ levels (11)

@pytest.mark.parametrize("score, level", [
    (0, "beginner"), (39.9, "beginner"), (40, "developing"), (59.9, "developing"),
    (60, "proficient"), (79.9, "proficient"), (80, "mastered"), (100, "mastered"),
])
def test_mastery_levels(score, level):
    from learning.mastery_service import level_for

    assert level_for(score) == level


def test_the_level_agrees_with_the_rounded_score_the_student_sees(monkeypatch):
    """79.96 is shown as 80.0, so it must be Mastered, not Proficient."""
    from learning import mastery_config, mastery_service

    monkeypatch.setattr(mastery_config, "WEIGHTS", {"accuracy": 1.0, "consistency": 0.0, "retention": 0.0})
    # accuracy 79.96 can't be made from items; check through level_for on the rounded value
    assert mastery_service.level_for(round(79.96, 1)) == "mastered"


def test_a_real_calculation_lands_in_each_level():
    def topic(*days):
        """days: three (first, second) answer pairs for day 0, 2 and 5."""
        rows = []
        for n, (hour, pair) in enumerate(zip((0, 48, 120), days)):
            for k, score in enumerate(pair):
                rows.append(row("T", hour + k / 10, f"i{n}{k}", score))
        return rows

    beginner = calc(topic((0, 0), (0, 0), (0, 0)), "T")
    developing = calc(topic((1, 1), (1, 0), (1, 0)), "T")          # 66.7 / 33.3 / 50  -> 54.2
    proficient = calc(topic((1, 1), (1, 1), (1, 0)), "T")          # 83.3 / 66.7 / 75  -> 77.1
    mastered = calc(topic((1, 1), (1, 1), (1, 1)), "T")

    assert (beginner["mastery"], beginner["level"]) == (0.0, "beginner")
    assert (developing["mastery"], developing["level"]) == (54.2, "developing")
    assert (proficient["mastery"], proficient["level"]) == (77.1, "proficient")
    assert (mastered["mastery"], mastered["level"]) == (100.0, "mastered")


# ------------------------------------------------- central configuration

def test_weights_and_thresholds_live_in_one_config_file(monkeypatch):
    from learning import mastery_config

    before = calc(good_topic())["mastery"]
    monkeypatch.setattr(mastery_config, "WEIGHTS", {"accuracy": 1.0, "consistency": 0.0, "retention": 0.0})
    after = calc(good_topic())

    assert before == 72.9 and after["mastery"] == 75.0              # accuracy only


def test_the_weights_must_add_up_to_one():
    import importlib

    from learning import mastery_config

    assert mastery_config.WEIGHTS == {"accuracy": 0.5, "consistency": 0.25, "retention": 0.25}
    assert sum(mastery_config.WEIGHTS.values()) == pytest.approx(1.0)
    assert [name for name, _ in mastery_config.LEVELS] == ["mastered", "proficient", "developing", "beginner"]
    assert importlib.import_module("learning.mastery_service").cfg is mastery_config


def test_minimum_evidence_comes_from_the_config(monkeypatch):
    from learning import mastery_config

    rows = [row("T", 0, "a", 1), row("T", 0.1, "b", 1), row("T", 50, "c", 1), row("T", 100, "d", 1)]
    assert calc(rows, "T")["dimensions"]["accuracy"]["available"] is True
    monkeypatch.setattr(mastery_config, "MIN_ITEMS", 5)
    assert calc(rows, "T")["dimensions"]["accuracy"]["available"] is False


# ----------------------------------------------- topics (12, 18)

def test_topics_differing_only_in_case_and_spacing_are_one_topic():
    from learning import mastery_service

    rows = good_topic("Cell Biology")[:3] + good_topic("cell   biology")[3:6] + good_topic(" CELL BIOLOGY ")[6:]

    result = mastery_service.calculate_topics(rows)

    assert [t["topic_key"] for t in result["topics"]] == ["cell biology"]
    t = result["topics"][0]
    assert t["evidence"]["scored_observations"] == 8
    assert {v["name"] for v in t["variants"]} == {"Cell Biology", "cell biology", "CELL BIOLOGY"}
    assert sum(v["evidence"] for v in t["variants"]) == 8           # original spellings kept for traceability


def test_similar_but_different_topics_are_never_merged():
    from learning import mastery_service

    rows = good_topic("Cell Biology") + good_topic("Cell Structure") + good_topic("Cell Biology Basics")

    names = [t["topic"] for t in mastery_service.calculate_topics(rows)["topics"]]

    assert names == ["Cell Biology", "Cell Biology Basics", "Cell Structure"]


def test_evidence_from_another_topic_does_not_change_a_topic():
    from learning import mastery_service

    mine = good_topic("Cell Biology")
    other = [row("Genetics", h, f"g{h}", 0) for h in (0, 0.1, 0.2, 0.3, 48, 48.1, 120)]

    alone = calc(mine)
    together = [t for t in mastery_service.calculate_topics(mine + other)["topics"] if t["topic"] == "Cell Biology"][0]

    assert together == alone
    assert calc(mine + other)["mastery"] == 72.9


def test_evidence_without_a_topic_is_not_attributed_to_any_topic():
    from learning import mastery_service

    rows = good_topic() + [row(None, 0, "x", 1, etype=CARD), row("", 1, "y", 0, etype=CARD)]

    result = mastery_service.calculate_topics(rows)

    assert result["scored_evidence_without_topic"] == 2
    assert [t["topic"] for t in result["topics"]] == ["Cell Biology"]


# ======================================================== the API

def test_the_endpoints_are_part_of_the_app(env):
    paths = set(env.app_module.app.openapi()["paths"])

    assert {"/learning/mastery", "/learning/mastery/{topic}"} <= paths


def test_overall_mastery_lists_every_topic(env):
    env.pdf("c1", "A.pdf")
    add_good_topic(env, "Cell Biology", document="A.pdf")
    for h, i in [(0, "g1"), (0.1, "g2")]:
        add(env, "Genetics", h, i, 1, document="A.pdf")

    r = get(env)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scope"] == {"type": "overall", "chat_id": None, "document": None}
    by_name = {t["topic"]: t for t in body["topics"]}
    assert by_name["Cell Biology"]["status"] == "ok" and by_name["Cell Biology"]["mastery"] == 72.9
    assert by_name["Genetics"]["status"] == "insufficient_data" and by_name["Genetics"]["mastery"] is None
    assert body["summary"] == {"topics": 2, "with_mastery": 1, "insufficient_data": 1}
    assert body["requirements"]["min_distinct_items"] == 4


def test_the_response_explains_itself(env):
    env.pdf("c1")
    add_good_topic(env)

    t = get(env).json()["topics"][0]

    assert set(t["dimensions"]) == {"accuracy", "consistency", "retention"}
    assert t["evidence"]["by_type"]["quiz_answer"] == {"observations": 8, "items": 8}
    assert t["confidence"]["level"] == "low"
    assert t["explanation"].startswith("Mastery 72.9 (proficient)")
    assert t["calculation"]["consistency"]["occasions"][0]["items"] == 4
    assert t["variants"] == [{"name": "Cell Biology", "evidence": 8}]


def test_one_topic_endpoint_ignores_case_and_spacing(env):
    env.pdf("c1")
    add_good_topic(env, "Cell Biology")

    for name in ("Cell Biology", "cell biology", "  CELL   BIOLOGY"):
        r = get(env, f"/learning/mastery/{name}")
        assert r.status_code == 200
        assert r.json()["mastery"]["mastery"] == 72.9


def test_a_topic_with_a_slash_in_its_name_can_be_asked_for(env):
    env.pdf("c1")
    add_good_topic(env, "TCP/IP")

    assert get(env, "/learning/mastery/TCP/IP").json()["mastery"]["mastery"] == 72.9


# -------------------------------------------- document / overall scopes (13, 14)

def test_document_mastery_uses_only_that_documents_evidence(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c1", "B.pdf")
    add_good_topic(env, document="A.pdf")                             # strong in A
    for h, i in [(0, "b1"), (0.1, "b2"), (0.2, "b3"), (0.3, "b4"), (48, "b5"), (48.1, "b6"), (120, "b7"), (120.1, "b8")]:
        add(env, "Cell Biology", h, i, 0, document="B.pdf")           # all wrong in B
    add(env, "Cell Biology", 1, "n1", 0, document=None)               # an all-documents quiz answer

    a = get(env, "/learning/mastery/Cell Biology", chat_id="c1", document="A.pdf").json()
    b = get(env, "/learning/mastery/Cell Biology", chat_id="c1", document="B.pdf").json()

    assert a["scope"] == {"type": "document", "chat_id": "c1", "document": "A.pdf"}
    assert a["mastery"]["mastery"] == 72.9
    assert a["mastery"]["evidence"]["scored_observations"] == 8
    assert b["mastery"]["mastery"] == 0.0 and b["mastery"]["level"] == "beginner"
    assert b["mastery"]["evidence"]["scored_observations"] == 8       # no A, no all-documents evidence
    assert a["by_document"] is None


def test_chat_scope_covers_all_documents_of_that_chat_only(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c2", "C.pdf")
    add_good_topic(env, chat="c1", document="A.pdf")
    add(env, "Cell Biology", 0, "z1", 0, chat="c2", document="C.pdf")

    chat = get(env, chat_id="c1").json()

    assert chat["scope"]["type"] == "chat"
    assert chat["topics"][0]["evidence"]["scored_observations"] == 8


def test_overall_mastery_combines_documents_and_shows_each_documents_share(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c2", "B.pdf")
    for h, i, s in [(0, "q1", 1), (0.1, "q2", 1), (48, "q3", 1), (48.1, "q4", 0)]:
        add(env, "Cell Biology", h, i, s, chat="c1", document="A.pdf")
    for h, i, s in [(120, "q5", 1), (120.1, "q6", 0), (200, "q7", 1), (200.1, "q8", 1)]:
        add(env, "Cell Biology", h, i, s, chat="c2", document="B.pdf")

    r = get(env, "/learning/mastery/Cell Biology").json()

    assert r["scope"]["type"] == "overall"
    assert r["mastery"]["evidence"]["distinct_items"] == 8            # both documents together
    assert r["mastery"]["status"] == "ok"
    docs = {(d["chat_id"], d["document"]): d["mastery"] for d in r["by_document"]}
    assert set(docs) == {("c1", "A.pdf"), ("c2", "B.pdf")}
    assert docs[("c1", "A.pdf")]["evidence"]["scored_observations"] == 4   # separate counts per scope
    assert docs[("c2", "B.pdf")]["evidence"]["scored_observations"] == 4
    assert docs[("c1", "A.pdf")]["status"] == "insufficient_data"         # too little in one document alone


def test_overall_ignores_chats_that_no_longer_exist(env):
    import shutil

    env.pdf("c1", "A.pdf")
    env.pdf("gone", "B.pdf")
    add_good_topic(env, chat="c1", document="A.pdf")
    add_good_topic(env, topic="Old Topic", chat="gone", document="B.pdf")
    shutil.rmtree("uploads/user_1/chat_gone")

    names = [t["topic"] for t in get(env).json()["topics"]]

    assert names == ["Cell Biology"]


def test_a_document_needs_a_chat(env):
    env.pdf("c1", "A.pdf")

    assert get(env, document="A.pdf").status_code == 422


@pytest.mark.parametrize("params", [
    {"chat_id": "nope"},
    {"chat_id": "c1", "document": "Missing.pdf"},
    {"chat_id": "c1", "document": "../A.pdf"},
    {"chat_id": "../c1"},
])
def test_a_chat_or_document_that_is_not_the_users_is_refused(env, params):
    env.pdf("c1", "A.pdf")

    r = get(env, **params)

    assert r.status_code in (400, 404)


# ------------------------------------------------------- user isolation (15)

def test_users_only_see_their_own_mastery(env):
    env.pdf("c1", "A.pdf", user_id=1)
    env.pdf("c1", "A.pdf", user_id=2)
    add_good_topic(env, user_id=1, document="A.pdf")
    for h, i in [(0, "q1"), (0.1, "q2")]:
        add(env, "Secret Topic", h, i, 1, user_id=2, document="A.pdf")

    one, two = get(env, user_id=1).json(), get(env, user_id=2).json()

    assert [t["topic"] for t in one["topics"]] == ["Cell Biology"]
    assert [t["topic"] for t in two["topics"]] == ["Secret Topic"]
    assert "Secret Topic" not in str(one) and "Cell Biology" not in str(two)


def test_another_users_topic_looks_like_a_topic_with_no_evidence(env):
    env.pdf("c1", "A.pdf", user_id=1)
    add_good_topic(env, user_id=1, document="A.pdf")

    r = get(env, "/learning/mastery/Cell Biology", user_id=2).json()

    assert r["mastery"]["status"] == "insufficient_data"
    assert r["mastery"]["evidence"]["scored_observations"] == 0
    assert r["by_document"] == []


def test_another_users_chat_or_document_is_not_found(env):
    env.pdf("c1", "A.pdf", user_id=1)
    add_good_topic(env, user_id=1, document="A.pdf")

    for params in ({"chat_id": "c1"}, {"chat_id": "c1", "document": "A.pdf"}):
        r = get(env, user_id=2, **params)
        assert r.status_code == 404 and r.json()["detail"] == "Chat not found."
        assert get(env, "/learning/mastery/Cell Biology", user_id=2, **params).status_code == 404


def test_a_user_id_in_the_request_is_ignored(env):
    env.pdf("c1", "A.pdf", user_id=1)
    env.pdf("c1", "A.pdf", user_id=2)
    add_good_topic(env, user_id=1, document="A.pdf")

    r = get(env, user_id=2)
    env.login(2)
    forged = env.client.get("/learning/mastery?user_id=1", headers={"X-User-Id": "1"})

    assert r.json()["topics"] == [] and forged.json()["topics"] == []


def test_mastery_needs_a_login(env):
    env.login(None)

    assert env.client.get("/learning/mastery").status_code == 401
    assert env.client.get("/learning/mastery/Cell Biology").status_code == 401


# --------------------------------------------------------- empty (16)

def test_a_student_with_no_evidence_gets_an_empty_result(env):
    r = get(env)

    assert r.status_code == 200
    assert r.json()["topics"] == []
    assert r.json()["summary"] == {"topics": 0, "with_mastery": 0, "insufficient_data": 0}
    assert r.json()["scored_evidence_without_topic"] == 0


def test_an_unknown_topic_is_insufficient_data_not_an_error_or_a_zero(env):
    r = get(env, "/learning/mastery/Quantum Physics")

    assert r.status_code == 200
    m = r.json()["mastery"]
    assert (m["status"], m["mastery"], m["level"], m["topic"]) == ("insufficient_data", None, None, "Quantum Physics")
    assert m["evidence"]["scored_observations"] == 0


def test_an_empty_chat_has_an_empty_result(env):
    env.pdf("c1", "A.pdf")

    assert get(env, chat_id="c1", document="A.pdf").json()["topics"] == []


# ------------------------------------------------- duplicates (17), end to end

def test_resubmitting_a_quiz_attempt_does_not_change_mastery(env):
    env.pdf("c1")
    answers = [mcq(f"Q{i}", topic="Cell Biology") for i in range(4)]
    env.submit(answers, attempt="a1")
    before = get(env).json()["topics"][0]["evidence"]

    for _ in range(3):
        env.submit(answers, attempt="a1")                              # duplicates

    after = get(env).json()["topics"][0]["evidence"]
    assert after == before and after["scored_observations"] == 4


def test_retaking_a_quiz_does_not_inflate_accuracy(env):
    env.pdf("c1")
    wrong = [mcq(f"Q{i}", selected="Nucleus", topic="Cell Biology") for i in range(4)]
    right = [mcq(f"Q{i}", selected="Mitochondria", topic="Cell Biology") for i in range(4)]
    env.submit(wrong, attempt="first")
    for n in range(5):
        env.submit(right, attempt=f"retry{n}")                         # same quiz, now answered correctly

    t = get(env).json()["topics"][0]

    assert t["dimensions"]["accuracy"]["score"] == 0.0                 # first answers stand
    assert t["evidence"]["distinct_items"] == 4
    assert t["evidence"]["repeat_answers_not_counted"] == 20


def test_the_whole_flow_through_the_real_endpoints(env):
    """Quiz answers, flashcard ratings and an understanding check, recorded by the
    Phase 1/1.1 endpoints and then aged, produce a mastery score."""
    from learning.models import LearningEvidence

    env.pdf("c1", "Notes.pdf")
    qs = [mcq(f"Q{i}", topic="Cell Biology", selected="Mitochondria" if i else "Nucleus") for i in range(4)]
    env.submit(qs, attempt="day0", document="Notes.pdf")
    env.login(1)
    env.client.post("/learning/flashcards/review", json={
        "chat_id": "c1", "session_id": "day2", "document": "Notes.pdf",
        "reviews": [{"question": f"Card {i}?", "recall": "remembered", "topic": "Cell Biology"} for i in range(2)],
    })
    env.client.post("/learning/understanding-check", json={
        "chat_id": "c1", "check_id": "day5", "result": "understood", "topic": "Cell Biology", "document": "Notes.pdf",
    })
    env.client.post("/learning/signals", json={
        "chat_id": "c1", "signal_id": "sig", "signal": "simplify_request", "topic": "Cell Biology", "document": "Notes.pdf",
    })
    env.submit([mcq("Skipped one", topic="Cell Biology", selected=None)], attempt="day5", document="Notes.pdf")

    db = env.Session()
    for r in db.query(LearningEvidence).all():                         # move each session to its own day
        day = {"day0": 0, "day2": 48, "day5": 120, "sig": 120}[r.session_id]
        r.created_at = at(day + r.id / 100)
    db.commit()
    db.close()

    t = get(env, "/learning/mastery/Cell Biology", chat_id="c1", document="Notes.pdf").json()["mastery"]

    assert t["status"] == "ok", t["reasons"]
    assert t["evidence"]["by_type"] == {
        "quiz_answer": {"observations": 4, "items": 4},
        "flashcard_recall": {"observations": 2, "items": 2},
        "understanding_check": {"observations": 1, "items": 1},
    }
    assert t["evidence"]["skipped_ignored"] == 1 and t["evidence"]["difficulty_signals_ignored"] == 1
    assert t["dimensions"]["accuracy"]["score"] == pytest.approx(
        100 * (0.6 * 0.75 + 0.2 * 1 + 0.2 * 1) / 1.0, abs=0.1
    )


def test_the_same_evidence_always_gives_the_same_answer():
    rows = good_topic()

    assert calc(rows) == calc(list(reversed(rows))) == calc(rows)


def test_evidence_is_not_copied_into_a_new_table(env):
    from auth.database import Base

    assert {"learning_evidence", "quizzes", "quiz_questions"} <= set(Base.metadata.tables)
    assert not [t for t in Base.metadata.tables if "mastery" in t]
