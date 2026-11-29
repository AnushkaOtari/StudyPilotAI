import SectionState from "./SectionState";
import { OTHER_FACTORS, assessmentText, styleLabel, verdictText } from "../../utils/adaptive";

// Past changes and how results looked afterwards. This is an association only:
// the backend caveat is shown with it and no wording claims a cause.
function EffectivenessSection({ state, catalogue }) {
  const data = state.data;
  const overall = data?.effectiveness?.overall;
  const caveat = data?.effectiveness?.caveat;
  const evaluations = data?.evaluations || [];
  const empty = !overall || overall.accepted === 0;

  return (
    <section className="ad-section" aria-labelledby="ad-effect-title">
      <h2 id="ad-effect-title" className="ad-section-title">How your changes went</h2>
      <p className="ad-section-hint">
        A look at your results before and after you chose a different approach.
      </p>
      <SectionState
        state={state}
        label="this information"
        empty={empty}
        emptyText="Nothing to show yet. Once you've tried a suggested approach and studied a bit more, you'll see how your results looked here."
      >
        {overall && <p className="ad-lead">{assessmentText(overall.assessment)}</p>}

        <ul className="ad-list">
          {evaluations.map((e) => (
            <li key={e.suggestion_id} className="ad-card ad-card-compact">
              <p className="ad-lead">
                {(e.applied_styles || []).map((id) => styleLabel(id, catalogue)).join(", ")}
              </p>
              <p>{verdictText(e.verdict)}</p>
              {e.explanation && <p className="ad-muted">{e.explanation}</p>}
              <p className="ad-muted">{OTHER_FACTORS}</p>
              {e.usage?.immediate_checks?.total > 0 && (
                <p className="ad-muted">
                  Quick understanding checks you answered: {e.usage.immediate_checks.total}. These are
                  shown separately and are not part of your mastery.
                </p>
              )}
            </li>
          ))}
        </ul>

        <p className="ad-note">{caveat || OTHER_FACTORS}</p>
      </SectionState>
    </section>
  );
}

export default EffectivenessSection;
