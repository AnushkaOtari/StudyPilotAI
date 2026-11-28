"""The adaptive decision engine: WHEN a topic may benefit from a different
teaching approach, WHICH approach, and the student's say in it.

Everything here is deterministic and explainable. It reads the Phase 2.1
mastery results and the raw evidence; it never calls Gemini and never lets a
preference count as weakness. Gemini only writes the explanation text later
(learning/adaptive_explain.py).

Rules in short (numbers in learning/adaptation_config.py):

  repeated_difficulty   enough distinct items, accuracy below the threshold, and
                        at least two separate study occasions failed, the latest
                        one included. One wrong answer or one bad sitting is
                        never enough. If a mastery score exists it must agree.
  retention_decay       learned it (accuracy fine) but later occasions do not
                        hold up (retention low). Needs a computed mastery.
  inconsistent_performance   accuracy fine, consistency low. Needs mastery.
  ready_for_advanced    mastery high, confidence at least medium.

A topic whose evidence is too thin gets no suggestion at all.
"""

import json
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from learning import adaptation_config as acfg
from learning import mastery_config as mcfg
from learning import mastery_service as ms
from learning import topic_service
from learning.mastery_service import _item, _order, _pct, _type_weighted_mean
from learning.models import AdaptationSuggestion, TopicPreference

PATTERNS = ("repeated_difficulty", "retention_decay", "inconsistent_performance", "ready_for_advanced")
NOTE = (
    "This is a suggestion about how the material is presented. Choosing a teaching style "
    "never lowers your mastery, and you can keep your current approach."
)


class AdaptiveError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ----------------------------------------------------------------- styles

def validate_styles(styles):
    """A clean, ordered list of style ids. Unknown ids, more than one depth
    style (simpler / detailed / advanced) and too many styles are rejected."""
    if not isinstance(styles, (list, tuple)) or not styles:
        raise AdaptiveError("styles must be a non-empty list.", 422)
    clean = []
    for s in styles:
        if not isinstance(s, str) or s not in acfg.STYLES:
            raise AdaptiveError(
                f"Unknown style {s!r}. Allowed: {', '.join(acfg.STYLES)}.", 422)
        if s not in clean:
            clean.append(s)
    depth = [s for s in clean if acfg.STYLES[s]["group"] == "depth"]
    if len(depth) > 1:
        raise AdaptiveError(
            f"Choose only one of simpler / detailed / advanced (got {', '.join(depth)}).", 422)
    if len(clean) > acfg.MAX_STYLES_PER_TOPIC:
        raise AdaptiveError(f"At most {acfg.MAX_STYLES_PER_TOPIC} styles per topic.", 422)
    return clean


def style_catalogue():
    return [{"id": k, "label": v["label"], "group": v["group"]} for k, v in acfg.STYLES.items()]


def merge_styles(current, new):
    """`new` on top of `current`: a new depth style replaces the old one, other
    styles are added, and the result never exceeds the per-topic maximum (the
    newest styles win)."""
    new_depth = {s for s in new if acfg.STYLES[s]["group"] == "depth"}
    kept = [s for s in current
            if s not in new and not (new_depth and acfg.STYLES[s]["group"] == "depth")]
    merged = kept + list(new)
    return merged[-acfg.MAX_STYLES_PER_TOPIC:]


# ------------------------------------------------------------ preferences

def _loads(text):
    return json.loads(text) if text else None


def preference_view(pref, topic):
    return {
        "topic_id": pref.topic_id, "topic": topic.canonical_label if topic else None,
        "styles": _loads(pref.styles), "source": pref.source, "suggestion_id": pref.suggestion_id,
        "created_at": pref.created_at, "updated_at": pref.updated_at,
    }


def get_preference(db: Session, *, user_id, topic_id):
    return db.execute(
        select(TopicPreference).where(
            TopicPreference.user_id == user_id, TopicPreference.topic_id == topic_id)
    ).scalar_one_or_none()


def current_styles(db, *, user_id, topic_id):
    pref = get_preference(db, user_id=user_id, topic_id=topic_id)
    return _loads(pref.styles) if pref else []


def set_preference(db: Session, *, user_id, topic_id, styles, source="manual",
                   suggestion_id=None, now, commit=True):
    """Create or replace the student's preference for one topic. Idempotent;
    safe under concurrent requests (the unique key decides, the last write wins)."""
    styles = validate_styles(styles)
    payload = json.dumps(styles)
    pref = get_preference(db, user_id=user_id, topic_id=topic_id)
    if pref is None:
        pref = TopicPreference(
            user_id=user_id, topic_id=topic_id, styles=payload, source=source,
            suggestion_id=suggestion_id, created_at=now, updated_at=now)
        try:
            with db.begin_nested():
                db.add(pref)
        except IntegrityError:
            pref = get_preference(db, user_id=user_id, topic_id=topic_id)   # a racing request created it
    if pref.styles != payload or pref.source != source or pref.suggestion_id != suggestion_id:
        pref.styles, pref.source, pref.suggestion_id, pref.updated_at = payload, source, suggestion_id, now
    if commit:
        db.commit()
        db.refresh(pref)
    return pref


def delete_preference(db: Session, *, user_id, topic_id):
    pref = get_preference(db, user_id=user_id, topic_id=topic_id)
    if pref is None:
        raise AdaptiveError("No preference set for this topic.", 404)
    db.delete(pref)
    db.commit()


def list_preferences(db: Session, *, user_id):
    from learning.models import Topic
    prefs = list(db.execute(
        select(TopicPreference).where(TopicPreference.user_id == user_id).order_by(TopicPreference.id)
    ).scalars())
    topics = {t.id: t for t in db.execute(select(Topic).where(Topic.user_id == user_id)).scalars()}
    return [preference_view(p, topics.get(p.topic_id)) for p in prefs]


# -------------------------------------------------------------- detection

def _occasion_scores(observations):
    return [oc["score"] for oc in ms._occasions(sorted(observations, key=_order))]


def _difficulty_split(items):
    """First-answer accuracy per question difficulty (None where nothing was asked)."""
    out = {}
    for level in ("easy", "medium", "hard"):
        part = [o for o in items if getattr(o, "difficulty", None) == level]
        out[level] = {"items": len(part),
                      "accuracy": _pct(_type_weighted_mean([(o.evidence_type, o.score) for o in part])[0])
                      if part else None}
    return out


def _metrics(topic, observations):
    # first answer per item (the engine's accuracy rule)
    first = {}
    for o in sorted(observations, key=_order):
        first.setdefault(_item(o), o)
    items = list(first.values())
    accuracy = _type_weighted_mean([(o.evidence_type, o.score) for o in items])[0]
    occasions = _occasion_scores(observations)
    failing = [s < mcfg.PASS_SCORE for s in occasions]
    return {
        "distinct_items": len(items),
        "accuracy": _pct(accuracy),
        "study_occasions": len(occasions),
        "failing_occasions": sum(failing),
        "latest_occasion_failed": bool(failing and failing[-1]),
        "by_difficulty": _difficulty_split(items),
        "mastery": topic["mastery"], "level": topic["level"],
        "mastery_status": topic["status"],
        "confidence": topic["confidence"]["level"],
        "dimensions": {d: topic["dimensions"][d]["score"] for d in ms.DIMENSIONS},
        "last_scored_evidence_id": max((getattr(o, "id", 0) or 0 for o in observations), default=0),
    }


def _repeated_difficulty(topic, m, styles_now):
    if m["distinct_items"] < acfg.MIN_ITEMS:
        return None
    if m["accuracy"] is None or m["accuracy"] >= acfg.DIFFICULTY_ACCURACY * 100:
        return None
    if m["failing_occasions"] < acfg.MIN_FAILING_OCCASIONS or not m["latest_occasion_failed"]:
        return None
    if m["mastery_status"] == "ok" and m["mastery"] >= acfg.DIFFICULTY_MASTERY_BELOW:
        return None                                  # the mastery engine disagrees

    easy = m["by_difficulty"]["easy"]
    foundation = (easy["items"] >= acfg.MIN_EASY_ITEMS and easy["accuracy"] is not None
                  and easy["accuracy"] < acfg.EASY_FOUNDATION_ACCURACY * 100)
    explicit_depth = [s for s in styles_now if acfg.STYLES[s]["group"] == "depth" and s != "simpler"]
    if foundation and not explicit_depth:
        wanted = ["simpler", "step_by_step", "analogy"]
        why = (f"Even the easy questions were mostly missed ({easy['accuracy']:g}% of {easy['items']}), "
               "so the basics may need a gentler, step-by-step route.")
    else:
        wanted = ["step_by_step", "examples"]
        why = ("The difficulty does not look like a basics problem, so the suggestion is "
               "worked steps and examples rather than simpler language.")
        if explicit_depth:
            why += (f" Your chosen '{acfg.STYLES[explicit_depth[0]]['label']}' style is kept: "
                    "choosing it was your decision, not a sign of difficulty.")

    reasons = [
        f"{m['distinct_items']} distinct questions answered; first-attempt accuracy {m['accuracy']:g}% "
        f"(below {acfg.DIFFICULTY_ACCURACY * 100:g}%).",
        f"{m['failing_occasions']} of {m['study_occasions']} separate study occasions did not show "
        "understanding, including the most recent one: this is repeated, not an isolated mistake.",
        why,
    ]
    if m["mastery_status"] == "ok":
        reasons.append(f"The mastery engine agrees: mastery {m['mastery']:g} ({m['level']}, "
                       f"{m['confidence']} confidence).")
    return "repeated_difficulty", wanted, reasons


def _retention_decay(topic, m, styles_now):
    d = m["dimensions"]
    if topic["status"] != "ok" or None in (d["accuracy"], d["retention"]):
        return None
    if d["accuracy"] >= acfg.GOOD_ACCURACY and d["retention"] < acfg.LOW_RETENTION:
        return "retention_decay", ["revision", "practice"], [
            f"First-attempt accuracy is good ({d['accuracy']:g}) but later study occasions do not hold "
            f"up (retention {d['retention']:g}, below {acfg.LOW_RETENTION}).",
            "That pattern points to forgetting rather than not understanding, so revision-style "
            "explanations and spaced practice fit better than re-teaching.",
        ]
    return None


def _inconsistent(topic, m, styles_now):
    d = m["dimensions"]
    if topic["status"] != "ok" or None in (d["accuracy"], d["consistency"]):
        return None
    if d["accuracy"] >= acfg.GOOD_ACCURACY and d["consistency"] < acfg.LOW_CONSISTENCY:
        return "inconsistent_performance", ["structured", "examples"], [
            f"Accuracy is good ({d['accuracy']:g}) but only {d['consistency']:g}% of study occasions "
            "showed understanding, so performance is uneven.",
            "A structured layout with worked examples can make the topic easier to apply the same way each time.",
        ]
    return None


def _ready_for_advanced(topic, m, styles_now):
    if (topic["status"] == "ok" and topic["mastery"] >= acfg.ADVANCED_MASTERY
            and topic["confidence"]["level"] in acfg.ADVANCED_CONFIDENCE):
        return "ready_for_advanced", ["advanced", "practice"], [
            f"Mastery is {topic['mastery']:g} ({topic['level']}) with {topic['confidence']['level']} "
            "confidence.",
            "Advanced explanations and challenge questions can extend what is already solid.",
        ]
    return None


_DETECTORS = (_repeated_difficulty, _retention_decay, _inconsistent, _ready_for_advanced)


def detect(topic, observations, styles_now):
    """The suggestion this topic's evidence supports, or None.

    `topic` = Phase 2.1 result, `observations` = its scored evidence rows,
    `styles_now` = the student's current styles for it. Styles the student
    already uses are never suggested again; if nothing new is left there is no
    suggestion."""
    if topic.get("topic_id") is None or not observations:
        return None
    m = _metrics(topic, observations)
    for detector in _DETECTORS:
        hit = detector(topic, m, styles_now)
        if hit is None:
            continue
        pattern, wanted, reasons = hit
        fresh = [s for s in wanted if s not in styles_now]
        if pattern == "repeated_difficulty" and not fresh:
            # Already teaching this way and it still is not landing: the next step
            # is practice and revision, not more of the same.
            fresh = [s for s in ("revision", "practice") if s not in styles_now]
            if fresh:
                reasons = reasons + [
                    "You already use the suggested style for this topic and difficulty continues, "
                    "so practice and revision are suggested next."]
        if not fresh:
            continue
        evidence_level = "confirmed" if topic["status"] == "ok" else "preliminary"
        confidence = topic["confidence"]["level"] if topic["status"] == "ok" else "low"
        if evidence_level == "preliminary":
            reasons = reasons + [
                "Mastery cannot be calculated yet (not enough separate study days), so this "
                "suggestion rests on the answers so far and is marked preliminary."]
        return {
            "topic_id": topic["topic_id"], "topic": topic["topic"], "pattern": pattern,
            "recommended_styles": validate_styles(fresh[: acfg.MAX_STYLES_PER_TOPIC]),
            "reasons": reasons, "metrics": m, "evidence_level": evidence_level,
            "confidence": confidence,
            "trigger_key": f"{pattern}:{m['last_scored_evidence_id']}",
        }
    return None


# ------------------------------------------------------------ suggestions

def suggestion_view(s, topic_label=None):
    return {
        "suggestion_id": s.id, "topic_id": s.topic_id, "topic": topic_label,
        "pattern": s.pattern, "status": s.status, "evidence_level": s.evidence_level,
        "confidence": s.confidence, "recommended_styles": _loads(s.recommended_styles),
        "recommended_style_labels": [acfg.STYLES[x]["label"] for x in _loads(s.recommended_styles)],
        "reasons": _loads(s.reasons), "metrics": _loads(s.metrics), "note": NOTE,
        "created_at": s.created_at, "decided_at": s.decided_at, "decision": s.decision,
        "applied_styles": _loads(s.applied_styles), "baseline": _loads(s.baseline),
    }


def get_suggestion(db: Session, *, user_id, suggestion_id):
    """The user's own suggestion; anyone else's looks like a missing one."""
    if not isinstance(suggestion_id, str):
        return None
    return db.execute(
        select(AdaptationSuggestion).where(
            AdaptationSuggestion.id == suggestion_id, AdaptationSuggestion.user_id == user_id)
    ).scalar_one_or_none()


def _in_cooldown(db, user_id, topic_id, now):
    last = db.execute(
        select(AdaptationSuggestion.decided_at)
        .where(AdaptationSuggestion.user_id == user_id, AdaptationSuggestion.topic_id == topic_id,
               AdaptationSuggestion.decided_at.is_not(None))
        .order_by(AdaptationSuggestion.decided_at.desc()).limit(1)
    ).scalar_one_or_none()
    return last is not None and now - last < acfg.COOLDOWN


def refresh_suggestions(db: Session, *, user_id, topics, now):
    """Bring the stored suggestions up to date with the evidence.

    `topics` = [(mastery result, scored observations)] for the student's
    existing chats. Idempotent: the same evidence never creates a second
    suggestion (unique trigger key), a pending suggestion whose conditions no
    longer hold is expired, one overtaken by newer evidence is superseded, and
    a topic the student recently decided on is left alone (cooldown).
    Returns the number of suggestions created."""
    candidates = {}
    for topic, observations in topics:
        tid = topic.get("topic_id")
        if tid is None:
            continue
        styles_now = current_styles(db, user_id=user_id, topic_id=tid)
        c = detect(topic, observations, styles_now)
        if c is not None:
            candidates[tid] = c

    pending = {
        s.topic_id: s for s in db.execute(
            select(AdaptationSuggestion).where(
                AdaptationSuggestion.user_id == user_id, AdaptationSuggestion.status == "pending")
        ).scalars()
    }

    created = 0
    for tid, old in pending.items():
        c = candidates.get(tid)
        if c is None:
            old.status = "expired"           # the evidence no longer shows this
        elif c["trigger_key"] != old.trigger_key:
            old.status = "superseded"        # newer evidence: a fresh suggestion replaces it
    db.flush()

    for tid, c in candidates.items():
        old = pending.get(tid)
        if old is not None and old.status == "pending":
            continue                          # still valid, nothing to add
        if _in_cooldown(db, user_id, tid, now):
            continue
        exists = db.execute(
            select(AdaptationSuggestion.id).where(
                AdaptationSuggestion.user_id == user_id, AdaptationSuggestion.topic_id == tid,
                AdaptationSuggestion.trigger_key == c["trigger_key"])
        ).first()
        if exists:
            continue                          # this exact evidence state was already handled
        row = AdaptationSuggestion(
            id=uuid.uuid4().hex, user_id=user_id, topic_id=tid, pattern=c["pattern"],
            status="pending", evidence_level=c["evidence_level"], confidence=c["confidence"],
            recommended_styles=json.dumps(c["recommended_styles"]),
            reasons=json.dumps(c["reasons"]), metrics=json.dumps(c["metrics"]),
            trigger_key=c["trigger_key"], created_at=now,
        )
        try:
            with db.begin_nested():
                db.add(row)
            created += 1
        except IntegrityError:
            pass                              # a racing request created the same one
    db.commit()
    return created


def list_suggestions(db: Session, *, user_id, status=None, topic_id=None):
    query = select(AdaptationSuggestion).where(AdaptationSuggestion.user_id == user_id)
    if status:
        query = query.where(AdaptationSuggestion.status == status)
    if topic_id:
        query = query.where(AdaptationSuggestion.topic_id == topic_id)
    return list(db.execute(query.order_by(AdaptationSuggestion.created_at.desc(),
                                          AdaptationSuggestion.id)).scalars())


def respond(db: Session, *, user_id, suggestion_id, decision, styles=None, topic_baseline, now):
    """Record the student's decision: accept (optionally with their own choice
    among the suggested styles) or keep the current approach.

    Returns (suggestion, duplicate). Idempotent: repeating the same decision
    changes nothing; a different decision after one was made is a 409. The
    pending -> decided step is one atomic UPDATE, so two simultaneous requests
    cannot both win."""
    s = get_suggestion(db, user_id=user_id, suggestion_id=suggestion_id)
    if s is None:
        raise AdaptiveError("Suggestion not found.", 404)
    if decision not in ("accept", "keep_current"):
        raise AdaptiveError("decision must be 'accept' or 'keep_current'.", 422)

    if s.status in ("accepted", "declined"):
        if s.decision == decision:
            return s, True
        raise AdaptiveError(f"This suggestion was already decided ({s.decision}).", 409)
    if s.status != "pending":
        raise AdaptiveError(f"This suggestion is {s.status} and can no longer be answered.", 409)

    applied = None
    if decision == "accept":
        recommended = _loads(s.recommended_styles)
        chosen = validate_styles(styles) if styles else recommended
        if not set(chosen) <= set(recommended):
            raise AdaptiveError("styles must be chosen from the suggested styles.", 422)
        applied = chosen
    elif styles:
        raise AdaptiveError("styles only apply when accepting.", 422)

    result = db.execute(
        update(AdaptationSuggestion)
        .where(AdaptationSuggestion.id == s.id, AdaptationSuggestion.user_id == user_id,
               AdaptationSuggestion.status == "pending")
        .values(status="accepted" if decision == "accept" else "declined", decision=decision,
                decided_at=now, applied_styles=json.dumps(applied) if applied else None,
                baseline=json.dumps(topic_baseline))
    )
    if result.rowcount == 0:
        db.rollback()
        s = get_suggestion(db, user_id=user_id, suggestion_id=suggestion_id)
        db.refresh(s)
        if s.decision == decision:
            return s, True
        raise AdaptiveError(f"This suggestion was already decided ({s.decision}).", 409)

    if decision == "accept":
        existing = current_styles(db, user_id=user_id, topic_id=s.topic_id)
        set_preference(db, user_id=user_id, topic_id=s.topic_id,
                       styles=merge_styles(existing, applied), source="suggestion",
                       suggestion_id=s.id, now=now, commit=False)
    db.commit()
    db.refresh(s)
    return s, False


def baseline_for(topic, observations, now):
    """What the topic looked like when the student decided. Evaluation later
    compares NEW evidence against this."""
    m = _metrics(topic, observations) if observations else {}
    return {
        "decided_at": now.isoformat(), "mastery": topic.get("mastery"), "level": topic.get("level"),
        "status": topic.get("status"), "confidence": topic["confidence"]["level"],
        "accuracy": m.get("accuracy"), "distinct_items": m.get("distinct_items", 0),
        "last_scored_evidence_id": m.get("last_scored_evidence_id", 0),
    }
