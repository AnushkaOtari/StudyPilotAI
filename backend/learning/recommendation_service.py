"""Explainable revision recommendations. Deterministic: the same learning
profile always gives the same list, and every item states the evidence and the
confidence behind it. Gemini plays no part.

Types
  repeated_difficulty  the adaptation engine's repeated-difficulty pattern
  needs_revision       a computed mastery below proficient, or a declining trend
  improving            a measured upward trend (encouragement, low priority)
  ready_for_advanced   high mastery, medium+ confidence, not declining
  spaced_revision      solid topic left alone longer than its revision interval
  needs_more_evidence  not enough evidence for any verdict: says what is missing
"""

from datetime import datetime, timedelta

from learning import adaptation_config as acfg
from learning import adaptation_service as adaptation
from learning import progress_config as pcfg

PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
TYPE_ORDER = ("repeated_difficulty", "needs_revision", "spaced_revision", "ready_for_advanced",
              "improving", "needs_more_evidence")


def _rec(kind, topic, priority, reasons, actions, extra=None):
    return {
        "type": kind, "topic_id": topic["topic_id"], "topic": topic["topic"], "priority": priority,
        "confidence": topic["confidence"]["level"], "reasons": reasons, "suggested_actions": actions,
        "evidence": {
            "status": topic["status"], "mastery": topic["mastery"], "level": topic["level"],
            "distinct_items": topic["evidence"]["distinct_items"],
            "study_occasions": topic["evidence"]["study_occasions"],
            "trend": topic["trend"]["direction"], "last_activity": topic["last_activity"],
            **(extra or {}),
        },
    }


def recommend(topics, now, styles_by_topic=None):
    """`topics` = progress_service.analyse_topics() output (with internal
    observations); `styles_by_topic` = {topic_id: [styles]} the student uses."""
    styles_by_topic = styles_by_topic or {}
    out = []
    for t in topics:
        if t["topic_id"] is None:
            continue
        ok = t["status"] == "ok"
        direction = t["trend"]["direction"]
        detected = adaptation.detect(t, t["_observations"], styles_by_topic.get(t["topic_id"], []))
        hard = detected is not None and detected["pattern"] == "repeated_difficulty"

        if hard:
            out.append(_rec(
                "repeated_difficulty", t, "high", detected["reasons"],
                ["Look at the suggested teaching approach for this topic.",
                 "Re-read the relevant part of your notes, then try a few new practice questions."],
                {"adaptation_pattern": "repeated_difficulty",
                 "suggested_styles": detected["recommended_styles"],
                 "evidence_level": detected["evidence_level"]}))
        elif ok and (t["mastery"] < pcfg.ATTENTION_MASTERY_BELOW
                     or (direction == "declining" and t["mastery"] < acfg.ADVANCED_MASTERY)):
            reasons = []
            if t["mastery"] < pcfg.ATTENTION_MASTERY_BELOW:
                reasons.append(f"Mastery is {t['mastery']:g} ({t['level']}), below proficient.")
            if direction == "declining":
                reasons.append(t["trend"]["reason"] + " That is a decline.")
            urgent = t["mastery"] < acfg.NEEDS_REVISION_URGENT_BELOW or direction == "declining"
            out.append(_rec("needs_revision", t, "high" if urgent else "medium", reasons,
                            ["Revise this topic, then answer new questions on a different day."]))

        if direction == "improving" and not hard:
            out.append(_rec("improving", t, "low", [t["trend"]["reason"]],
                            ["Keep going: the recent work on this topic is paying off."]))

        if ok and t["mastery"] >= pcfg.ATTENTION_MASTERY_BELOW and t["last_activity"]:
            interval = acfg.SPACED_INTERVAL_DAYS.get(t["level"])
            last = datetime.fromisoformat(t["last_activity"])
            if interval and now - last >= timedelta(days=interval):
                days = (now - last).days
                out.append(_rec(
                    "spaced_revision", t, "medium",
                    [f"A {t['level']} topic not practised for {days} days (revision is due after "
                     f"{interval} days at this level)."],
                    ["Do a short recall quiz on this topic to keep it fresh."],
                    {"days_since_activity": days, "revision_interval_days": interval}))
            elif (t["mastery"] >= acfg.ADVANCED_MASTERY
                  and t["confidence"]["level"] in acfg.ADVANCED_CONFIDENCE
                  and direction != "declining"):
                out.append(_rec(
                    "ready_for_advanced", t, "low",
                    [f"Mastery is {t['mastery']:g} ({t['level']}) with {t['confidence']['level']} confidence."],
                    ["Try advanced or challenge questions on this topic."]))

        if not ok and t["evidence"]["distinct_items"] > 0:
            out.append(_rec("needs_more_evidence", t, "low", list(t["reasons"]),
                            ["Answer more questions on this topic on separate days so StudyPilot can "
                             "measure it. No score is shown until then."]))

    out.sort(key=lambda r: (PRIORITY_RANK[r["priority"]], TYPE_ORDER.index(r["type"]),
                            r["topic"].casefold()))
    return out
