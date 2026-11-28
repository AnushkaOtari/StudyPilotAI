"""Bringing adaptation suggestions up to date with the student's evidence.

Shared by the suggestions endpoint, by the quiz / flashcard submission routes
(which refresh right after they store new evidence) and by chat deletion (which
refreshes after a chat's evidence is removed). Route modules import each other
(routes.adaptive -> routes.learning), so this orchestration lives here: the route
helpers it needs are imported inside the functions, never at module level, which
keeps `routes.learning` free to call it.

The rules themselves are untouched: this only gathers the inputs and calls
adaptation_service.refresh_suggestions(), so thresholds, trigger keys,
cooldowns and statuses behave exactly as they do for GET /suggestions.
"""

from learning import adaptation_service as adaptation
from learning import clock
from learning import service as evidence_service
from learning import progress_service as ps


class Overall:
    """The student's overall evidence and topic analysis (all existing chats)."""

    def __init__(self, db, user):
        # Lazy: these live in route modules that (transitively) import this one.
        from routes.mastery import _rows_and_resolver
        from routes.progress import _history

        self.db = db
        self.user_id = getattr(user, "id", user)
        self.rows, self.resolver = _rows_and_resolver(db, self.user_id, {"type": "overall"}, None)
        self.history = _history(db, self.user_id, self.rows)
        self.now = clock.utcnow()
        self._topics = None

    def topics(self):
        if self._topics is None:
            self._topics, _ = ps.analyse_topics(self.rows, self.history, self.now, "30d")
        return self._topics

    def topic(self, topic):
        """(mastery result, scored observations) of one stored topic. A topic with
        no evidence is insufficient_data, with no observations."""
        analysed = ps.analyse_topic(self.rows, self.history, self.now, "30d", topic.canonical_label)
        return analysed, analysed["_observations"]


def refresh_for_user(db, user_id):
    """Run the adaptation rules over the user's evidence and update their
    suggestions (idempotent). Returns the number of suggestions created."""
    o = Overall(db, user_id)
    return adaptation.refresh_suggestions(
        db, user_id=user_id, topics=[(t, t["_observations"]) for t in o.topics()], now=o.now)


# Only graded activity can start an automatic check: a quiz answer or a flashcard
# rating. Self-reported understanding checks are mastery evidence too, but the
# student only says how they feel; difficulty signals and immediate adaptive
# checks are ignored by the mastery engine altogether.
TRIGGER_TYPES = frozenset({evidence_service.TYPE_QUIZ_ANSWER, evidence_service.TYPE_FLASHCARD_RECALL})


def counts_toward_adaptation(row, created):
    """True for evidence that was newly stored AND is a scored quiz answer or
    flashcard rating about a named topic. A duplicate, a skipped answer (no
    score), an understanding check, a difficulty signal, an immediate adaptive
    check, or evidence without a topic is not a reason to refresh."""
    return bool(
        created
        and row.score is not None
        and row.evidence_type in TRIGGER_TYPES
        and row.topic
    )


def refresh_after_evidence(db, *, user_id, results):
    """Called once per submitted batch, after its evidence is committed.

    `results` = [(evidence_row, created), ...]. Refreshes only if the batch
    stored at least one row that counts. Never raises: a failure here must not
    fail a submission that was already saved, so it is logged and the evidence
    stays. (The next GET /learning/adaptive/suggestions refreshes anyway.)
    Returns the number of suggestions created, or None if nothing was run."""
    if not any(counts_toward_adaptation(row, created) for row, created in results):
        return None
    try:
        return refresh_for_user(db, user_id)
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        print(f"Adaptation refresh failed for user {user_id}: {e}")
        return None
