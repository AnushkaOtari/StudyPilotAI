import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import CitationChips from "../CitationChips";
import { styleLabels } from "../../utils/adaptive";

// An explanation returned by the backend (preview or personalized), shown with
// its sources. The text is the backend's; nothing is generated here.
function ExplanationBody({ explanation, catalogue, heading }) {
  const applied = explanation?.styles?.applied || [];
  const labels = styleLabels(applied, catalogue);

  return (
    <div className="ad-explanation">
      {heading && <h4 className="ad-explanation-heading">{heading}</h4>}
      <p className="ad-muted">
        Teaching approach: <strong>{labels.length ? labels.join(", ") : "Standard explanation"}</strong>
      </p>
      <div className="ad-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{explanation?.answer || ""}</ReactMarkdown>
      </div>
      {explanation?.grounded === false && (
        <p className="ad-note">Your uploaded notes did not cover this, so there is nothing to build on here.</p>
      )}
      <CitationChips citations={explanation?.citations} />
    </div>
  );
}

export default ExplanationBody;
