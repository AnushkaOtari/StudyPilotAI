import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const apiMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../src/services/api", () => ({ default: apiMock }));
vi.mock("../src/hooks/useAuth", () => {
  const useAuth = () => ({ currentUser: { id: 7, name: "Tester" } });
  return { default: useAuth, useAuth };
});

import QuizPage from "../src/pages/QuizPage";
import {
  buildSubmission, canSubmit, formatAnswer, explanationText, summarize, indexResults,
} from "../src/utils/quizResults";

/* ---------------------------------------------------------------------------
   Fixtures follow the real backend, not invented shapes:
   - POST /quiz/generate  -> quiz_store.public_questions(): quiz_id, question_id,
     question, type, difficulty, topic, options (mcq only). NO correct_answer,
     NO explanation (routes/quiz.py, test_quiz_security.py).
   - POST /learning/quiz/submit -> QuizSubmissionResponse / QuizItemResult
     (routes/learning.py, schemas/learning_schema.py).
   The questions/answers are the ones used by the backend's own
   test_quiz_security.py (GENERATED).
--------------------------------------------------------------------------- */
const QUIZ_ID = "quiz0000000000000000000000000001";
const Q = ["q1".padEnd(32, "0"), "q2".padEnd(32, "0"), "q3".padEnd(32, "0")];

const generated = [
  { quiz_id: QUIZ_ID, question_id: Q[0], question: "What produces ATP?", type: "mcq", difficulty: "easy", topic: "Cell Biology",
    options: ["Mitochondria", "Nucleus", "Ribosome", "Golgi apparatus"] },
  { quiz_id: QUIZ_ID, question_id: Q[1], question: "The nucleus stores DNA.", type: "true_false", difficulty: "medium", topic: "Cell Biology" },
  { quiz_id: QUIZ_ID, question_id: Q[2], question: "Ribosomes build ____.", type: "fill_blank", difficulty: "hard", topic: "Protein Synthesis" },
];

const item = (n, over) => ({
  item_key: Q[n], question_id: Q[n], recorded: true, source_chunk: null, ...over,
});
const answerKey = [
  { correct_answer: "Mitochondria", explanation: "Mitochondria make most of the cell's ATP." },
  { correct_answer: true, explanation: "DNA is kept in the nucleus." },
  { correct_answer: "proteins", explanation: "Ribosomes read mRNA to build proteins." },
];
const submitResponse = (outcomes, selected, keyOverrides = {}) => ({
  quiz_id: QUIZ_ID, session_id: "attempt", recorded: 3, duplicates: 0,
  results: outcomes.map((outcome, n) =>
    item(n, {
      outcome,
      score: outcome === "correct" ? 1 : outcome === "incorrect" ? 0 : null,
      selected_answer: selected[n],
      ...answerKey[n],
      ...(keyOverrides[n] || {}),
    })
  ),
});

function renderQuiz() {
  return render(
    <MemoryRouter initialEntries={[{ pathname: "/quiz", state: { chatId: "chat1" } }]}>
      <QuizPage />
    </MemoryRouter>
  );
}

// Walk the UI: generate, answer, finish. `picks` = [mcq option | null, true/false/null, text | null]
async function takeQuiz(picks) {
  fireEvent.click(await screen.findByRole("button", { name: /generate quiz/i }));
  await screen.findByText("Question 1 of 3");
  if (picks[0] !== null) fireEvent.click(screen.getByRole("button", { name: picks[0] }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  if (picks[1] !== null) fireEvent.click(screen.getByRole("button", { name: picks[1] ? "True" : "False" }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  if (picks[2] !== null) fireEvent.change(screen.getByPlaceholderText(/type your answer/i), { target: { value: picks[2] } });
  fireEvent.click(screen.getByRole("button", { name: /finish quiz/i }));
}

const reviewItem = (n) => screen.getAllByText(/^Question \d$/)[n].closest(".question-review-item");

beforeEach(() => {
  localStorage.clear();
  apiMock.get.mockReset().mockResolvedValue({ data: ["Cells.pdf"] });
  apiMock.post.mockReset();
});

function mockApi({ submit, feedback = "Nice work." }) {
  apiMock.post.mockImplementation((url) => {
    if (url === "/quiz/generate") return Promise.resolve({ data: generated });
    if (url === "/learning/quiz/submit") return typeof submit === "function" ? submit() : Promise.resolve({ data: submit });
    if (url === "/quiz/feedback") return Promise.resolve({ data: { feedback } });
    return Promise.reject(new Error(`unexpected ${url}`));
  });
}

describe("what the student sends for grading", () => {
  it("submits only the question ids and chosen answers to /learning/quiz/submit", async () => {
    mockApi({ submit: submitResponse(["correct", "correct", "correct"], ["Mitochondria", true, "proteins"]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", true, "proteins"]);
    await screen.findByText("Quiz Results");

    const call = apiMock.post.mock.calls.find(([url]) => url === "/learning/quiz/submit");
    const body = call[1];
    expect(Object.keys(body).sort()).toEqual(["answers", "attempt_id", "chat_id", "quiz_id"]);
    expect(body.chat_id).toBe("chat1");
    expect(body.quiz_id).toBe(QUIZ_ID);
    expect(body.attempt_id).toMatch(/\S{8,}/);
    expect(body.answers).toEqual([
      { question_id: Q[0], selected_answer: "Mitochondria" },
      { question_id: Q[1], selected_answer: true },
      { question_id: Q[2], selected_answer: "proteins" },
    ]);
  });

  it("sends unanswered questions as null and False as false", () => {
    const sub = buildSubmission(generated, { 1: false }, { chatId: "c", attemptId: "a" });
    expect(sub.answers.map((a) => a.selected_answer)).toEqual([null, false, null]);
  });
});

describe("result screen uses the server's verdicts", () => {
  it("MCQ wrong: shows the real correct answer and explanation, never 'undefined'", async () => {
    mockApi({ submit: submitResponse(["incorrect", "correct", "correct"], ["Nucleus", true, "proteins"]) });
    const { container } = renderQuiz();
    await takeQuiz(["Nucleus", true, "proteins"]);
    await screen.findByText("Quiz Results");

    const first = within(reviewItem(0));
    expect(first.getByText("Incorrect")).toBeInTheDocument();
    expect(first.getByText("Nucleus")).toBeInTheDocument();
    expect(first.getByText("Mitochondria")).toBeInTheDocument(); // Correct Answer
    expect(first.getByText("Mitochondria make most of the cell's ATP.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/undefined|null/);
  });

  it("True/False wrong: shows True/False words, not booleans", async () => {
    mockApi({ submit: submitResponse(["correct", "incorrect", "correct"], ["Mitochondria", false, "proteins"]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", false, "proteins"]);
    await screen.findByText("Quiz Results");

    const second = within(reviewItem(1));
    expect(second.getByText("Incorrect")).toBeInTheDocument();
    expect(second.getByText("False")).toBeInTheDocument();      // their answer
    expect(second.getByText("True")).toBeInTheDocument();       // correct answer
    expect(second.getByText("DNA is kept in the nucleus.")).toBeInTheDocument();
  });

  it("Fill in the blank wrong: shows what was typed and the correct text", async () => {
    mockApi({ submit: submitResponse(["correct", "correct", "incorrect"], ["Mitochondria", true, "lipids"]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", true, "lipids"]);
    await screen.findByText("Quiz Results");

    const third = within(reviewItem(2));
    expect(third.getByText("lipids")).toBeInTheDocument();
    expect(third.getByText("proteins")).toBeInTheDocument();
    expect(third.getByText("Ribosomes read mRNA to build proteins.")).toBeInTheDocument();
  });

  it("a correct answer is marked Correct, whatever the server's text casing", async () => {
    // Server grading is trimmed + case-insensitive: "PROTEINS " is correct.
    mockApi({ submit: submitResponse(["correct", "correct", "correct"], ["Mitochondria", true, "PROTEINS "]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", true, "PROTEINS "]);
    await screen.findByText("Quiz Results");
    expect(screen.getAllByText("Correct")).toHaveLength(3);
    expect(screen.getByText("Passed")).toBeInTheDocument();
  });

  it("score, percentage, wrong count and status all come from the same outcomes", async () => {
    mockApi({ submit: submitResponse(["correct", "incorrect", "skipped"], ["Mitochondria", false, null]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", false, null]);
    await screen.findByText("Quiz Results");

    expect(screen.getByText("1 / 3")).toBeInTheDocument();
    expect(screen.getByText("33%")).toBeInTheDocument();
    expect(screen.getByText("Needs Review")).toBeInTheDocument();
    const wrong = screen.getByText("Wrong Answers").nextElementSibling;
    expect(wrong).toHaveTextContent("2");
    expect(within(reviewItem(2)).getByText("Not answered")).toBeInTheDocument();
    expect(within(reviewItem(2)).getByText("(No Answer)")).toBeInTheDocument();
  });

  it("does not grade in the browser: a student answer matching nothing local is still shown as the server says", async () => {
    // The server says "correct" for an answer the client could not have verified.
    mockApi({ submit: submitResponse(["correct", "correct", "correct"], ["Mitochondria", true, "proteins"]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", true, "proteins"]);
    await screen.findByText("3 / 3");
  });
});

describe("missing optional fields", () => {
  it("shows meaningful fallbacks when the explanation is null or blank", async () => {
    mockApi({
      submit: submitResponse(["incorrect", "incorrect", "correct"], ["Nucleus", false, "proteins"], {
        0: { explanation: null },
        1: { explanation: "   " },
      }),
    });
    const { container } = renderQuiz();
    await takeQuiz(["Nucleus", false, "proteins"]);
    await screen.findByText("Quiz Results");

    expect(within(reviewItem(0)).getByText("No explanation was provided for this question.")).toBeInTheDocument();
    expect(within(reviewItem(1)).getByText("No explanation was provided for this question.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/undefined|null/);
  });

  it("shows a fallback if the correct answer is missing from a result", async () => {
    mockApi({
      submit: submitResponse(["incorrect", "correct", "correct"], ["Nucleus", true, "proteins"], {
        0: { correct_answer: undefined },
      }),
    });
    const { container } = renderQuiz();
    await takeQuiz(["Nucleus", true, "proteins"]);
    await screen.findByText("Quiz Results");
    expect(within(reviewItem(0)).getByText("The correct answer isn't available for this question.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/undefined/);
  });
});

describe("submission failures", () => {
  it("stays on the quiz with a friendly error and keeps the answers; retry reuses the same attempt id", async () => {
    let calls = 0;
    mockApi({
      submit: () => {
        calls += 1;
        return calls === 1
          ? Promise.reject({ message: "boom", response: { status: 500, data: { detail: "Traceback secret" } } })
          : Promise.resolve({ data: submitResponse(["correct", "correct", "correct"], ["Mitochondria", true, "proteins"]) });
      },
    });
    const { container } = renderQuiz();
    await takeQuiz(["Mitochondria", true, "proteins"]);

    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't check your answers/i);
    expect(container.textContent).not.toMatch(/Traceback|boom/);
    expect(screen.queryByText("Quiz Results")).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText(/type your answer/i)).toHaveValue("proteins");

    fireEvent.click(screen.getByRole("button", { name: /finish quiz/i }));
    await screen.findByText("Quiz Results");

    const submits = apiMock.post.mock.calls.filter(([url]) => url === "/learning/quiz/submit");
    expect(submits).toHaveLength(2);
    expect(submits[1][1].attempt_id).toBe(submits[0][1].attempt_id);
  });

  it("an old saved quiz without ids is refused with a clear message, not graded wrongly", async () => {
    localStorage.setItem("studypilot_7_chat_chat1_quiz_state", JSON.stringify({
      mode: "attempt", questions: [{ question: "Old?", type: "mcq", options: ["a", "b"], correct_answer: "a" }],
      answers: { 0: "a" }, currentIndex: 0, startTime: Date.now(),
    }));
    mockApi({ submit: {} });
    renderQuiz();
    fireEvent.click(await screen.findByRole("button", { name: /finish quiz/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/generate a new quiz/i);
    expect(apiMock.post).not.toHaveBeenCalled();
  });

  it("an old saved result screen (no verified results) restarts at the config screen", async () => {
    localStorage.setItem("studypilot_7_chat_chat1_quiz_state", JSON.stringify({
      mode: "result", questions: [{ question: "Old?", type: "mcq", correct_answer: "a" }], answers: { 0: "b" },
    }));
    renderQuiz();
    expect(await screen.findByRole("button", { name: /generate quiz/i })).toBeInTheDocument();
    expect(screen.queryByText("Quiz Results")).not.toBeInTheDocument();
  });
});

describe("retry incorrect", () => {
  it("retries everything not answered correctly as a new attempt of the same quiz", async () => {
    mockApi({ submit: submitResponse(["correct", "incorrect", "skipped"], ["Mitochondria", false, null]) });
    renderQuiz();
    await takeQuiz(["Mitochondria", false, null]);
    await screen.findByText("Quiz Results");
    const firstAttempt = apiMock.post.mock.calls.find(([u]) => u === "/learning/quiz/submit")[1].attempt_id;

    fireEvent.click(screen.getByRole("button", { name: /retry incorrect/i }));
    await screen.findByText("Question 1 of 2");

    mockApi({ submit: { quiz_id: QUIZ_ID, session_id: "x", recorded: 2, duplicates: 0, results: [
      item(1, { outcome: "correct", score: 1, selected_answer: true, ...answerKey[1] }),
      item(2, { outcome: "correct", score: 1, selected_answer: "proteins", ...answerKey[2] }),
    ] } });
    fireEvent.click(screen.getByRole("button", { name: "True" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.change(screen.getByPlaceholderText(/type your answer/i), { target: { value: "proteins" } });
    fireEvent.click(screen.getByRole("button", { name: /finish quiz/i }));
    await screen.findByText("2 / 2");

    const second = apiMock.post.mock.calls.filter(([u]) => u === "/learning/quiz/submit").pop()[1];
    expect(second.quiz_id).toBe(QUIZ_ID);
    expect(second.attempt_id).not.toBe(firstAttempt);
    expect(second.answers.map((a) => a.question_id)).toEqual([Q[1], Q[2]]);
  });
});

describe("helpers", () => {
  it("canSubmit needs quiz_id and question_id on every question", () => {
    expect(canSubmit(generated)).toBe(true);
    expect(canSubmit([{ question: "x" }])).toBe(false);
    expect(canSubmit([])).toBe(false);
  });

  it("formatAnswer never returns undefined/null text", () => {
    expect(formatAnswer(true)).toBe("True");
    expect(formatAnswer(false)).toBe("False");
    expect(formatAnswer(undefined)).toBe("(No Answer)");
    expect(formatAnswer(null, "n/a")).toBe("n/a");
    expect(formatAnswer("  ")).toBe("(No Answer)");
    expect(formatAnswer("x")).toBe("x");
  });

  it("explanationText falls back only when the backend gave none", () => {
    expect(explanationText({ explanation: "Because." })).toBe("Because.");
    expect(explanationText({ explanation: null })).toMatch(/No explanation/);
    expect(explanationText(undefined)).toMatch(/No explanation/);
  });

  it("summarize counts only server 'correct' outcomes", () => {
    const byId = indexResults(submitResponse(["correct", "incorrect", "skipped"], ["Mitochondria", false, null]));
    expect(summarize(generated, byId)).toEqual({ correct: 1, wrong: 2, total: 3, percentage: 33 });
  });
});
