import SectionState from "./SectionState";
import ExplanationBody from "./ExplanationBody";
import {
  SUGGESTION_STATUS,
  evidenceText,
  patternInfo,
  styleLabels,
} from "../../utils/adaptive";

function PreviewPanel({ suggestion, preview, catalogue, currentLabels, busy, onClose, onDecide }) {
  return (
    <div className="ad-preview" aria-label="Preview of the suggested approach">
      <div className="ad-preview-head">
        <span className="ad-badge ad-badge-preview">Preview</span>
        <span className="ad-muted">Nothing is saved or recorded by previewing.</span>
      </div>

      <p className="ad-muted">
        Your current approach:{" "}
        <strong>{currentLabels.length ? currentLabels.join(", ") : "Standard explanation"}</strong>
      </p>

      {preview.status === "loading" && (
        <div className="ad-state" role="status">
          <span className="ad-spinner" aria-hidden="true" />
          Preparing a preview from your notes…
        </div>
      )}

      {preview.status === "error" && (
        <div className="ad-state ad-state-error" role="alert">
          <p>{preview.error}</p>
        </div>
      )}

      {preview.status === "ready" && (
        <ExplanationBody
          explanation={preview.data}
          catalogue={catalogue}
          heading="How it would look with the suggested approach"
        />
      )}

      <div className="ad-actions">
        <button type="button" className="ad-btn" onClick={onClose}>
          Back to suggestion
        </button>
        <button type="button" className="ad-btn ad-btn-primary" disabled={busy} onClick={() => onDecide(suggestion, "accept")}>
          Use this approach
        </button>
        <button type="button" className="ad-btn" disabled={busy} onClick={() => onDecide(suggestion, "keep_current")}>
          Keep my current approach
        </button>
      </div>
    </div>
  );
}

function SuggestionCard({ suggestion, catalogue, preferences, chatId, busyId, preview, onPreview, onClosePreview, onDecide }) {
  const info = patternInfo(suggestion.pattern);
  const labels = styleLabels(suggestion.recommended_styles, catalogue);
  const pref = preferences.find((p) => p.topic_id === suggestion.topic_id);
  const currentLabels = styleLabels(pref?.styles, catalogue);
  const busy = busyId !== null;
  const thisBusy = busyId === suggestion.suggestion_id;
  const previewing = preview && preview.id === suggestion.suggestion_id;
  const reasons = Array.isArray(suggestion.reasons) ? suggestion.reasons : [];
  const titleId = `sg-${suggestion.suggestion_id}`;

  return (
    <li className="ad-card" aria-labelledby={titleId}>
      <div className="ad-card-head">
        <h3 id={titleId} className="ad-card-title">{suggestion.topic || "A topic"}</h3>
        <span className="ad-badge">{SUGGESTION_STATUS[suggestion.status] || suggestion.status}</span>
      </div>

      <p className="ad-lead">{info.title}</p>
      {info.summary && <p className="ad-muted">{info.summary}</p>}

      <p className="ad-row">
        <span className="ad-row-label">Suggested approach</span>
        <span className="ad-chips">
          {labels.map((l) => (
            <span key={l} className="ad-chip">{l}</span>
          ))}
        </span>
      </p>

      <p className="ad-muted">{evidenceText(suggestion)}</p>

      {reasons.length > 0 && (
        <details className="ad-details">
          <summary>Why this was suggested</summary>
          <ul className="ad-reasons">
            {reasons.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </details>
      )}

      {suggestion.note && <p className="ad-note">{suggestion.note}</p>}

      {previewing ? (
        <PreviewPanel
          suggestion={suggestion}
          preview={preview}
          catalogue={catalogue}
          currentLabels={currentLabels}
          busy={busy}
          onClose={onClosePreview}
          onDecide={onDecide}
        />
      ) : (
        <>
          <div className="ad-actions">
            <button type="button" className="ad-btn ad-btn-primary" disabled={busy} onClick={() => onDecide(suggestion, "accept")}>
              {thisBusy ? "Saving…" : "Use this approach"}
            </button>
            <button type="button" className="ad-btn" disabled={busy} onClick={() => onDecide(suggestion, "keep_current")}>
              Keep my current approach
            </button>
            <button
              type="button"
              className="ad-btn"
              disabled={busy || !chatId}
              onClick={() => onPreview(suggestion)}
              aria-describedby={!chatId ? `${titleId}-nopreview` : undefined}
            >
              Preview
            </button>
          </div>
          {!chatId && (
            <p id={`${titleId}-nopreview`} className="ad-muted">
              To preview, open Adaptive Learning from a chat that has your notes uploaded.
            </p>
          )}
        </>
      )}
    </li>
  );
}

function SuggestionsSection({ state, ...rest }) {
  const list = state.data?.suggestions || [];
  return (
    <section className="ad-section" aria-labelledby="ad-suggestions-title">
      <h2 id="ad-suggestions-title" className="ad-section-title">Suggestions for you</h2>
      <p className="ad-section-hint">
        Based on your quiz and flashcard activity. They are only suggestions; nothing changes unless you choose it.
      </p>
      <SectionState
        state={state}
        label="your suggestions"
        empty={list.length === 0}
        emptyText="You have no suggestions to review right now. If your study pattern changes, a suggestion may appear here."
      >
        <ul className="ad-list">
          {list.map((s) => (
            <SuggestionCard key={s.suggestion_id} suggestion={s} {...rest} />
          ))}
        </ul>
      </SectionState>
    </section>
  );
}

export default SuggestionsSection;
