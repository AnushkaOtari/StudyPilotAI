"""Helpers shared by the Phase 2.3 tests (progress, adaptive learning,
recommendations). Evidence rows are written straight into the throw-away test
database with chosen timestamps, so "three days later" needs no waiting, and the
clock the routes use is frozen with `freeze`."""

from datetime import datetime, timedelta

T0 = datetime(2026, 1, 1, 9, 0, 0)
QUIZ, CARD, CHECK, SIGNAL, IMMEDIATE = (
    "quiz_answer", "flashcard_recall", "understanding_check", "difficulty_signal", "adaptive_check")
OUTCOME = {1.0: "correct", 0.0: "incorrect", 0.5: "partial"}
DAY = 24


def at(hours):
    return T0 + timedelta(hours=hours)


def freeze(monkeypatch, hours):
    """Make the routes' clock read T0 + `hours`.

    The tests reload modules between runs, so more than one copy of
    learning.clock can exist; every copy the routes might hold is patched."""
    import sys

    clocks = {id(m): m for m in (
        sys.modules.get("learning.clock"),
        getattr(sys.modules.get("routes.progress"), "clock", None),
        getattr(sys.modules.get("routes.adaptive"), "clock", None),
        getattr(sys.modules.get("learning"), "clock", None),
    ) if m is not None}
    for m in clocks.values():
        monkeypatch.setattr(m, "utcnow", lambda: at(hours))


def add(env, topic, hours, item, score, etype=QUIZ, user_id=1, chat="c1", document=None,
        difficulty=None, session=None):
    from learning.models import LearningEvidence

    db = env.Session()
    db.add(LearningEvidence(
        user_id=user_id, chat_id=chat, document=document,
        source={QUIZ: "quiz", CARD: "flashcard"}.get(etype, "chat"), evidence_type=etype,
        session_id=session or f"s-{topic}-{document}-{item}-{hours}", item_key=item, topic=topic, difficulty=difficulty,
        outcome=OUTCOME.get(score, "skipped") if score is not None else "skipped",
        score=score, created_at=at(hours),
    ))
    db.commit()
    db.close()


def add_many(env, topic, spec, **kw):
    """spec: [(hours, item, score), ...] or [(hours, item, score, difficulty), ...]"""
    for s in spec:
        hours, item, score = s[:3]
        add(env, topic, hours, item, score, difficulty=s[3] if len(s) > 3 else None, **kw)


# Three study occasions (day 0, 2, 5), 8 items, 6 correct: mastery is computable.
GOOD = [(0, "q1", 1), (0.1, "q2", 1), (0.2, "q3", 0), (0.3, "q4", 1),
        (48, "q5", 1), (48.1, "q6", 1), (120, "q7", 1), (120.1, "q8", 0)]

# Repeated difficulty: 6 items, 1 right; occasions on day 0, 2, 5 all failing.
STRUGGLING = [(0, "q1", 0), (0.1, "q2", 0), (48, "q3", 0), (48.1, "q4", 1),
              (120, "q5", 0), (120.1, "q6", 0)]

# Repeated difficulty but only two occasions: mastery cannot be computed yet.
STRUGGLING_EARLY = [(0, "q1", 0), (0.1, "q2", 0), (3, "q3", 0), (3.1, "q4", 0)]


def get(env, url, user_id=1, **params):
    env.login(user_id)
    return env.client.get(url, params=params)


def topic_id_of(env, label, user_id=1):
    """The stable id of a topic by (normalized) label, via the topics API."""
    env.login(user_id)
    for t in env.client.get("/learning/topics").json()["topics"]:
        if t["canonical_topic"].casefold() == label.casefold():
            return t["topic_id"]
    raise AssertionError(f"no topic {label}")
