"""Personalized explanations: the bridge between the adaptation decisions and
the existing Gemini + RAG pipeline.

This module does NOT retrieve or generate anything itself. It decides the
teaching styles, writes the guidance text, and records what happened; the
retrieval, prompt, Gemini call and citation validation are the existing
rag.rag_pipeline.ask_rag path (extended with an optional `adaptation` argument).
So the explanation stays grounded in the uploaded notes and keeps validated
citations. Gemini writes educational text only: the mastery figures and every
adaptation decision come from the backend, and the prompt forbids Gemini from
stating or judging mastery.
"""

import json
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from learning import adaptation_config as acfg
from learning import adaptation_service as adaptation
from learning import service as evidence_service
from learning.models import AdaptiveExplanation

NOT_FOUND_ANSWER = "I couldn't find this information in the uploaded notes."

STYLE_SOURCES = ("explicit", "suggestion", "preference", "default")


def resolve_styles(db: Session, *, user_id, topic_id, explicit=None, suggestion=None):
    """Which styles apply, and where they came from. Priority: what the student
    asks for in this request > the suggestion being previewed > the student's
    saved preference for the topic > the standard explanation."""
    if explicit:
        return adaptation.validate_styles(explicit), "explicit"
    if suggestion is not None:
        return json.loads(suggestion.recommended_styles), "suggestion"
    saved = adaptation.current_styles(db, user_id=user_id, topic_id=topic_id)
    if saved:
        return saved, "preference"
    return [], "default"


def teaching_guidance(styles, topic_label, topic_result, pattern=None):
    """The block added to the Gemini prompt. The profile is qualitative on
    purpose: Gemini gets what it needs to pitch the explanation, and is told not
    to report or judge mastery."""
    lines = [f"Topic: {topic_label}."]
    if styles:
        lines.append("The student chose / was offered this teaching approach for this topic:")
        lines += [f"- {acfg.STYLES[s]['label']}: {acfg.STYLES[s]['prompt']}" for s in styles]
    else:
        lines.append("No special teaching approach: give a clear, standard explanation.")

    if topic_result and topic_result["status"] == "ok":
        lines.append(
            f"Background for pitching the level (do not repeat it to the student): their topic level is "
            f"'{topic_result['level']}' with {topic_result['confidence']['level']} confidence.")
    else:
        lines.append("There is not enough history yet to know the student's level on this topic; "
                     "do not assume one.")
    if pattern == "repeated_difficulty":
        lines.append("The student has found this topic hard repeatedly: be patient, check each idea "
                     "before building on it, and do not be condescending.")
    elif pattern == "ready_for_advanced":
        lines.append("The student is doing well here: do not re-teach the basics.")

    lines += [
        "A preferred style is a choice about presentation, not a sign of ability. Never describe the "
        "student as weak, slow or advanced.",
        "Do not state, estimate or comment on mastery, scores, percentages or whether the student "
        "has 'mastered' anything. You do not know that; the app measures it.",
        "Facts must come only from the CURRENT PDF CONTEXT. Analogies, examples and practice questions "
        "may be new, but present them as illustrations, and never add facts about the topic that the "
        "context does not support.",
    ]
    return "\n".join(lines)


def build_adaptation(styles, topic_label, topic_result, *, remember, pattern=None):
    """The `adaptation` argument of rag_pipeline.ask_rag."""
    return {
        "guidance": teaching_guidance(styles, topic_label, topic_result, pattern),
        # Detailed/advanced explanations get the long answer mode; the rest the
        # medium one. Never the 3-5 line "short" mode: step-by-step needs room.
        "mode": "detailed" if {"detailed", "advanced"} & set(styles) else "normal",
        "remember": remember,
    }


def explanation_question(topic_label, question):
    return (question or "").strip() or f"Explain the topic '{topic_label}' from my notes."


def record_explanation(db: Session, *, user_id, topic_id, chat_id, document, styles, style_source,
                       suggestion_id, is_preview, answer_found, now):
    row = AdaptiveExplanation(
        id=uuid.uuid4().hex, user_id=user_id, topic_id=topic_id, chat_id=chat_id, document=document,
        styles=json.dumps(styles), style_source=style_source, suggestion_id=suggestion_id,
        is_preview=is_preview, answer_found=answer_found, created_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_explanation(db: Session, *, user_id, explanation_id):
    """The user's own explanation; anyone else's looks like a missing one."""
    if not isinstance(explanation_id, str):
        return None
    row = db.get(AdaptiveExplanation, explanation_id)
    return row if row is not None and row.user_id == user_id else None


def record_immediate_check(db: Session, *, user_id, explanation, topic_label, result):
    """The short check after an adapted explanation. Stored as identifiable
    evidence (evidence_type 'adaptive_check', one per explanation) with no score:
    it is not mastery evidence, and the mastery engine counts and reports it as
    ignored. Returns (row, created); a repeated check keeps the first result."""
    if explanation.is_preview:
        raise adaptation.AdaptiveError("A preview cannot be checked: accept the suggestion first.", 409)
    if not explanation.answer_found:
        raise adaptation.AdaptiveError(
            "The notes did not contain this explanation, so there is nothing to check.", 409)
    if result not in evidence_service.CHECK_SCORES:
        raise adaptation.AdaptiveError("result must be understood, partial or not_understood.", 422)
    return evidence_service.record_evidence(
        db, user_id=user_id, chat_id=explanation.chat_id, document=explanation.document,
        source=evidence_service.SOURCE_CHAT, evidence_type="adaptive_check",
        session_id=explanation.id, item_key="immediate_check",
        outcome=result, score=None, topic=topic_label,
    )
