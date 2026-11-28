// Helpers for the quiz attempt/result flow. The server is the source of truth
// for grading: the browser never sees the answer key before submitting, so it
// only sends what the student chose and displays what the server returns.

export const NO_ANSWER_TEXT = "(No Answer)";
export const NO_EXPLANATION_TEXT = "No explanation was provided for this question.";
export const NO_CORRECT_ANSWER_TEXT = "The correct answer isn't available for this question.";

const isBlank = (value) => value === undefined || value === null || String(value).trim() === "";

// One id per attempt, reused if the same submission is retried so the server
// treats it as the same attempt instead of recording it twice.
export function newAttemptId() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID().replace(/-/g, "");
  }
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}

// True when every question carries the ids the server needs to grade it.
// Quizzes generated before answers moved to the server do not.
export function canSubmit(questions) {
  return (
    Array.isArray(questions) &&
    questions.length > 0 &&
    questions.every((q) => q && q.quiz_id && q.question_id) &&
    new Set(questions.map((q) => q.quiz_id)).size === 1
  );
}

// Request body for POST /learning/quiz/submit. Unanswered questions are sent
// as null so the server records them as skipped.
export function buildSubmission(questions, answers, { chatId, attemptId }) {
  return {
    chatId,
    quizId: questions[0].quiz_id,
    attemptId,
    answers: questions.map((q, index) => {
      const selected = answers[index];
      return {
        question_id: q.question_id,
        selected_answer: isBlank(selected) && selected !== false ? null : selected,
      };
    }),
  };
}

// The server's results list, keyed by question_id.
export function indexResults(response) {
  const byId = {};
  const list = Array.isArray(response?.results) ? response.results : [];
  list.forEach((item) => {
    if (item && item.question_id) byId[item.question_id] = item;
  });
  return byId;
}

export const outcomeOf = (result) => result?.outcome || null;
export const isCorrect = (result) => result?.outcome === "correct";
export const isSkipped = (result) => result?.outcome === "skipped";

// Score straight from the server's outcomes, so the status shown on each
// question and the totals can never disagree.
export function summarize(questions, resultsById) {
  const total = questions.length;
  const correct = questions.filter((q) => isCorrect(resultsById[q.question_id])).length;
  return {
    correct,
    wrong: total - correct,
    total,
    percentage: total === 0 ? 0 : Math.round((correct / total) * 100),
  };
}

// Text for an answer value. Never returns "undefined" or "null".
export function formatAnswer(value, fallback = NO_ANSWER_TEXT) {
  if (value === true) return "True";
  if (value === false) return "False";
  if (isBlank(value)) return fallback;
  return String(value);
}

export function explanationText(result) {
  return isBlank(result?.explanation) ? NO_EXPLANATION_TEXT : String(result.explanation).trim();
}

// Payload for POST /quiz/feedback, built from the server-graded results.
export function feedbackPayload(questions, resultsById) {
  return questions.map((q) => {
    const result = resultsById[q.question_id];
    return {
      question: q.question,
      topic: q.topic || "General",
      correct_answer: formatAnswer(result?.correct_answer, ""),
      user_answer: formatAnswer(result?.selected_answer),
      is_correct: isCorrect(result),
    };
  });
}

// Questions to offer again: everything that was not answered correctly.
export function questionsToRetry(questions, resultsById) {
  return questions.filter((q) => !isCorrect(resultsById[q.question_id]));
}

export function submitErrorMessage(error) {
  if (error && !error.response) {
    return "We couldn't reach the server to check your answers. Check your connection and try again. Your answers are saved.";
  }
  if (error.response.status === 404) {
    return "This quiz is no longer available. Please generate a new quiz.";
  }
  return "We couldn't check your answers right now. Please try again. Your answers are saved.";
}
