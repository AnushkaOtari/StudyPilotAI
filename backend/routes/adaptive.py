"""Adaptive learning: teaching preferences, adaptation suggestions, personalized
explanations and the evaluation of whether an adaptation seems to help.

The backend decides WHEN to suggest a different approach (deterministic rules in
learning/adaptation_service.py, from the mastery engine and the evidence). The
student decides whether to use it. Gemini only writes the explanation text, via
the existing RAG pipeline. The user id always comes from the login token; every
lookup is limited to the user's own topics, suggestions and explanations, and
another user's id is simply "not found".

Adaptation is judged on the student's overall evidence for a topic (all of their
existing chats), because a teaching preference belongs to the topic, not to one PDF.
"""

import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.database import get_db
from auth.models import User
from auth.router import get_current_user
from learning import adaptation_config as acfg
from learning import adaptation_eval
from learning import adaptation_service as adaptation
from learning import adaptive_explain as explain_service
from learning.adaptation_refresh import Overall, refresh_for_user
from learning import clock
from learning import mastery_service as ms
from learning import progress_service as ps
from learning import topic_service
from learning.topic_identity import normalize_topic_key
from rag import rag_pipeline
from routes.learning import check_chat_context
from routes.mastery import _rows_and_resolver
from routes.progress import _history
from schemas.adaptive_schema import (
    CheckResponse,
    DecisionResponse,
    EffectivenessResponse,
    EvaluationResponse,
    ExplainRequest,
    ExplanationResponse,
    PreferenceCreate,
    PreferenceInfo,
    PreferenceList,
    PreferenceUpdate,
    PreviewRequest,
    StylesResponse,
    SuggestionDecision,
    SuggestionList,
    UnderstandingCheckRequest,
)

router = APIRouter(prefix="/learning/adaptive", tags=["Adaptive Learning"])

PREFERENCE_NOTE = (
    "A teaching preference is your choice about how a topic is presented. It is never treated "
    "as a sign of weakness and does not change your mastery."
)
CHECK_NOTE = (
    "Recorded as a separate immediate-understanding check. It is not part of the mastery score: "
    "understanding right after an explanation is not long-term mastery or retention."
)


# ----------------------------------------------------------------- helpers

def _run(action):
    try:
        return action()
    except (adaptation.AdaptiveError, topic_service.TopicError) as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    except ps.ProgressError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


def _own_topic(db, user_id, topic_id):
    topic = topic_service.get_topic(db, user_id=user_id, topic_id=topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    return topic


def _canonical(db, user_id, topic):
    """The topic a student's choices attach to: if this topic was merged into
    another (alias), the target; otherwise itself."""
    resolver = topic_service.build_resolver(db, user_id=user_id)
    ref = resolver.resolve(topic.canonical_label)
    if ref is not None and ref.id is not None and ref.id != topic.id:
        return topic_service.get_topic(db, user_id=user_id, topic_id=ref.id) or topic
    return topic


def _pref_info(db, user_id, pref):
    view = adaptation.preference_view(pref, topic_service.get_topic(db, user_id=user_id, topic_id=pref.topic_id))
    return {
        "topic_id": view["topic_id"], "topic": view["topic"], "styles": view["styles"],
        "style_labels": [acfg.STYLES[s]["label"] for s in view["styles"]],
        "source": view["source"], "suggestion_id": view["suggestion_id"], "note": PREFERENCE_NOTE,
    }


def _label(db, user_id, topic_id):
    topic = topic_service.get_topic(db, user_id=user_id, topic_id=topic_id)
    return topic.canonical_label if topic else None


def _suggestion_out(db, user_id, s):
    return adaptation.suggestion_view(s, _label(db, user_id, s.topic_id))


# ------------------------------------------------------------------- styles

@router.get("/styles", response_model=StylesResponse)
def styles(current_user: User = Depends(get_current_user)):
    """The teaching styles a student can choose from."""
    return {
        "styles": adaptation.style_catalogue(), "max_per_topic": acfg.MAX_STYLES_PER_TOPIC,
        "note": "Choose at most one of simpler / detailed / advanced; the others can be combined.",
    }


# -------------------------------------------------------------- preferences

@router.get("/preferences", response_model=PreferenceList)
def list_preferences(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The student's per-topic teaching preferences."""
    prefs = adaptation.list_preferences(db, user_id=current_user.id)
    return {"preferences": [
        {**p, "style_labels": [acfg.STYLES[s]["label"] for s in p["styles"]], "note": PREFERENCE_NOTE}
        for p in prefs
    ]}


@router.put("/preferences/{topic_id}", response_model=PreferenceInfo)
def set_preference(
    topic_id: str, request: PreferenceUpdate,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Set (replace) the teaching styles for one topic, by its stable id."""
    topic = _canonical(db, current_user.id, _own_topic(db, current_user.id, topic_id))
    pref = _run(lambda: adaptation.set_preference(
        db, user_id=current_user.id, topic_id=topic.id, styles=request.styles,
        source="manual", now=clock.utcnow()))
    return _pref_info(db, current_user.id, pref)


@router.post("/preferences", response_model=PreferenceInfo)
def set_preference_by_name(
    request: PreferenceCreate,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Set the teaching styles for a topic by name, e.g. before any quiz on it
    exists. The same wording (case, spacing...) finds the same topic."""
    label = request.topic.strip()
    if normalize_topic_key(label) is None:
        raise HTTPException(status_code=422, detail="Invalid topic.")
    styles = _run(lambda: adaptation.validate_styles(request.styles))
    resolver = topic_service.build_resolver(db, user_id=current_user.id)
    ref = resolver.resolve(label)
    topic = topic_service.get_topic(db, user_id=current_user.id, topic_id=ref.id) if ref and ref.id else None
    if topic is None:
        topic = topic_service.get_or_create_topic(db, user_id=current_user.id, label=label)
        db.commit()
    pref = _run(lambda: adaptation.set_preference(
        db, user_id=current_user.id, topic_id=topic.id, styles=styles, source="manual", now=clock.utcnow()))
    return _pref_info(db, current_user.id, pref)


@router.delete("/preferences/{topic_id}")
def delete_preference(
    topic_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Go back to the standard explanation for a topic."""
    topic = _canonical(db, current_user.id, _own_topic(db, current_user.id, topic_id))
    _run(lambda: adaptation.delete_preference(db, user_id=current_user.id, topic_id=topic.id))
    return {"topic_id": topic.id, "deleted": True}


# -------------------------------------------------------------- suggestions

@router.get("/suggestions", response_model=SuggestionList)
def list_suggestions(
    status: Literal["pending", "accepted", "declined", "superseded", "expired", "all"] = "pending",
    refresh: bool = True,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Adaptation suggestions, each with the reasons behind it. By default the
    suggestions are first brought up to date with the evidence (idempotent: the
    same evidence never creates a second one); `refresh=false` only reads."""
    created = 0
    if refresh:
        created = refresh_for_user(db, current_user.id)
    rows = adaptation.list_suggestions(
        db, user_id=current_user.id, status=None if status == "all" else status)
    return {"suggestions": [_suggestion_out(db, current_user.id, s) for s in rows], "created": created}


def _own_suggestion(db, user_id, suggestion_id):
    s = adaptation.get_suggestion(db, user_id=user_id, suggestion_id=suggestion_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    return s


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(
    suggestion_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return _suggestion_out(db, current_user.id, _own_suggestion(db, current_user.id, suggestion_id))


@router.post("/suggestions/{suggestion_id}/respond", response_model=DecisionResponse)
def respond_to_suggestion(
    suggestion_id: str, request: SuggestionDecision,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Accept the suggested approach (it becomes the topic's preference) or keep
    the current one. The choice is recorded together with what the topic looked
    like at that moment, so later evidence can be compared against it. Repeating
    the same answer is harmless; a different answer later is a 409."""
    s = _own_suggestion(db, current_user.id, suggestion_id)
    topic = topic_service.get_topic(db, user_id=current_user.id, topic_id=s.topic_id)
    o = Overall(db, current_user)
    result, observations = o.topic(topic)
    baseline = adaptation.baseline_for(result, observations, o.now)

    s, duplicate = _run(lambda: adaptation.respond(
        db, user_id=current_user.id, suggestion_id=suggestion_id, decision=request.decision,
        styles=request.styles, topic_baseline=baseline, now=o.now))
    pref = adaptation.get_preference(db, user_id=current_user.id, topic_id=s.topic_id)
    return {
        "suggestion": _suggestion_out(db, current_user.id, s), "duplicate": duplicate,
        "preference": _pref_info(db, current_user.id, pref) if pref and request.decision == "accept" else None,
    }


# -------------------------------------------------------------- explanation

def _generate(db, user, *, topic, chat_id, document, question, styles, style_source,
              suggestion, is_preview):
    """Shared by /explain and /suggestions/{id}/preview: extends the existing RAG
    path (same retrieval, labelled context and validated citations)."""
    if not rag_pipeline.has_vector_store(user.id, chat_id):
        raise HTTPException(
            status_code=409, detail="No indexed documents in this chat yet. Upload a PDF first.")

    o = Overall(db, user)
    result, _ = o.topic(topic)
    text = explain_service.explanation_question(topic.canonical_label, question)
    adapt = explain_service.build_adaptation(
        styles, topic.canonical_label, result, remember=not is_preview,
        pattern=suggestion.pattern if suggestion else None)

    try:
        response = rag_pipeline.ask_rag(
            text, user_id=user.id, chat_id=chat_id, filename=document, adaptation=adapt)
    except Exception as e:                                   # Gemini / index problems
        print(f"Adaptive explanation failed: {e}")
        raise HTTPException(status_code=502, detail="The explanation service is unavailable. Try again.")

    answer = response["answer"] or ""
    found = answer.strip() != explain_service.NOT_FOUND_ANSWER
    row = explain_service.record_explanation(
        db, user_id=user.id, topic_id=topic.id, chat_id=chat_id, document=document,
        styles=styles, style_source=style_source,
        suggestion_id=suggestion.id if suggestion else None,
        is_preview=is_preview, answer_found=found, now=o.now)

    return {
        "explanation_id": row.id, "preview": is_preview,
        "topic_id": topic.id, "topic": topic.canonical_label, "question": text,
        "answer": answer, "grounded": found,
        "sources": response["sources"], "citations": response.get("citations", []),
        "styles": {"applied": styles, "labels": [acfg.STYLES[s]["label"] for s in styles],
                   "source": style_source},
        "suggestion": (None if suggestion is None else
                       {"suggestion_id": suggestion.id, "pattern": suggestion.pattern,
                        "reasons": json.loads(suggestion.reasons)}),
        "learning_context": {
            "status": result["status"], "mastery": result["mastery"], "level": result["level"],
            "confidence": result["confidence"],
            "note": "Measured by StudyPilot from your learning evidence; the explanation text "
                    "does not assess mastery.",
        },
        "understanding_check": {
            "available": found and not is_preview,
            "endpoint": f"/learning/adaptive/explanations/{row.id}/check",
            "note": CHECK_NOTE,
        },
    }


@router.post("/explain", response_model=ExplanationResponse)
def explain(
    request: ExplainRequest,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """A personalized explanation of one topic from the chat's uploaded notes.

    Styles: the ones in this request, else the student's saved preference for the
    topic, else the standard explanation. Retrieval, context labelling and
    citations are the existing RAG pipeline's."""
    document = check_chat_context(current_user.id, request.chat_id, request.document)
    if request.topic_id is not None:
        topic = _own_topic(db, current_user.id, request.topic_id)
    else:
        label = request.topic.strip()
        if normalize_topic_key(label) is None:
            raise HTTPException(status_code=422, detail="Invalid topic.")
        resolver = topic_service.build_resolver(db, user_id=current_user.id)
        ref = resolver.resolve(label)
        topic = topic_service.get_topic(db, user_id=current_user.id, topic_id=ref.id) if ref and ref.id else None
        if topic is None:
            topic = topic_service.get_or_create_topic(db, user_id=current_user.id, label=label)
            db.commit()
    topic = _canonical(db, current_user.id, topic)

    styles, source = _run(lambda: explain_service.resolve_styles(
        db, user_id=current_user.id, topic_id=topic.id, explicit=request.styles))
    return _generate(
        db, current_user, topic=topic, chat_id=request.chat_id, document=document,
        question=request.question, styles=styles, style_source=source,
        suggestion=None, is_preview=False)


@router.post("/suggestions/{suggestion_id}/preview", response_model=ExplanationResponse)
def preview_suggestion(
    suggestion_id: str, request: PreviewRequest,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Preview the suggested approach before deciding. Changes nothing: no
    preference, no decision, no learning evidence, and the exchange is not added
    to the chat's follow-up history."""
    s = _own_suggestion(db, current_user.id, suggestion_id)
    if s.status != "pending":
        raise HTTPException(status_code=409, detail=f"This suggestion is {s.status}; nothing to preview.")
    document = check_chat_context(current_user.id, request.chat_id, request.document)
    topic = topic_service.get_topic(db, user_id=current_user.id, topic_id=s.topic_id)
    styles, source = explain_service.resolve_styles(
        db, user_id=current_user.id, topic_id=topic.id, suggestion=s)
    return _generate(
        db, current_user, topic=topic, chat_id=request.chat_id, document=document,
        question=request.question, styles=styles, style_source=source,
        suggestion=s, is_preview=True)


@router.post("/explanations/{explanation_id}/check", response_model=CheckResponse)
def understanding_check(
    explanation_id: str, request: UnderstandingCheckRequest,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """The optional short check after an adapted explanation. Stored as
    identifiable evidence (evidence_type adaptive_check) that the mastery engine
    ignores: one successful check can never raise long-term mastery. Sending it
    twice keeps the first result."""
    explanation = explain_service.get_explanation(
        db, user_id=current_user.id, explanation_id=explanation_id)
    if explanation is None:
        raise HTTPException(status_code=404, detail="Explanation not found.")
    check_chat_context(current_user.id, explanation.chat_id, None)     # the chat must still exist
    label = _label(db, current_user.id, explanation.topic_id)
    row, created = _run(lambda: explain_service.record_immediate_check(
        db, user_id=current_user.id, explanation=explanation, topic_label=label, result=request.result))
    return {
        "explanation_id": explanation.id, "outcome": row.outcome, "recorded": created,
        "counts_toward_mastery": False, "note": CHECK_NOTE,
    }


# --------------------------------------------------------------- evaluation

def _evaluate(db, o, s):
    topic = topic_service.get_topic(db, user_id=o.user_id, topic_id=s.topic_id)
    result, observations = o.topic(topic)
    usage = adaptation_eval.adaptive_usage(
        db, user_id=o.user_id, topic_id=s.topic_id, since=s.decided_at,
        styles=json.loads(s.applied_styles or "[]"))
    out = adaptation_eval.evaluate(s, result, observations, usage)
    out["topic"] = topic.canonical_label
    return out


@router.get("/suggestions/{suggestion_id}/evaluation", response_model=EvaluationResponse)
def suggestion_evaluation(
    suggestion_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Whether an accepted adaptation appears to have helped, judged on new,
    time-separated evidence only. An association, never proof of cause."""
    s = _own_suggestion(db, current_user.id, suggestion_id)
    if s.status != "accepted":
        raise HTTPException(status_code=409, detail="Only an accepted suggestion can be evaluated.")
    return {"evaluation": _evaluate(db, Overall(db, current_user), s)}


@router.get("/effectiveness", response_model=EffectivenessResponse)
def effectiveness(
    topic_id: Optional[str] = Query(default=None, min_length=1, max_length=64),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Which teaching approaches appear helpful for this student, from their
    accepted adaptations. Needs several evaluated cases before it says anything."""
    if topic_id:
        _own_topic(db, current_user.id, topic_id)
    accepted = adaptation.list_suggestions(
        db, user_id=current_user.id, status="accepted", topic_id=topic_id)
    o = Overall(db, current_user)
    evaluations = [_evaluate(db, o, s) for s in accepted]
    return {
        "topic_id": topic_id, "effectiveness": adaptation_eval.effectiveness(evaluations),
        "evaluations": evaluations,
    }
