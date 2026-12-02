// Display helpers for the Adaptive Learning page. They translate backend
// values into plain language and apply the product rules for styles. They
// never decide anything about the student's learning.

const hasText = (v) => typeof v === "string" && v.trim() !== "";

export const humanize = (key) => {
  if (!hasText(key)) return "";
  const text = String(key).replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
};

/* ------------------------------------------------------------------ styles */

// StudyPilot cannot produce images or real diagrams. The backend's
// "structured" style only asks for headings, lists, tables and text sketches,
// but it is labelled "Structured / visual", so it is not offered as a choice.
// The backend catalogue is untouched; ids are never renamed.
export const HIDDEN_STYLE_IDS = ["structured"];
const VISUAL_LABEL = /visual|image|picture|diagram/i;

export function isSelectableStyle(style) {
  if (!style || !hasText(style.id)) return false;
  if (HIDDEN_STYLE_IDS.includes(style.id)) return false;
  return !VISUAL_LABEL.test(style.label || "");
}

export const selectableStyles = (styles) =>
  (Array.isArray(styles) ? styles : []).filter(isSelectableStyle);

// Text for a style id. The backend can still suggest or store a hidden style,
// so those get an honest, neutral name instead of "visual".
export function styleLabel(id, catalogue = []) {
  if (HIDDEN_STYLE_IDS.includes(id)) return "Structured layout (headings and lists)";
  const found = (catalogue || []).find((s) => s.id === id);
  if (found && hasText(found.label) && !VISUAL_LABEL.test(found.label)) return found.label;
  return humanize(id);
}

export const styleLabels = (ids, catalogue) =>
  (Array.isArray(ids) ? ids : []).map((id) => styleLabel(id, catalogue));

// Toggle a style in a selection, following the backend rules: at most one
// "depth" style (they contradict each other) and at most `max` styles. The
// backend stays the final authority.
export function toggleStyle(selected, style, catalogue, max) {
  const current = Array.isArray(selected) ? selected : [];
  if (current.includes(style.id)) return current.filter((id) => id !== style.id);

  let next = current;
  if (style.group) {
    next = next.filter((id) => (catalogue.find((s) => s.id === id)?.group ?? null) !== style.group);
  }
  if (next.length >= max) return current;
  return [...next, style.id];
}

/* ------------------------------------------------------------ suggestions */

const PATTERNS = {
  repeated_difficulty: {
    title: "A different way of explaining might help",
    summary: "This topic has been tricky across several study sessions.",
  },
  retention_decay: {
    title: "Revisiting this topic could help it stick",
    summary: "You answered well at first, but later sessions did not hold up as well.",
  },
  inconsistent_performance: {
    title: "A steadier layout might help",
    summary: "Your results on this topic have been uneven from one session to the next.",
  },
  ready_for_advanced: {
    title: "You may be ready for more of a challenge",
    summary: "This topic is going well, so you could try deeper explanations.",
  },
};

export function patternInfo(pattern) {
  return PATTERNS[pattern] || { title: "A suggestion for this topic", summary: "" };
}

export const SUGGESTION_STATUS = {
  pending: "Waiting for your decision",
  accepted: "You chose this approach",
  declined: "You kept your current approach",
  superseded: "Replaced by a newer suggestion",
  expired: "No longer relevant",
};

// How firm the suggestion is, in plain words, without overstating it.
export function evidenceText(suggestion) {
  const early = suggestion?.evidence_level === "preliminary";
  const confidence = suggestion?.confidence;
  const base = early
    ? "An early signal based on limited activity, so treat it lightly."
    : "Based on enough activity to measure this topic.";
  const sure =
    confidence === "high" ? " We are fairly sure." :
    confidence === "medium" ? " We are moderately sure." :
    confidence === "low" ? " We are not very sure." : "";
  return `${base}${sure}`;
}

// Short badge for a card: how firm the suggestion is, in two words. The longer
// sentence (evidenceText) sits under "Why this was suggested".
export function evidenceBadge(suggestion) {
  const early = suggestion?.evidence_level === "preliminary";
  return early ? "Early signal" : "Based on enough activity";
}

// Depth styles contradict each other (pick one); the rest can be combined.
// Groups come from the backend catalogue, never from a frontend list.
export function splitStyleChoices(choices) {
  const list = Array.isArray(choices) ? choices : [];
  return {
    depth: list.filter((s) => s.group === "depth"),
    extras: list.filter((s) => s.group !== "depth"),
  };
}

/* --------------------------------------------------------------- outcomes */

const VERDICTS = {
  improved: "Your results on new questions were higher after this change.",
  no_clear_change: "Your results on new questions were about the same after this change.",
  declined: "Your results on new questions were lower after this change.",
  insufficient_evidence: "There is not enough new activity yet to compare.",
  not_applied: "You have not used a personalized explanation with this approach yet.",
};

// Descriptive only: what differed, never why.
export const verdictText = (verdict) => VERDICTS[verdict] || "Not enough information to compare yet.";

export const OTHER_FACTORS = "Other factors may also have contributed.";

const ASSESSMENTS = {
  insufficient_evidence: "Not enough changes with results yet to say anything.",
  inconclusive: "Results after these changes have been mixed.",
  appears_helpful: "Results after these changes were generally higher.",
};
export const assessmentText = (a) => ASSESSMENTS[a] || ASSESSMENTS.insufficient_evidence;

export const CHECK_CHOICES = [
  { result: "understood", label: "Yes, that makes sense" },
  { result: "partial", label: "Partly" },
  { result: "not_understood", label: "Not yet" },
];

/* ----------------------------------------------------------------- errors */

// Messages from the backend that are written for students (409/404). Anything
// else, including validation lists and server errors, gets the fallback.
export function friendlyError(error, fallback) {
  const status = error?.response?.status;
  const detail = error?.response?.data?.detail;
  if (!error?.response) {
    return "We couldn't reach the server. Check your connection and try again.";
  }
  if ((status === 409 || status === 404) && hasText(detail)) return detail;
  if (status === 502) return "The explanation service is unavailable right now. Please try again.";
  return fallback;
}
