"""Topic mastery, calculated on demand from learning_evidence.

Pure calculation: no FastAPI, no clock (the result depends only on the stored
rows and their timestamps, so the same evidence always gives the same answer).
Nothing is copied into another table.

    mastery = 100 * (0.50 * accuracy + 0.25 * consistency + 0.25 * retention)

All three dimensions must be computable, otherwise the topic is reported as
`insufficient_data`. A missing dimension is never treated as 0 and its weight is
never handed to the other dimensions.
"""

import re
from collections import Counter
from itertools import groupby

from sqlalchemy import select

from learning import mastery_config as cfg
from learning.models import LearningEvidence
from learning.topic_identity import PlainResolver, normalize_topic_key

DIMENSIONS = ("accuracy", "consistency", "retention")
SIGNAL_TYPE = "difficulty_signal"
# The short check right after an adapted explanation. It is stored as evidence but
# is NOT in TYPE_WEIGHTS: understanding something minutes after being taught it is
# not long-term mastery, so it can never raise (or lower) a mastery score.
IMMEDIATE_TYPE = "adaptive_check"


# ------------------------------------------------------------------ helpers

def topic_key(topic):
    """Same topic = same key, by the formatting rules in learning/topic_identity.py
    (case, spacing, Unicode form, dashes/quotes, trailing punctuation). Related
    but different topics ("Cell Biology" / "Cell Structure") stay different."""
    return normalize_topic_key(topic)


def level_for(mastery):
    for level, lowest in cfg.LEVELS:
        if mastery >= lowest:
            return level
    return cfg.LEVELS[-1][0]


def _pct(value):
    return None if value is None else round(value * 100, 1)


def _type_weighted_mean(pairs):
    """pairs: [(evidence_type, score 0-1)]. Mean of each type, combined with the
    type weights of the types present. Returns (value or None, breakdown)."""
    by_type = {}
    for evidence_type, score in pairs:
        by_type.setdefault(evidence_type, []).append(score)
    if not by_type:
        return None, {}
    total = sum(cfg.TYPE_WEIGHTS[t] for t in by_type)
    value = sum(cfg.TYPE_WEIGHTS[t] * (sum(s) / len(s)) for t, s in by_type.items()) / total
    breakdown = {
        t: {
            "items": len(s),
            "average": _pct(sum(s) / len(s)),
            "weight": round(cfg.TYPE_WEIGHTS[t] / total, 3),
        }
        for t, s in by_type.items()
    }
    return value, breakdown


def _item(o):
    return (o.evidence_type, o.chat_id, o.item_key)


def _order(o):
    return (o.created_at, getattr(o, "id", 0) or 0)


def requirements():
    """The thresholds, as the API reports them."""
    return {
        "weights": dict(cfg.WEIGHTS),
        "levels": [{"level": name, "from": lowest} for name, lowest in cfg.LEVELS],
        "type_weights_in_accuracy": dict(cfg.TYPE_WEIGHTS),
        "min_distinct_items": cfg.MIN_ITEMS,
        "min_study_occasions": cfg.MIN_OCCASIONS,
        "min_delayed_items": cfg.MIN_DELAYED_ITEMS,
        "same_occasion_within_minutes": cfg.OCCASION_GAP.total_seconds() / 60,
        "retention_gap_hours": cfg.MIN_RETENTION_GAP.total_seconds() / 3600,
        "occasion_pass_score": cfg.PASS_SCORE * 100,
    }


# ------------------------------------------------------- one topic's mastery

def _occasions(observations):
    """Split time-ordered observations into study occasions. Inside an
    occasion an item counts once (its first answer): retrying a question
    straight away does not add evidence."""
    groups, current, previous = [], [], None
    for o in observations:
        if previous is not None and o.created_at - previous.created_at >= cfg.OCCASION_GAP:
            groups.append(current)
            current = []
        current.append(o)
        previous = o
    if current:
        groups.append(current)

    occasions = []
    for group in groups:
        seen, items = set(), []
        for o in group:
            if _item(o) not in seen:
                seen.add(_item(o))
                items.append(o)
        score, _ = _type_weighted_mean([(o.evidence_type, o.score) for o in items])
        occasions.append({
            "start": group[0].created_at,
            "end": group[-1].created_at,
            "items": items,
            "score": score,
        })
    return occasions


def calculate_topic(key, group):
    """`group` = {"scored": [rows], "skipped": n, "signals": n, "variants": Counter}"""
    observations = sorted(group["scored"], key=_order)
    variants = group["variants"]
    # The stored canonical label when the topic has an identity, else the most
    # common spelling in the evidence.
    name = group.get("canonical") or sorted(
        variants, key=lambda n: (-variants[n], group["first_seen"][n])
    )[0]

    # ---- accuracy: each distinct item once, by its FIRST answer. Later answers
    # to the same question are informed by the revealed answer, so repeating a
    # question can never raise accuracy.
    first_answers = {}
    for o in observations:
        first_answers.setdefault(_item(o), o)
    items = list(first_answers.values())
    accuracy, accuracy_detail = _type_weighted_mean([(o.evidence_type, o.score) for o in items])

    # ---- consistency & retention work on study occasions
    occasions = _occasions(observations)
    baseline_end = occasions[0]["end"] if occasions else None
    delayed = [
        oc for oc in occasions[1:] if oc["start"] - baseline_end >= cfg.MIN_RETENTION_GAP
    ]
    delayed_items = sum(len(oc["items"]) for oc in delayed)

    counts = {
        "scored_observations": len(observations),
        "distinct_items": len(items),
        "repeat_answers_not_counted": len(observations) - len(items),
        "study_occasions": len(occasions),
        "delayed_items": delayed_items,
        "skipped_ignored": group["skipped"],
        "difficulty_signals_ignored": group["signals"],
        "immediate_checks_ignored": group.get("immediate", 0),
        "by_type": {
            t: {
                "observations": sum(1 for o in observations if o.evidence_type == t),
                "items": sum(1 for o in items if o.evidence_type == t),
            }
            for t in cfg.TYPE_WEIGHTS
        },
    }

    reasons = {}
    values = {}

    if len(items) >= cfg.MIN_ITEMS:
        values["accuracy"] = accuracy
    else:
        reasons["accuracy"] = (
            f"Needs at least {cfg.MIN_ITEMS} distinct answered items on this topic "
            f"(has {len(items)})."
        )

    if len(occasions) >= cfg.MIN_OCCASIONS:
        passed = sum(1 for oc in occasions if oc["score"] >= cfg.PASS_SCORE)
        values["consistency"] = passed / len(occasions)
    else:
        reasons["consistency"] = (
            f"Needs evidence from at least {cfg.MIN_OCCASIONS} separate study occasions "
            f"(has {len(occasions)}). Many answers in one sitting count as one occasion."
        )

    if delayed_items >= cfg.MIN_DELAYED_ITEMS:
        values["retention"] = sum(oc["score"] for oc in delayed) / len(delayed)
    else:
        hours = cfg.MIN_RETENTION_GAP.total_seconds() / 3600
        reasons["retention"] = (
            f"Needs at least {cfg.MIN_DELAYED_ITEMS} items answered {hours:g}+ hours after "
            f"the topic was first studied (has {delayed_items})."
        )

    dimensions = {
        d: {"score": _pct(values.get(d)), "available": d in values, "reason": reasons.get(d)}
        for d in DIMENSIONS
    }
    detail = {
        "accuracy": {"by_type": accuracy_detail, "rule": "first answer to each distinct item"},
        "consistency": {
            "occasions": [
                {"start": oc["start"].isoformat(), "items": len(oc["items"]), "score": _pct(oc["score"])}
                for oc in occasions
            ],
            "rule": f"share of study occasions scoring at least {cfg.PASS_SCORE * 100:g}%",
        },
        "retention": {
            "first_occasion_score": _pct(occasions[0]["score"]) if occasions else None,
            "delayed_occasions": [
                {"start": oc["start"].isoformat(), "items": len(oc["items"]), "score": _pct(oc["score"])}
                for oc in delayed
            ],
            "rule": "average score of the occasions that came a day or more after first study",
        },
    }

    labels = [
        {"name": n, "evidence": variants[n]}
        for n in sorted(variants, key=lambda n: (-variants[n], group["first_seen"][n]))
    ]
    result = {
        "topic": name,
        "topic_id": group.get("id"),
        "canonical_topic": name,
        "topic_key": key,
        "original_topic_labels": labels,
        "variants": labels,
        "evidence": counts,
        "dimensions": dimensions,
        "calculation": detail,
    }

    if len(values) < len(DIMENSIONS):
        result.update(
            status="insufficient_data",
            mastery=None,
            level=None,
            confidence={"level": "none", "basis": "Not enough evidence to calculate mastery."},
            reasons=[reasons[d] for d in DIMENSIONS if d in reasons],
            explanation=(
                "No mastery score yet: "
                + " ".join(reasons[d] for d in DIMENSIONS if d in reasons)
                + " Unavailable dimensions are not counted as zero."
            ),
        )
        return result

    mastery = round(100 * sum(cfg.WEIGHTS[d] * values[d] for d in DIMENSIONS), 1)
    level = level_for(mastery)
    result.update(
        status="ok",
        mastery=mastery,
        level=level,
        confidence=_confidence(len(items), len(occasions), delayed_items),
        reasons=[],
        explanation=_explain(mastery, level, dimensions, counts),
    )
    return result


def _confidence(items, occasions, delayed_items):
    have = {"items": items, "occasions": occasions, "delayed_items": delayed_items}
    for level, need in cfg.CONFIDENCE:
        if all(have[k] >= v for k, v in need.items()):
            return {"level": level, "basis": f"{items} items, {occasions} study occasions, {delayed_items} delayed items."}
    return {
        "level": "low",
        "basis": f"{items} items, {occasions} study occasions, {delayed_items} delayed items: "
                 "the minimum needed, so treat the score as a rough guide.",
    }


def _explain(mastery, level, dimensions, counts):
    w = cfg.WEIGHTS
    parts = [
        f"Mastery {mastery:g} ({level}) = {w['accuracy'] * 100:g}% accuracy ({dimensions['accuracy']['score']:g})"
        f" + {w['consistency'] * 100:g}% consistency ({dimensions['consistency']['score']:g})"
        f" + {w['retention'] * 100:g}% retention ({dimensions['retention']['score']:g}).",
        f"Based on {counts['distinct_items']} distinct items over {counts['study_occasions']} "
        f"study occasions, {counts['delayed_items']} of them answered {cfg.MIN_RETENTION_GAP.total_seconds() / 3600:g}+ "
        "hours after first study.",
        "Quiz answers are checked by the server and count most; flashcard and understanding-check "
        "ratings are self-reported and count less.",
    ]
    ignored = []
    if counts["repeat_answers_not_counted"]:
        ignored.append(f"{counts['repeat_answers_not_counted']} repeat answer(s) to the same item")
    if counts["skipped_ignored"]:
        ignored.append(f"{counts['skipped_ignored']} skipped question(s)")
    if counts["difficulty_signals_ignored"]:
        ignored.append(f"{counts['difficulty_signals_ignored']} difficulty signal(s)")
    if counts["immediate_checks_ignored"]:
        ignored.append(
            f"{counts['immediate_checks_ignored']} immediate check(s) after an adapted explanation"
        )
    if ignored:
        parts.append("Not counted toward accuracy: " + ", ".join(ignored) + ".")
    return " ".join(parts)


# ------------------------------------------------------------ whole scopes

def _original(topic):
    return re.sub(r"\s+", " ", topic).strip()


def _empty_group(name, ref=None):
    return {"scored": [], "skipped": 0, "signals": 0, "immediate": 0,
            "variants": Counter({name: 0}), "first_seen": {name: 0},
            "id": ref.id if ref else None, "canonical": ref.label if ref else None}


def group_topics(rows, resolver=None):
    """Sort evidence rows into topics. Returns (groups, scored_without_topic).

    The resolver decides which rows are the same topic (default: the normalized
    key alone; with a database: the user's stored topic identities and aliases).
    Nothing is merged by similarity, and every original spelling is kept.
    Skipped questions and difficulty signals are counted but never become
    scored observations."""
    resolver = resolver or PlainResolver()
    groups, no_topic = {}, 0
    for r in rows:
        scored = r.score is not None and r.evidence_type in cfg.TYPE_WEIGHTS
        ref = resolver.resolve(r.topic) if r.topic and r.topic.strip() else None
        if ref is None:
            no_topic += 1 if scored else 0
            continue
        original = _original(r.topic)
        g = groups.setdefault(ref.key, _empty_group(original, ref))
        g["variants"][original] += 1
        g["first_seen"].setdefault(original, len(g["first_seen"]))
        if r.evidence_type == SIGNAL_TYPE:
            g["signals"] += 1
        elif r.evidence_type == IMMEDIATE_TYPE:
            g["immediate"] += 1
        elif scored:
            g["scored"].append(r)
        else:
            g["skipped"] += 1
    return groups, no_topic


def calculate_topics(rows, resolver=None):
    groups, no_topic = group_topics(rows, resolver)
    topics = sorted(
        (calculate_topic(key, g) for key, g in groups.items()),
        key=lambda t: t["topic_key"],
    )
    return {
        "topics": topics,
        "summary": {
            "topics": len(topics),
            "with_mastery": sum(1 for t in topics if t["status"] == "ok"),
            "insufficient_data": sum(1 for t in topics if t["status"] != "ok"),
        },
        "scored_evidence_without_topic": no_topic,
        "requirements": requirements(),
    }


def calculate_one_topic(rows, topic, resolver=None):
    """Mastery of one topic. A topic with no evidence is `insufficient_data`,
    exactly like a topic with too little evidence."""
    resolver = resolver or PlainResolver()
    ref = resolver.resolve(topic)
    if ref is None:
        raise ValueError("not a usable topic name")
    groups, _ = group_topics(rows, resolver)
    return calculate_topic(ref.key, groups.get(ref.key) or _empty_group(_original(topic), ref))


def topic_by_document(rows, topic, resolver=None):
    """The same topic calculated separately for each (chat, document) the
    evidence came from. Evidence of one document never enters another's score."""
    resolver = resolver or PlainResolver()
    ref = resolver.resolve(topic)
    own = [r for r in rows if r.topic and (x := resolver.resolve(r.topic)) and x.key == ref.key]
    own.sort(key=lambda r: (r.chat_id, r.document or ""))
    out = []
    for (chat_id, document), part in groupby(own, key=lambda r: (r.chat_id, r.document)):
        out.append({
            "chat_id": chat_id, "document": document,
            "mastery": calculate_one_topic(list(part), topic, resolver),
        })
    return out


# ------------------------------------------------------------------ reading

def load_evidence(db, *, user_id, chat_id=None, document=None, chat_ids=None):
    """The user's evidence rows for one scope. Always limited to `user_id`.
    `document` is an exact match, so evidence recorded for "all documents"
    (document NULL) is never counted as belonging to a particular PDF."""
    query = select(LearningEvidence).where(LearningEvidence.user_id == user_id)
    if chat_id is not None:
        query = query.where(LearningEvidence.chat_id == chat_id)
    if document is not None:
        query = query.where(LearningEvidence.document == document)
    if chat_ids is not None:
        query = query.where(LearningEvidence.chat_id.in_(list(chat_ids)))
    return list(db.execute(query.order_by(LearningEvidence.id)).scalars())


def user_chat_ids(db, *, user_id):
    return [
        c for (c,) in db.execute(
            select(LearningEvidence.chat_id).where(LearningEvidence.user_id == user_id).distinct()
        )
    ]
