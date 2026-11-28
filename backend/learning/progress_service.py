"""Learning progress over time, calculated from learning_evidence.

No FastAPI and no clock of its own (callers pass `now`). Nothing here stores
mastery: it is the Phase 2.1 engine, run on the evidence that existed at a
chosen moment.

Why history is exact
--------------------
learning_evidence rows are append-only and carry their own created_at, and the
mastery engine depends on nothing but those rows. So "the student's mastery on
day D" is the engine run over the rows with created_at <= D. The engine's own
rules (first answer per item, 30-minute study occasions, 24-hour retention gap)
are applied to exactly the evidence that existed then, never to later
evidence. Topic merges (aliases) are applied as of their own created_at too,
so a merge made today does not rewrite how a past day looked.
Known limit: evidence of a chat that has since been deleted is excluded from
overall history (as it is from overall mastery); there is no deletion timestamp.
"""

import bisect
from collections import Counter
from datetime import timedelta

from learning import mastery_config as mcfg
from learning import mastery_service as ms
from learning import progress_config as pcfg
from learning.mastery_service import _item, _order, _pct, _type_weighted_mean
from learning.topic_service import TopicResolver


class ProgressError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ------------------------------------------------------------------ periods

def period_start(period, now, rows):
    """Start of the period, or None for "all" with no evidence at all."""
    if period not in pcfg.PERIODS:
        raise ProgressError(f"period must be one of {', '.join(pcfg.PERIODS)}.", 422)
    days = pcfg.PERIODS[period]
    if days is not None:
        return now - timedelta(days=days)
    if not rows:
        return None
    first = min(r.created_at for r in rows)
    return first.replace(hour=0, minute=0, second=0, microsecond=0)


def bucket_ends(start, now, granularity="auto"):
    """The moments history is sampled at: start, start+step, ... and always now.
    Returns (granularity, [datetime, ...]). `auto` picks the finest bucket that
    keeps the series within MAX_HISTORY_POINTS."""
    span_days = max((now - start).total_seconds() / 86400, 0)
    auto = granularity == "auto"
    if auto:
        for name in ("day", "week", "month"):
            if span_days / pcfg.GRANULARITY_DAYS[name] <= pcfg.MAX_HISTORY_POINTS - 1:
                granularity = name
                break
        else:
            granularity = "month"
    if granularity not in pcfg.GRANULARITY_DAYS:
        raise ProgressError("granularity must be auto, day, week or month.", 422)
    step = timedelta(days=pcfg.GRANULARITY_DAYS[granularity])
    if auto and (now - start) / step > pcfg.MAX_HISTORY_POINTS - 1:
        start = now - step * (pcfg.MAX_HISTORY_POINTS - 1)     # very long history: show the latest stretch
    points, t = [], start + step
    while t < now:
        points.append(t)
        t += step
    points = [start] + points + [now]
    if len(points) > pcfg.MAX_HISTORY_POINTS:
        raise ProgressError(
            f"That would be {len(points)} points (maximum {pcfg.MAX_HISTORY_POINTS}); "
            "use a coarser granularity or a shorter period.", 422)
    return granularity, points


# ---------------------------------------------------------- point-in-time

class History:
    """Evidence of one scope, sliceable by time. Build once, query many times."""

    def __init__(self, rows, topics, aliases):
        self.rows = sorted(rows, key=_order)
        self._times = [r.created_at for r in self.rows]
        self._topics = list(topics)
        self._aliases = sorted(aliases, key=lambda a: a.created_at)
        self._cache = {}

    def rows_as_of(self, t):
        return self.rows[: bisect.bisect_right(self._times, t)]

    def resolver_as_of(self, t):
        """Topic identities, with only the merges that already existed at t."""
        return TopicResolver(self._topics, [a for a in self._aliases if a.created_at <= t])

    def mastery_as_of(self, t):
        """The full Phase 2.1 result for the evidence that existed at t."""
        if t not in self._cache:
            self._cache[t] = ms.calculate_topics(self.rows_as_of(t), self.resolver_as_of(t))
        return self._cache[t]


def topics_by_key(result):
    return {t["topic_key"]: t for t in result["topics"]}


def overall_of(result):
    """One honest overall figure for a set of topic results.

    `mastery` is only given when enough of the topics have a mastery score
    (pcfg.MIN_COVERAGE_FOR_OVERALL). With less, the status is "partial" (some
    topics assessed: only their own average is shown, labelled as such) or
    "insufficient_data". A low-coverage average is never presented as overall."""
    topics = result["topics"]
    assessed = [t for t in topics if t["status"] == "ok"]
    coverage = len(assessed) / len(topics) if topics else 0.0
    average = round(sum(t["mastery"] for t in assessed) / len(assessed), 1) if assessed else None
    if not topics:
        status, reason = "insufficient_data", "No topic evidence yet."
    elif not assessed:
        status = "insufficient_data"
        reason = "No topic has enough evidence for a mastery score yet."
    elif coverage < pcfg.MIN_COVERAGE_FOR_OVERALL:
        status = "partial"
        reason = (
            f"Only {len(assessed)} of {len(topics)} topics have enough evidence for a mastery "
            f"score (at least {pcfg.MIN_COVERAGE_FOR_OVERALL * 100:g}% are needed for an overall figure)."
        )
    else:
        status, reason = "ok", None
    return {
        "status": status,
        "mastery": average if status == "ok" else None,
        "level": ms.level_for(average) if status == "ok" else None,
        "assessed_topics_average": average,
        "topics": len(topics),
        "topics_with_mastery": len(assessed),
        "coverage": round(coverage * 100, 1),
        "by_level": dict(Counter(t["level"] for t in assessed)),
        "by_confidence": dict(Counter(t["confidence"]["level"] for t in assessed)),
        "reason": reason,
    }


# -------------------------------------------------------------- history

def _point(t, result):
    overall = overall_of(result)
    return {
        "as_of": t.isoformat(),
        "status": overall["status"],
        "mastery": overall["mastery"],
        "level": overall["level"],
        "assessed_topics_average": overall["assessed_topics_average"],
        "topics": overall["topics"],
        "topics_with_mastery": overall["topics_with_mastery"],
        "coverage": overall["coverage"],
    }


def overall_history(history, points):
    series = []
    for t in points:
        point = _point(t, history.mastery_as_of(t))
        seen = history.rows_as_of(t)
        point["evidence_to_date"] = {
            "rows": len(seen),
            "counts_toward_mastery": sum(
                1 for r in seen if r.score is not None and r.evidence_type in mcfg.TYPE_WEIGHTS),
            "by_type": dict(Counter(r.evidence_type for r in seen)),
        }
        series.append(point)
    return series


def topic_history(history, topic_key, points):
    """The mastery of one topic at each point (None fields while it had no
    evidence or too little)."""
    series = []
    for t in points:
        topic = topics_by_key(history.mastery_as_of(t)).get(topic_key)
        if topic is None:
            series.append({
                "as_of": t.isoformat(), "status": "no_evidence", "mastery": None, "level": None,
                "confidence": "none", "distinct_items": 0, "study_occasions": 0,
            })
            continue
        series.append({
            "as_of": t.isoformat(), "status": topic["status"], "mastery": topic["mastery"],
            "level": topic["level"], "confidence": topic["confidence"]["level"],
            "distinct_items": topic["evidence"]["distinct_items"],
            "study_occasions": topic["evidence"]["study_occasions"],
        })
    return series


# ---------------------------------------------------------------- trends

def _first_answers(observations):
    seen = {}
    for o in sorted(observations, key=_order):
        seen.setdefault(_item(o), o)
    return list(seen.values())


def _accuracy(items):
    value, _ = _type_weighted_mean([(o.evidence_type, o.score) for o in items])
    return value


def recent_performance(observations, now, days=None):
    """First-answer accuracy of items FIRST answered in the last `days` days.
    A short-window view, reported next to (never instead of) long-term mastery;
    with fewer than the engine's minimum item count it gives no percentage."""
    days = days or pcfg.RECENT_WINDOW_DAYS
    since = now - timedelta(days=days)
    items = [o for o in _first_answers(observations) if o.created_at >= since]
    enough = len(items) >= mcfg.MIN_ITEMS
    return {
        "window_days": days,
        "items": len(items),
        "accuracy": _pct(_accuracy(items)) if enough else None,
        "status": "ok" if enough else "insufficient_data",
        "reason": None if enough else
        f"Needs at least {mcfg.MIN_ITEMS} distinct items answered in the last {days} days "
        f"(has {len(items)}).",
    }


def trend_for(topic_now, topic_then, observations, start):
    """improving | stagnating | declining | insufficient_data.

    Mastery change between `start` and now when both ends have a mastery score.
    Otherwise first-answer accuracy of items answered in the period vs before
    it, when both sides have the minimum item count. Otherwise insufficient."""
    if topic_now and topic_now["status"] == "ok" and topic_then and topic_then["status"] == "ok":
        delta = round(topic_now["mastery"] - topic_then["mastery"], 1)
        direction = (
            "improving" if delta >= pcfg.MASTERY_TREND_DELTA
            else "declining" if delta <= -pcfg.MASTERY_TREND_DELTA else "stagnating"
        )
        return {"direction": direction, "basis": "mastery", "delta": delta,
                "from": topic_then["mastery"], "to": topic_now["mastery"],
                "reason": f"Mastery went from {topic_then['mastery']:g} to {topic_now['mastery']:g}."}

    items = _first_answers(observations)
    before = [o for o in items if o.created_at < start]
    inside = [o for o in items if o.created_at >= start]
    if len(before) >= mcfg.MIN_ITEMS and len(inside) >= mcfg.MIN_ITEMS:
        a, b = _pct(_accuracy(before)), _pct(_accuracy(inside))
        delta = round(b - a, 1)
        direction = (
            "improving" if delta >= pcfg.ACCURACY_TREND_DELTA
            else "declining" if delta <= -pcfg.ACCURACY_TREND_DELTA else "stagnating"
        )
        return {"direction": direction, "basis": "accuracy", "delta": delta, "from": a, "to": b,
                "reason": f"First-answer accuracy was {a:g}% before this period and {b:g}% within it "
                          "(mastery is not computable at both ends, so accuracy is used)."}

    return {"direction": "insufficient_data", "basis": "none", "delta": None, "from": None, "to": None,
            "reason": "Not enough evidence before and within this period to tell a direction."}


# -------------------------------------------------- one topic, analysed

def sufficiency(topic):
    """Is there enough evidence for a mastery score, and if not what is missing."""
    if topic["status"] == "ok":
        return {"status": "sufficient", "confidence": topic["confidence"]["level"], "missing": []}
    return {"status": "insufficient", "confidence": "none", "missing": list(topic["reasons"])}


def immediate_checks(rows, resolver, topic_key):
    """Outcomes of the checks right after adapted explanations. Reported for
    information; they are not part of mastery."""
    out = Counter()
    for r in rows:
        if r.evidence_type == ms.IMMEDIATE_TYPE and r.topic:
            ref = resolver.resolve(r.topic)
            if ref and ref.key == topic_key:
                out[r.outcome] += 1
    return {"total": sum(out.values()), "understood": out["understood"],
            "partial": out["partial"], "not_understood": out["not_understood"]}


def last_scored_at(observations):
    return max((o.created_at for o in observations), default=None)


def analyse_topics(rows, history, now, period="30d"):
    """Current mastery of every topic in `rows`, enriched with sufficiency,
    recent performance, trend over the period and last activity.

    `rows` must be the evidence of the scope being shown (the same rows the
    History was built from)."""
    resolver = history.resolver_as_of(now)
    start = period_start(period, now, rows) or now
    then = topics_by_key(history.mastery_as_of(start))

    groups, no_topic = ms.group_topics(rows, resolver)
    topics = []
    for key in sorted(groups):
        g = groups[key]
        topic = ms.calculate_topic(key, g)
        obs = g["scored"]
        analysed = dict(topic)
        analysed["sufficiency"] = sufficiency(topic)
        analysed["recent_performance"] = recent_performance(obs, now)
        analysed["trend"] = trend_for(topic, then.get(key), obs, start)
        analysed["last_activity"] = (last_scored_at(obs).isoformat() if obs else None)
        analysed["immediate_checks"] = immediate_checks(rows, resolver, key)
        analysed["_observations"] = obs          # internal: dropped by public()
        topics.append(analysed)
    return topics, no_topic


def analyse_topic(rows, history, now, period, label):
    """One topic, analysed like analyse_topics. A topic with no evidence in this
    scope is reported as insufficient_data (never as a score of zero)."""
    resolver = history.resolver_as_of(now)
    ref = resolver.resolve(label)
    if ref is None:
        raise ProgressError("Invalid topic.", 422)
    topics, _ = analyse_topics(rows, history, now, period)
    for t in topics:
        if t["topic_key"] == ref.key:
            return t
    base = ms.calculate_one_topic(rows, label, resolver)
    base = dict(base)
    base.update(
        sufficiency=sufficiency(base),
        recent_performance=recent_performance([], now),
        trend=trend_for(None, None, [], period_start(period, now, rows) or now),
        last_activity=None, immediate_checks=immediate_checks(rows, resolver, ref.key),
        _observations=[],
    )
    return base


def public(topic):
    """The topic without internal fields."""
    return {k: v for k, v in topic.items() if not k.startswith("_")}


# ------------------------------------------------------- lists for the UI

def attention_topics(topics):
    """Topics the student should look at: a computed mastery below the
    attention level, or a declining trend. Topics without enough evidence never
    appear here (no verdict without evidence)."""
    out = []
    for t in topics:
        reasons = []
        if t["status"] == "ok" and t["mastery"] < pcfg.ATTENTION_MASTERY_BELOW:
            reasons.append(
                f"Mastery is {t['mastery']:g} ({t['level']}), below {pcfg.ATTENTION_MASTERY_BELOW}."
            )
        if t["trend"]["direction"] == "declining":
            reasons.append(t["trend"]["reason"] + " That is a decline.")
        if reasons:
            out.append({
                "topic_id": t["topic_id"], "topic": t["topic"], "mastery": t["mastery"],
                "level": t["level"], "confidence": t["confidence"], "trend": t["trend"],
                "reasons": reasons,
            })
    out.sort(key=lambda x: (x["mastery"] if x["mastery"] is not None else 101, x["topic"].casefold()))
    return out


def improved_topics(topics):
    out = []
    for t in topics:
        if t["trend"]["direction"] == "improving":
            out.append({
                "topic_id": t["topic_id"], "topic": t["topic"], "mastery": t["mastery"],
                "level": t["level"], "confidence": t["confidence"], "trend": t["trend"],
                "reasons": [t["trend"]["reason"]],
            })
    out.sort(key=lambda x: (-x["trend"]["delta"], x["topic"].casefold()))
    return out


# ------------------------------------------------------------- activity

def activity_summary(rows, start, now, granularity="auto"):
    """What the student did in the period, and how much of it counts toward
    mastery. Counts are of evidence rows (one per answered question / card /
    check / signal)."""
    inside = [r for r in rows if start <= r.created_at <= now]
    scored_types = set(mcfg.TYPE_WEIGHTS)

    def _count(items):
        return {
            "total": len(items),
            "by_source": dict(Counter(r.source for r in items)),
            "by_type": dict(Counter(r.evidence_type for r in items)),
            "by_outcome": dict(Counter(r.outcome for r in items)),
            "counts_toward_mastery": sum(
                1 for r in items if r.score is not None and r.evidence_type in scored_types),
            "not_mastery_evidence": sum(
                1 for r in items if not (r.score is not None and r.evidence_type in scored_types)),
            "distinct_sessions": len({(r.evidence_type, r.chat_id, r.session_id) for r in items}),
            "active_days": len({r.created_at.date() for r in items}),
            "study_occasions": _occasion_count(items),
        }

    granularity, points = bucket_ends(start, now, granularity)
    timeline = []
    for lo, hi in zip(points[:-1], points[1:]):
        # Buckets are (lo, hi], the first one also includes `start`.
        part = [r for r in inside if (lo < r.created_at <= hi) or (lo == start and r.created_at == lo)]
        timeline.append({
            "from": lo.isoformat(), "to": hi.isoformat(), "total": len(part),
            "by_type": dict(Counter(r.evidence_type for r in part)),
            "counts_toward_mastery": sum(
                1 for r in part if r.score is not None and r.evidence_type in scored_types),
        })
    return {
        "from": start.isoformat(), "to": now.isoformat(), "granularity": granularity,
        "summary": _count(inside), "timeline": timeline,
    }


def _occasion_count(items):
    count, previous = 0, None
    for r in sorted(items, key=_order):
        if previous is None or r.created_at - previous >= mcfg.OCCASION_GAP:
            count += 1
        previous = r.created_at
    return count


# ---------------------------------------- reasons behind a mastery change

def explain_change(history, topic_key, rows, t_from, t_to):
    """Why one topic's mastery moved between two moments: the mastery at both,
    each dimension's change, and the evidence that arrived in between."""
    a = topics_by_key(history.mastery_as_of(t_from)).get(topic_key)
    b = topics_by_key(history.mastery_as_of(t_to)).get(topic_key)
    if b is None:
        raise ProgressError("No evidence for this topic.", 404)

    resolver = history.resolver_as_of(t_to)
    new = [r for r in rows
           if t_from < r.created_at <= t_to and r.topic
           and (x := resolver.resolve(r.topic)) and x.key == topic_key]
    scored = [r for r in new if r.score is not None and r.evidence_type in mcfg.TYPE_WEIGHTS]
    seen_before = {_item(o) for o in history.rows_as_of(t_from)
                   if o.topic and (x := resolver.resolve(o.topic)) and x.key == topic_key
                   and o.score is not None and o.evidence_type in mcfg.TYPE_WEIGHTS}
    fresh = [r for r in scored if _item(r) not in seen_before]
    repeats = len(scored) - len(fresh)
    correct = sum(1 for r in fresh if r.score >= mcfg.PASS_SCORE)

    def dim(result, name):
        return result["dimensions"][name]["score"] if result else None

    dims = []
    for name in ms.DIMENSIONS:
        before, after = dim(a, name), dim(b, name)
        delta = round(after - before, 1) if before is not None and after is not None else None
        dims.append({"dimension": name, "from": before, "to": after, "delta": delta,
                     "weight": mcfg.WEIGHTS[name] * 100})

    mastery_from = a["mastery"] if a else None
    mastery_to = b["mastery"]
    delta = round(mastery_to - mastery_from, 1) if mastery_from is not None and mastery_to is not None else None

    reasons = []
    if not new:
        reasons.append("No new evidence arrived in this period, so nothing changed.")
    else:
        reasons.append(
            f"{len(fresh)} new item(s) were answered for the first time ({correct} showed understanding"
            f", {len(fresh) - correct} did not)."
        )
        if repeats:
            reasons.append(f"{repeats} answer(s) repeated earlier items and did not add accuracy evidence.")
        occ_from = a["evidence"]["study_occasions"] if a else 0
        occ_to = b["evidence"]["study_occasions"]
        if occ_to > occ_from:
            reasons.append(f"{occ_to - occ_from} new study occasion(s) were added (consistency).")
        d_from = a["evidence"]["delayed_items"] if a else 0
        if b["evidence"]["delayed_items"] > d_from:
            reasons.append(
                f"{b['evidence']['delayed_items'] - d_from} item(s) were answered "
                f"{mcfg.MIN_RETENTION_GAP.total_seconds() / 3600:g}+ hours after first study (retention)."
            )
    if mastery_from is None and mastery_to is not None:
        reasons.append(f"Mastery became calculable in this period: {mastery_to:g}.")
    elif mastery_from is not None and mastery_to is None:
        reasons.append("Mastery is no longer calculable (the evidence rules changed what counts).")
    elif delta is not None and delta != 0:
        biggest = max((d for d in dims if d["delta"] is not None),
                      key=lambda d: abs(d["delta"] * d["weight"]), default=None)
        reasons.append(
            f"Mastery {'rose' if delta > 0 else 'fell'} by {abs(delta):g} points"
            + (f", mostly because {biggest['dimension']} moved from {biggest['from']:g} to "
               f"{biggest['to']:g}." if biggest and biggest["delta"] else ".")
        )
    elif delta == 0 and new:
        reasons.append("New evidence did not move mastery.")
    if mastery_to is None:
        reasons.extend(b["reasons"])

    return {
        "topic_id": b["topic_id"], "topic": b["topic"],
        "from": {"as_of": t_from.isoformat(), "status": a["status"] if a else "no_evidence",
                 "mastery": mastery_from, "level": a["level"] if a else None},
        "to": {"as_of": t_to.isoformat(), "status": b["status"], "mastery": mastery_to, "level": b["level"]},
        "mastery_delta": delta,
        "dimensions": dims,
        "new_evidence": {
            "rows": len(new),
            "scored_items_first_answered": len(fresh),
            "showed_understanding": correct,
            "did_not_show_understanding": len(fresh) - correct,
            "repeat_answers_not_counted": repeats,
            "by_type": dict(Counter(r.evidence_type for r in new)),
        },
        "reasons": reasons,
    }


# --------------------------------------------------------------- documents

def documents_progress(rows_by_scope, history_for, now, period="30d"):
    """Progress per (chat, document). `rows_by_scope` = {(chat_id, document): rows}
    and `history_for(rows)` builds a History for them. Evidence of one document
    never enters another's figures (a NULL document = quizzes over the whole
    chat, shown as its own entry)."""
    out = []
    for (chat_id, document), rows in sorted(rows_by_scope.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        history = history_for(rows)
        topics, _ = analyse_topics(rows, history, now, period)
        start = period_start(period, now, rows) or now
        then = overall_of(history.mastery_as_of(start))
        current = overall_of(history.mastery_as_of(now))
        delta = (round(current["mastery"] - then["mastery"], 1)
                 if current["status"] == "ok" and then["status"] == "ok" else None)
        scored = [r for r in rows if r.score is not None and r.evidence_type in mcfg.TYPE_WEIGHTS]
        out.append({
            "chat_id": chat_id, "document": document,
            "overall": current,
            "change_over_period": {"period": period, "delta": delta,
                                   "from": then["mastery"], "to": current["mastery"]},
            "topics": [
                {"topic_id": t["topic_id"], "topic": t["topic"], "status": t["status"],
                 "mastery": t["mastery"], "level": t["level"], "confidence": t["confidence"]["level"],
                 "trend": t["trend"]["direction"]}
                for t in topics
            ],
            "evidence": {
                "rows": len(rows), "scored": len(scored),
                "by_type": dict(Counter(r.evidence_type for r in rows)),
                "last_activity": max(r.created_at for r in rows).isoformat() if rows else None,
            },
        })
    return out
