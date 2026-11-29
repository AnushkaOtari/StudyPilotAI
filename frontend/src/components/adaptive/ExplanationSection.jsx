import { useRef, useState } from "react";
import ExplanationBody from "./ExplanationBody";
import { explainTopic, submitUnderstandingCheck } from "../../services/adaptiveservice";
import { CHECK_CHOICES, friendlyError, styleLabels } from "../../utils/adaptive";

// Personalized explanation through the backend /explain endpoint (same RAG
// pipeline and citations as chat). It is a panel here, not a second chat.
function ExplanationSection({ chatId, catalogue, topics, savedPreferences }) {
  const [topicId, setTopicId] = useState("");
  const [question, setQuestion] = useState("");
  const [state, setState] = useState({ status: "idle", data: null, error: null });
  const [check, setCheck] = useState({ status: "idle", result: null, note: null, error: null });
  const busy = useRef(false);

  const topicName = (t) => t.canonical_topic || t.canonical_label || t.topic || t.topic_id;
  const pref = savedPreferences.find((p) => p.topic_id === topicId);

  const run = async (e) => {
    e.preventDefault();
    if (busy.current || !chatId || !topicId) return;
    busy.current = true;
    setState({ status: "loading", data: null, error: null });
    setCheck({ status: "idle", result: null, note: null, error: null });
    try {
      const data = await explainTopic({ chatId, topicId, question: question.trim() || undefined });
      setState({ status: "ready", data, error: null });
    } catch (error) {
      setState({
        status: "error",
        data: null,
        error: friendlyError(error, "We couldn't prepare the explanation. Please try again."),
      });
    } finally {
      busy.current = false;
    }
  };

  const sendCheck = async (result) => {
    const id = state.data?.explanation_id;
    if (!id || check.status === "saving" || check.status === "done") return;
    setCheck({ status: "saving", result, note: null, error: null });
    try {
      const response = await submitUnderstandingCheck(id, result);
      setCheck({ status: "done", result, note: response?.note || null, error: null });
    } catch (error) {
      setCheck({
        status: "error",
        result,
        note: null,
        error: friendlyError(error, "We couldn't record your answer. Please try again."),
      });
    }
  };

  const loading = state.status === "loading";

  return (
    <section className="ad-section" aria-labelledby="ad-explain-title">
      <h2 id="ad-explain-title" className="ad-section-title">Get a personalized explanation</h2>
      <p className="ad-section-hint">
        Explained from your uploaded notes, using your preferred teaching approach for the topic.
      </p>

      {!chatId && (
        <p className="ad-note">
          To use this, open Adaptive Learning from a chat that has your notes uploaded.
        </p>
      )}

      <form className="ad-form" onSubmit={run}>
        <label className="ad-label" htmlFor="ad-explain-topic">Topic</label>
        <select
          id="ad-explain-topic"
          className="ad-input"
          value={topicId}
          disabled={!chatId || loading}
          onChange={(e) => setTopicId(e.target.value)}
        >
          <option value="">Select a topic</option>
          {topics.map((t) => (
            <option key={t.topic_id} value={t.topic_id}>{topicName(t)}</option>
          ))}
        </select>
        {pref && (
          <p className="ad-muted">
            Your preferred approach: <strong>{styleLabels(pref.styles, catalogue).join(", ")}</strong>
          </p>
        )}

        <label className="ad-label" htmlFor="ad-explain-question">Question (optional)</label>
        <input
          id="ad-explain-question"
          className="ad-input"
          type="text"
          maxLength={500}
          value={question}
          disabled={!chatId || loading}
          onChange={(e) => setQuestion(e.target.value)}
        />

        <button type="submit" className="ad-btn ad-btn-primary" disabled={!chatId || !topicId || loading}>
          {loading ? "Preparing…" : "Explain this topic"}
        </button>
      </form>

      <div aria-live="polite">
        {loading && (
          <div className="ad-state" role="status">
            <span className="ad-spinner" aria-hidden="true" />
            Preparing your explanation…
          </div>
        )}
        {state.status === "error" && (
          <div className="ad-state ad-state-error" role="alert">
            <p>{state.error}</p>
          </div>
        )}
      </div>

      {state.status === "ready" && (
        <>
          <ExplanationBody explanation={state.data} catalogue={catalogue} />

          {state.data.understanding_check?.available && (
            <div className="ad-check">
              <p className="ad-lead">Did this explanation make sense?</p>
              <div className="ad-actions">
                {CHECK_CHOICES.map((c) => (
                  <button
                    key={c.result}
                    type="button"
                    className="ad-btn"
                    disabled={check.status === "saving" || check.status === "done"}
                    aria-pressed={check.result === c.result && check.status === "done"}
                    onClick={() => sendCheck(c.result)}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
              <p className="ad-muted">
                This is a quick check of how you feel right now. It is kept separate from your Progress
                mastery and does not change it.
              </p>
              {check.status === "done" && (
                <p className="ad-notice ad-notice-success" role="status">Thanks, your answer was recorded.</p>
              )}
              {check.status === "error" && (
                <p className="ad-notice ad-notice-error" role="alert">{check.error}</p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default ExplanationSection;
