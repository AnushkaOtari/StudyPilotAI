import { Eye } from "lucide-react";
import SectionState from "./SectionState";
import ExplanationBody from "./ExplanationBody";
import { StyleTag } from "./StyleChip";
import {
  SUGGESTION_STATUS,
  evidenceBadge,
  evidenceText,
  patternInfo,
  styleLabel,
} from "../../utils/adaptive";

function StyleRow({ label, ids, catalogue }) {
  return (
    <p className="ad-row">
      <span className="ad-row-label">{label}</span>
      <span className="ad-chips">
        {ids.length === 0 ? (
          <span className="ad-chip ad-chip-plain">Standard explanation</span>
        ) : (
          ids.map((id) => <StyleTag key={id} id={id} label={styleLabel(id, catalogue)} />)
        )}
      </span>
    </p>
  );
}

function PreviewPanel({ suggestion, preview, catalogue, currentIds, busy, onClose, onDecide }) {
  return (
    <div className="ad-preview" aria-label="Preview of the suggested approach">
      <div className="ad-preview-head">
        <span className="ad-badge ad-badge-preview">Preview</span>
        <span className="ad-muted">Nothing is saved by previewing.</span>
      </div>

      <StyleRow label="Now" ids={currentIds} catalogue={catalogue} />
      <StyleRow label="Preview" ids={suggestion.recommended_styles || []} catalogue={catalogue} />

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
        <div className="ad-preview-body">
          <ExplanationBody
            explanation={preview.data}
            catalogue={catalogue}
            heading="How it would look with the suggested approach"
          />
        </div>
      )}

      <div className="ad-actions">
        <button type="button" className="ad-btn ad-btn-primary" disabled={busy} onClick={() => onDecide(suggestion, "accept")}>
          Use this approach
        </button>
        <button type="button" className="ad-btn" disabled={busy} onClick={() => onDecide(suggestion, "keep_current")}>
          Keep my current approach
        </button>
        <button type="button" className="ad-btn ad-btn-ghost" onClick={onClose}>
          Back to suggestion
        </button>
      </div>
    </div>
  );
}

function SuggestionCard({ suggestion, catalogue, preferences, chatId, busyId, preview, onPreview, onClosePreview, onDecide }) {
  const info = patternInfo(suggestion.pattern);
  const pref = preferences.find((p) => p.topic_id === suggestion.topic_id);
  const currentIds = pref?.styles || [];
  const busy = busyId !== null;
  const thisBusy = busyId === suggestion.suggestion_id;
  const previewing = preview && preview.id === suggestion.suggestion_id;
  const reasons = Array.isArray(suggestion.reasons) ? suggestion.reasons : [];
  const titleId = `sg-${suggestion.suggestion_id}`;

  return (
    <li className={`ad-card ad-suggestion${previewing ? " is-previewing" : ""}`} aria-labelledby={titleId}>
      <div className="ad-card-head">
        <h3 id={titleId} className="ad-card-title">{suggestion.topic || "A topic"}</h3>
        <span className="ad-badge">{SUGGESTION_STATUS[suggestion.status] || suggestion.status}</span>
      </div>

      <p className="ad-lead">{info.title}</p>
      {info.summary && <p className="ad-muted">{info.summary}</p>}

      <StyleRow label="Try" ids={suggestion.recommended_styles || []} catalogue={catalogue} />
      {pref && <StyleRow label="Now" ids={currentIds} catalogue={catalogue} />}

      <details className="ad-details">
        <summary>
          <span className="ad-pill">{evidenceBadge(suggestion)}</span>
          Why this was suggested
        </summary>
        <p className="ad-muted">{evidenceText(suggestion)}</p>
        {reasons.length > 0 && (
          <ul className="ad-reasons">
            {reasons.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        )}
      </details>

      {suggestion.note && <p className="ad-note">{suggestion.note}</p>}

      {previewing ? (
        <PreviewPanel
          suggestion={suggestion}
          preview={preview}
          catalogue={catalogue}
          currentIds={currentIds}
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
              className="ad-btn ad-btn-ghost"
              disabled={busy || !chatId}
              onClick={() => onPreview(suggestion)}
              aria-describedby={!chatId ? `${titleId}-nopreview` : undefined}
            >
              <Eye size={16} aria-hidden="true" />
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
    <section className="ad-section ad-s-suggestions" aria-labelledby="ad-suggestions-title">
      <div className="ad-section-head">
        <h2 id="ad-suggestions-title" className="ad-section-title">Suggestions for you</h2>
        <p className="ad-section-hint">Optional. Nothing changes unless you choose it.</p>
      </div>
      <SectionState
        state={state}
        label="your suggestions"
        empty={list.length === 0}
        emptyText="You have no suggestions to review right now."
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
