import { Link } from "react-router-dom";
import { ArrowLeft, ChartNoAxesCombined } from "lucide-react";
import "./ProgressPage.css";

// Minimal placeholder so the topic links on the Progress dashboard resolve
// instead of falling through to the catch-all redirect. The real topic-detail
// experience is a later part of Phase 2.4.
function ProgressTopicPage() {
  return (
    <div className="pp-page">
      <div className="pp-shell pp-placeholder">
        <div className="pp-card pp-state">
          <ChartNoAxesCombined size={30} aria-hidden="true" className="pp-state-icon" />
          <h1 className="pp-state-title">Topic details are coming soon</h1>
          <p className="pp-state-text">
            A detailed view of this topic's progress will be added in an upcoming update.
          </p>
          <Link to="/progress" className="pp-btn pp-btn-primary">
            <ArrowLeft size={16} aria-hidden="true" />
            Back to Learning Progress
          </Link>
        </div>
      </div>
    </div>
  );
}

export default ProgressTopicPage;
