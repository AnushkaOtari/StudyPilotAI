import api from "./api";

export async function generateQuiz(chat_id, pdf_name, num_questions, difficulty, question_type) {
  const response = await api.post("/quiz/generate", {
    pdf_name: pdf_name || null,
    num_questions,
    chat_id,
    difficulty,
    question_type,
  });
  return response.data;
}

export async function getQuizFeedback(results) {
  const response = await api.post("/quiz/feedback", {
    results,
  });
  return response.data.feedback;
}

// Submit a finished attempt. The server grades it against its own answer key
// and returns, per question, the outcome, correct answer and explanation.
// The request may carry only the chosen answers (extra fields are rejected).
export async function submitQuiz({ chatId, quizId, attemptId, answers }) {
  const response = await api.post("/learning/quiz/submit", {
    chat_id: chatId,
    quiz_id: quizId,
    attempt_id: attemptId,
    answers,
  });
  return response.data;
}
