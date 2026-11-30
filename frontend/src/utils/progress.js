// Display helpers for the Progress dashboard. Pure functions, no API calls.
// None of them turns a missing value into a number: null / undefined stay
// "unavailable" so the UI can say so instead of showing 0.

export const NOT_ENOUGH_DATA = "Not enough learning data yet";

export const isNum = (value) => typeof value === "number" && Number.isFinite(value);

// The backend stores naive UTC timestamps ("2026-11-28T08:30:00.123456"), which
// browsers would read as local time. Treat a timestamp without a zone as UTC.
export function parseServerDate(value) {
  if (!value || typeof value !== "string") return null;
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(value);
  const date = new Date(hasZone ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDateTime(value) {
  const date = parseServerDate(value);
  return date
    ? date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : null;
}

export function formatDay(value) {
  const date = parseServerDate(value);
  return date ? date.toLocaleDateString(undefined, { dateStyle: "medium" }) : null;
}

// 72.4 -> "72.4%", 80 -> "80%". Returns null for anything that is not a number.
export function formatPercent(value) {
  return isNum(value) ? `${Number(value.toFixed(1))}%` : null;
}

// A change in mastery points. 0 is a real, measured "no change".
export function formatDelta(delta, unit = "points") {
  if (!isNum(delta)) return null;
  if (delta === 0) return "No change";
  const rounded = Number(Math.abs(delta).toFixed(1));
  return `${delta > 0 ? "+" : "−"}${rounded} ${unit}`;
}

export function humanize(key) {
  if (!key) return "";
  const text = String(key).replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// `confidence` is {level, basis} on topics and attention/improved rows, but a
// plain string on recommendations.
export function confidenceLevel(confidence) {
  const level = typeof confidence === "string" ? confidence : confidence?.level;
  return level || null;
}

export function confidenceLabel(confidence) {
  const level = confidenceLevel(confidence);
  if (!level || level === "none") return null;
  return `${humanize(level)} confidence`;
}

export const LEVEL_ORDER = ["mastered", "proficient", "developing", "beginner"];

export function trendInfo(trend) {
  const direction = trend?.direction;
  switch (direction) {
    case "improving":
      return { key: "improving", label: "Improving" };
    case "declining":
      return { key: "declining", label: "Declining" };
    case "stagnating":
      return { key: "steady", label: "Steady" };
    default:
      return { key: "unknown", label: "No trend yet" };
  }
}

// Text for the size of a trend, using the unit the backend measured it in.
export function trendDeltaText(trend) {
  if (!trend || !isNum(trend.delta)) return null;
  return formatDelta(trend.delta, trend.basis === "accuracy" ? "pts accuracy" : "pts mastery");
}

export const PERIOD_PHRASES = {
  "7d": "the last 7 days",
  "30d": "the last 30 days",
  "90d": "the last 90 days",
  all: "all time",
};

export const EVIDENCE_TYPE_LABELS = {
  quiz_answer: "Quiz answers",
  flashcard_recall: "Flashcard ratings",
  understanding_check: "Understanding checks",
  difficulty_signal: "Difficulty signals",
  // The quick check after a personalised explanation. The backend stores it
  // without a score and the mastery engine ignores it.
  adaptive_check: "Quick checks after explanations (not part of mastery)",
};

export const EVIDENCE_SOURCE_LABELS = {
  quiz: "Quizzes",
  flashcard: "Flashcards",
  chat: "Chat",
};

export const RECOMMENDATION_LABELS = {
  repeated_difficulty: "Repeated difficulty",
  needs_revision: "Needs revision",
  spaced_revision: "Time to revisit",
  ready_for_advanced: "Ready for a challenge",
  improving: "Improving",
  needs_more_evidence: "Needs more practice",
};

// Turn { key: count } into sorted [{ key, label, count }] rows.
export function countRows(counts, labels = {}) {
  if (!counts || typeof counts !== "object") return [];
  return Object.entries(counts)
    .filter(([, count]) => isNum(count) && count > 0)
    .map(([key, count]) => ({ key, label: labels[key] || humanize(key), count }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
}

export function topicPath(topicId) {
  return topicId ? `/progress/topics/${encodeURIComponent(topicId)}` : null;
}

// A message for the student; the technical detail never reaches the screen.
export function progressErrorMessage(error) {
  if (error && !error.response) {
    return "We couldn't reach the server. Check your connection and try again.";
  }
  const status = error?.response?.status;
  if (status >= 500) {
    return "Something went wrong while preparing your progress. Please try again in a moment.";
  }
  return "We couldn't load your progress right now. Please try again.";
}

// Short date for chart captions, e.g. "27 Nov". Null when the value is unusable.
export function formatShortDate(value) {
  const date = parseServerDate(value);
  return date ? date.toLocaleDateString(undefined, { day: "numeric", month: "short" }) : null;
}

// Activity per time bucket, exactly as the backend counted it
// (dashboard.activity.timeline). Nothing is filled in or smoothed.
export function timelineBuckets(activity) {
  const raw = Array.isArray(activity?.timeline) ? activity.timeline : [];
  return raw
    .filter((bucket) => bucket && isNum(bucket.total) && bucket.total >= 0)
    .map((bucket) => ({
      from: bucket.from,
      to: bucket.to,
      total: bucket.total,
      counted: isNum(bucket.counts_toward_mastery) ? bucket.counts_toward_mastery : null,
    }));
}

export const GRANULARITY_LABELS = { day: "day", week: "week", month: "month" };
