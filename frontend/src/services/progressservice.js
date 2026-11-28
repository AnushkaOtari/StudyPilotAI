import api from "./api";

export const PROGRESS_PERIODS = [
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "90d", label: "90 days" },
  { value: "all", label: "All time" },
];

export const DEFAULT_PROGRESS_PERIOD = "30d";

/**
 * GET /learning/progress/dashboard
 *
 * period   "7d" | "30d" | "90d" | "all" (backend default: "30d")
 * chatId   optional: limit the dashboard to one chat
 * document optional: limit to one PDF (the backend needs chatId with it)
 * signal   optional AbortSignal, so a superseded request can be cancelled
 */
export async function getProgressDashboard(
  period = DEFAULT_PROGRESS_PERIOD,
  { chatId, document, signal } = {}
) {
  const params = { period };
  if (chatId) params.chat_id = chatId;
  if (document) params.document = document;

  const response = await api.get("/learning/progress/dashboard", { params, signal });
  return response.data;
}
