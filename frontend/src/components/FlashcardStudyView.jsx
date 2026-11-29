import { useState } from "react";
import { ChevronLeft, ChevronRight, CircleHelp, CircleCheck, Eye, RotateCcw, PartyPopper, Plus } from "lucide-react";
import { clampIndex, progressPercent } from "../utils/flashcards";

import "../pages/FlashcardsPage.css";

// Study interface for one generated deck. Create it with a new `key` for every
// deck so the card index and answer visibility start fresh.
//
// Only one side of the card is in the DOM at a time, so the answer stays hidden
// (also from screen readers) until it is revealed. The flip is a CSS animation
// on the face that appears; `motion` says whether the last action was a flip
// (reveal / hide) or a move to another card.
function FlashcardStudyView({ cards, onNewDeck }) {
  const total = cards.length;
  const [index, setIndex] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [motion, setMotion] = useState("none");

  const position = clampIndex(index, total);
  const card = cards[position];
  if (!card) return null;

  const isFirst = position === 0;
  const isLast = position === total - 1;
  const percent = progressPercent(position, total);
  const remaining = Math.min(total - position - 1, 2); // cards still in the stack, shown as layers

  const toggle = () => {
    setMotion("flip");
    setRevealed((value) => !value);
  };

  // Every move also hides the answer again.
  const goTo = (next) => {
    setMotion("slide");
    setIndex(clampIndex(next, total));
    setRevealed(false);
  };

  const handleKeyDown = (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowRight" && !isLast) {
      event.preventDefault();
      goTo(position + 1);
    } else if (event.key === "ArrowLeft" && !isFirst) {
      event.preventDefault();
      goTo(position - 1);
    }
  };

  return (
    // Arrow keys only work while focus is inside the study area.
    <div className="fc-study" onKeyDown={handleKeyDown}>
      <div className="fc-progress">
        <div className="fc-progress-row">
          <span className="fc-progress-count">
            Card {position + 1} of {total}
          </span>
          <span className="fc-progress-percent">{percent}%</span>
        </div>
        <div
          className="fc-progress-track"
          role="progressbar"
          aria-label="Study progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          aria-valuetext={`Card ${position + 1} of ${total}, ${percent}%`}
        >
          <div className="fc-progress-fill" style={{ width: `${percent}%` }} />
        </div>
      </div>

      <div className={`fc-deck fc-remaining-${remaining}`}>
        <button
          type="button"
          className={`fc-card ${revealed ? "is-answer" : "is-question"}`}
          onClick={toggle}
          aria-label={revealed ? "Answer shown. Press to show the question again." : "Question shown. Press to reveal the answer."}
        >
          <span className="fc-card-face" data-motion={motion} key={`${position}-${revealed ? "a" : "q"}`}>
            <span className="fc-card-label">
              {revealed ? <CircleCheck size={15} aria-hidden="true" /> : <CircleHelp size={15} aria-hidden="true" />}
              {revealed ? "Answer" : "Question"}
            </span>
            <span className="fc-card-text">{revealed ? card.answer : card.question}</span>
            <span className="fc-card-hint">{revealed ? "Tap card to show question" : "Tap card to reveal answer"}</span>
          </span>
        </button>
      </div>

      <p className="fc-sr-only" role="status" aria-live="polite">
        {revealed ? "Showing answer" : "Showing question"} for card {position + 1} of {total}.
      </p>

      {isLast && (
        <div className="fc-complete">
          <PartyPopper size={22} aria-hidden="true" className="fc-complete-icon" />
          <div>
            <p className="fc-complete-title">You've reached the last card.</p>
            <p className="fc-complete-text">
              You've been through all {total} {total === 1 ? "card" : "cards"}. Restart to go through them again, or
              generate a new deck.
            </p>
          </div>
        </div>
      )}

      <div className="fc-nav">
        <button type="button" className="fc-btn fc-btn-secondary fc-nav-prev" onClick={() => goTo(position - 1)} disabled={isFirst}>
          <ChevronLeft size={18} aria-hidden="true" />
          Previous
        </button>
        <button type="button" className="fc-btn fc-btn-reveal" onClick={toggle}>
          {revealed ? <RotateCcw size={16} aria-hidden="true" /> : <Eye size={17} aria-hidden="true" />}
          {revealed ? "Show question" : "Show answer"}
        </button>
        {isLast ? (
          <button type="button" className="fc-btn fc-btn-secondary fc-nav-next" onClick={() => goTo(0)}>
            <RotateCcw size={16} aria-hidden="true" />
            Restart
          </button>
        ) : (
          <button
            type="button"
            className={`fc-btn fc-nav-next ${revealed ? "fc-btn-primary" : "fc-btn-secondary"}`}
            onClick={() => goTo(position + 1)}
          >
            Next
            <ChevronRight size={18} aria-hidden="true" />
          </button>
        )}
      </div>

      <button type="button" className="fc-link-btn" onClick={onNewDeck}>
        <Plus size={15} aria-hidden="true" />
        Generate a new deck
      </button>
    </div>
  );
}

export default FlashcardStudyView;
