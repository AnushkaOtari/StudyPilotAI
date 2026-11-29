import api from "./api";

// Adaptive Learning API (backend routes/adaptive.py, prefix /learning/adaptive).
// Thin wrappers over the shared Axios client, so the JWT header, base URL and
// 401 handling are the same as everywhere else. Nothing is decided here: the
// backend chooses when to suggest, writes the explanations and judges outcomes.

const BASE = "/learning/adaptive";
const enc = encodeURIComponent;

export async function getTeachingStyles({ signal } = {}) {
  const { data } = await api.get(`${BASE}/styles`, { signal });
  return data; // { styles: [{id, label, group}], max_per_topic, note }
}

export async function getPreferences({ signal } = {}) {
  const { data } = await api.get(`${BASE}/preferences`, { signal });
  return data; // { preferences: [{topic_id, topic, styles, style_labels, source, ...}] }
}

// Existing topic: replace its styles, by stable topic id.
export async function setPreferenceByTopicId(topicId, styles) {
  const { data } = await api.put(`${BASE}/preferences/${enc(topicId)}`, { styles });
  return data;
}

// Topic by name (registered by the backend if it is new).
export async function setPreferenceByTopicName(topic, styles) {
  const { data } = await api.post(`${BASE}/preferences`, { topic, styles });
  return data;
}

export async function deletePreference(topicId) {
  const { data } = await api.delete(`${BASE}/preferences/${enc(topicId)}`);
  return data; // { topic_id, deleted: true }
}

// The backend first brings suggestions up to date with the student's evidence
// (idempotent), then lists them. status: pending | accepted | declined | all ...
export async function getSuggestions({ status = "pending", signal } = {}) {
  const { data } = await api.get(`${BASE}/suggestions`, { params: { status }, signal });
  return data; // { suggestions: [...], created }
}

// decision: "accept" | "keep_current". `styles` (accept only) is optional.
export async function respondToSuggestion(suggestionId, decision, styles) {
  const body = { decision };
  if (styles && styles.length) body.styles = styles;
  const { data } = await api.post(`${BASE}/suggestions/${enc(suggestionId)}/respond`, body);
  return data; // { suggestion, duplicate, preference }
}

// Preview a suggested approach: changes nothing on the server.
export async function previewSuggestion(suggestionId, { chatId, document, question } = {}) {
  const body = { chat_id: chatId };
  if (document) body.document = document;
  if (question) body.question = question;
  const { data } = await api.post(`${BASE}/suggestions/${enc(suggestionId)}/preview`, body);
  return data; // ExplanationResponse
}

// Personalized explanation. Exactly one of topicId / topic.
export async function explainTopic({ chatId, topicId, topic, document, question, styles }) {
  const body = { chat_id: chatId };
  if (topicId) body.topic_id = topicId;
  else body.topic = topic;
  if (document) body.document = document;
  if (question) body.question = question;
  if (styles && styles.length) body.styles = styles;
  const { data } = await api.post(`${BASE}/explain`, body);
  return data; // ExplanationResponse
}

// result: "understood" | "partial" | "not_understood"
export async function submitUnderstandingCheck(explanationId, result) {
  const { data } = await api.post(`${BASE}/explanations/${enc(explanationId)}/check`, { result });
  return data; // { explanation_id, outcome, recorded, counts_toward_mastery, note }
}

export async function getEffectiveness({ signal } = {}) {
  const { data } = await api.get(`${BASE}/effectiveness`, { signal });
  return data; // { effectiveness: {...}, evaluations: [...] }
}

// The student's topics with stable ids (read-only, from the Topics API).
export async function getLearningTopics({ signal } = {}) {
  const { data } = await api.get("/learning/topics", { signal });
  return data; // { topics: [{topic_id, canonical_topic, merged_into, ...}] }
}
