"""Did an accepted adaptation appear to help?

Deliberately cautious. The question is answered from independent, time-separated
evidence only:

  * "after" = items FIRST answered at least EVAL_MIN_GAP after the student
    accepted (not same-sitting answers, not repeats of earlier questions);
  * the short check right after an adapted explanation (adaptive_check) is
    reported separately and never counted: understanding minutes after being
    taught is not learning;
  * with fewer than the minimum items / study occasions the verdict is
    "insufficient_evidence", and if no adapted explanation was used since
    accepting it is "not_applied".

Every verdict is an association (before vs after), never a proven cause.
"""

import json
from collections import Counter

from sqlalchemy import select

from learning import adaptation_config as acfg
from learning import mastery_service as ms
from learning.mastery_service import _item, _order, _pct, _type_weighted_mean
from learning.models import AdaptiveExplanation, LearningEvidence

VERDICTS = ("improved", "no_clear_change", "declined", "insufficient_evidence", "not_applied")


def adaptive_usage(db, *, user_id, topic_id, since, styles):
    """Adapted (non-preview) explanations the student used on this topic since
    `since`, and how the immediate checks after them went."""
    explanations = [
        e for e in db.execute(
            select(AdaptiveExplanation).where(
                AdaptiveExplanation.user_id == user_id, AdaptiveExplanation.topic_id == topic_id,
                AdaptiveExplanation.is_preview.is_(False), AdaptiveExplanation.answer_found.is_(True),
                AdaptiveExplanation.created_at > since)
        ).scalars()
        if set(json.loads(e.styles)) & set(styles)
    ]
    ids = [e.id for e in explanations]
    checks = Counter()
    if ids:
        for outcome in db.execute(
            select(LearningEvidence.outcome).where(
                LearningEvidence.user_id == user_id,
                LearningEvidence.evidence_type == ms.IMMEDIATE_TYPE,
                LearningEvidence.session_id.in_(ids))
        ).scalars():
            checks[outcome] += 1
    return {
        "explanations_used": len(explanations),
        "immediate_checks": {
            "total": sum(checks.values()), "understood": checks["understood"],
            "partial": checks["partial"], "not_understood": checks["not_understood"],
            "counts_toward_mastery": False,
            "note": "Immediate understanding right after an explanation. It is not mastery or retention "
                    "evidence and is never counted in the mastery score.",
        },
    }


def _first_answers(observations):
    seen = {}
    for o in sorted(observations, key=_order):
        seen.setdefault(_item(o), o)
    return list(seen.values())


def _occasions(rows):
    n, prev = 0, None
    from learning import mastery_config as mcfg
    for r in sorted(rows, key=_order):
        if prev is None or r.created_at - prev >= mcfg.OCCASION_GAP:
            n += 1
        prev = r.created_at
    return n


def evaluate(suggestion, topic_now, observations, usage):
    """The evaluation of one ACCEPTED suggestion. Pure: `observations` are the
    topic's scored evidence rows, `topic_now` its current mastery result."""
    decided = suggestion.decided_at
    baseline = json.loads(suggestion.baseline) if suggestion.baseline else {}
    applied = json.loads(suggestion.applied_styles) if suggestion.applied_styles else []
    cutoff = decided + acfg.EVAL_MIN_GAP

    first = _first_answers(observations)
    before = [o for o in first if o.created_at <= decided]
    after = [o for o in first if o.created_at >= cutoff]
    skipped_soon = [o for o in first if decided < o.created_at < cutoff]
    acc_before = _pct(_type_weighted_mean([(o.evidence_type, o.score) for o in before])[0]) if before else None
    acc_after = _pct(_type_weighted_mean([(o.evidence_type, o.score) for o in after])[0]) if after else None
    occasions_after = _occasions(after)

    mastery_before, mastery_now = baseline.get("mastery"), topic_now.get("mastery") if topic_now else None
    mastery_delta = (round(mastery_now - mastery_before, 1)
                     if mastery_before is not None and mastery_now is not None else None)

    delta = None
    if usage["explanations_used"] == 0:
        verdict = "not_applied"
        why = ("No adapted explanation with these styles has been used since the suggestion was accepted, "
               "so there is nothing to compare yet.")
    elif len(after) < acfg.EVAL_MIN_POST_ITEMS or occasions_after < acfg.EVAL_MIN_POST_OCCASIONS or acc_before is None:
        verdict = "insufficient_evidence"
        why = (f"Needs at least {acfg.EVAL_MIN_POST_ITEMS} new items over {acfg.EVAL_MIN_POST_OCCASIONS} "
               f"separate study occasions, answered {acfg.EVAL_MIN_GAP.total_seconds() / 3600:g}+ hours after "
               f"accepting (has {len(after)} items, {occasions_after} occasions).")
    else:
        delta = round(acc_after - acc_before, 1)
        verdict = ("improved" if delta >= acfg.EVAL_ACCURACY_DELTA
                   else "declined" if delta <= -acfg.EVAL_ACCURACY_DELTA else "no_clear_change")
        why = (f"First-attempt accuracy on new questions was {acc_before:g}% before and {acc_after:g}% "
               f"after ({delta:+g} points).")

    return {
        "suggestion_id": suggestion.id, "topic_id": suggestion.topic_id,
        "pattern": suggestion.pattern, "applied_styles": applied,
        "decided_at": decided.isoformat(),
        "verdict": verdict, "explanation": why,
        "accuracy": {"before": acc_before, "after": acc_after, "delta": delta,
                     "items_before": len(before), "items_after": len(after),
                     "occasions_after": occasions_after,
                     "items_too_soon_not_counted": len(skipped_soon)},
        "mastery": {"before": mastery_before, "now": mastery_now, "delta": mastery_delta},
        "usage": usage,
        "evidence_nature": "association",
        "caveat": acfg.CAUSAL_CAVEAT,
    }


def effectiveness(evaluations):
    """Per teaching style (and overall): how the evaluated accepted adaptations
    went. "appears_helpful" needs enough evaluated cases and a clear majority
    improving; it is still an association, and the caveat travels with it."""
    def summarise(items):
        counts = Counter(e["verdict"] for e in items)
        evaluated = counts["improved"] + counts["no_clear_change"] + counts["declined"]
        if evaluated < acfg.EFFECTIVENESS_MIN_EVALUATED:
            label = "insufficient_evidence"
        elif (counts["improved"] / evaluated >= acfg.EFFECTIVENESS_HELPFUL_SHARE
              and counts["declined"] / evaluated <= acfg.EFFECTIVENESS_MAX_DECLINED_SHARE):
            label = "appears_helpful"
        else:
            label = "inconclusive"
        return {"accepted": len(items), "evaluated": evaluated,
                "verdicts": {v: counts[v] for v in VERDICTS}, "assessment": label}

    styles = {}
    for e in evaluations:
        for s in e["applied_styles"]:
            styles.setdefault(s, []).append(e)
    return {
        "overall": summarise(evaluations),
        "by_style": {
            s: {"label": acfg.STYLES[s]["label"], **summarise(items)} for s, items in sorted(styles.items())
        },
        "minimum_evaluated_cases": acfg.EFFECTIVENESS_MIN_EVALUATED,
        "evidence_nature": "association",
        "caveat": acfg.CAUSAL_CAVEAT,
    }
