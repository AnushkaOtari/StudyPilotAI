import { RefreshCw } from "lucide-react";

// Shared loading / error / empty handling for one API-backed section.
function SectionState({ state, empty, emptyText, children, label }) {
  if (state.loading && state.data === null && !state.error) {
    return (
      <div className="ad-state" role="status">
        <span className="ad-spinner" aria-hidden="true" />
        Loading {label}…
      </div>
    );
  }
  if (state.error && state.data === null) {
    return (
      <div className="ad-state ad-state-error" role="alert">
        <p>We couldn&apos;t load {label} right now.</p>
        <button type="button" className="ad-btn" onClick={state.reload}>
          <RefreshCw size={15} aria-hidden="true" />
          Try again
        </button>
      </div>
    );
  }
  if (empty) return <p className="ad-empty">{emptyText}</p>;
  return children;
}

export default SectionState;
