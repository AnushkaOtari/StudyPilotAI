import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ArrowLeft, Sparkles } from "lucide-react";
import {
  deletePreference,
  getEffectiveness,
  getLearningTopics,
  getPreferences,
  getSuggestions,
  getTeachingStyles,
  previewSuggestion,
  respondToSuggestion,
  setPreferenceByTopicId,
  setPreferenceByTopicName,
} from "../services/adaptiveservice";
import { friendlyError, selectableStyles } from "../utils/adaptive";
import SuggestionsSection from "../components/adaptive/SuggestionsSection";
import PreferencesSection from "../components/adaptive/PreferencesSection";
import ExplanationSection from "../components/adaptive/ExplanationSection";
import EffectivenessSection from "../components/adaptive/EffectivenessSection";
import "./AdaptivePage.css";

// Load one resource. Keeps the last good data while reloading (so a refresh
// after a decision does not blank the section), ignores superseded requests.
function useRemote(loader) {
  const [tick, setTick] = useState(0);
  const [result, setResult] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    loader({ signal: controller.signal })
      .then((data) => setResult({ tick, data, error: null }))
      .catch((error) => {
        if (controller.signal.aborted || error?.code === "ERR_CANCELED") return;
        console.error("Adaptive Learning request failed:", error?.message);
        setResult((previous) => ({ tick, data: previous?.data ?? null, error }));
      });
    return () => controller.abort();
  }, [loader, tick]);

  const loading = !result || result.tick !== tick;
  return {
    loading,
    data: result?.data ?? null,
    error: loading ? null : result.error,
    reload: useCallback(() => setTick((t) => t + 1), []),
    update: useCallback(
      (fn) => setResult((r) => (r ? { ...r, data: fn(r.data) } : r)),
      []
    ),
  };
}

function AdaptivePage() {
  const location = useLocation();
  // Same convention as Quiz and Flashcards: the chat comes from the link state.
  const chatId = location.state?.chatId || null;

  const styles = useRemote(getTeachingStyles);
  const preferences = useRemote(getPreferences);
  const suggestions = useRemote(getSuggestions);
  const topics = useRemote(getLearningTopics);
  const effectiveness = useRemote(getEffectiveness);

  const [notice, setNotice] = useState(null); // { kind: "success" | "error", text }
  const [busyId, setBusyId] = useState(null);
  const busyRef = useRef(false);
  const [preview, setPreview] = useState(null); // { id, status, data, error }
  const previewToken = useRef(0);

  const catalogue = styles.data?.styles || [];
  const choices = selectableStyles(catalogue);
  const maxStyles = styles.data?.max_per_topic || 4;
  const savedPreferences = preferences.data?.preferences || [];
  const topicList = (topics.data?.topics || []).filter((t) => !t.merged_into);

  /* ---------------------------------------------------- suggestion actions */

  const decide = async (suggestion, decision) => {
    if (busyRef.current) return; // one decision at a time
    busyRef.current = true;
    setBusyId(suggestion.suggestion_id);
    setNotice(null);
    try {
      await respondToSuggestion(suggestion.suggestion_id, decision);
      suggestions.update((d) => ({
        ...d,
        suggestions: (d?.suggestions || []).filter((s) => s.suggestion_id !== suggestion.suggestion_id),
      }));
      setPreview(null);
      setNotice({
        kind: "success",
        text:
          decision === "accept"
            ? `Done. We'll use this approach for ${suggestion.topic || "this topic"}. You can change it anytime in Teaching preferences.`
            : `Okay, you'll keep your current approach for ${suggestion.topic || "this topic"}.`,
      });
      if (decision === "accept") {
        preferences.reload();
        effectiveness.reload();
      }
    } catch (error) {
      setNotice({
        kind: "error",
        text: friendlyError(error, "We couldn't save your choice. Nothing was changed, so please try again."),
      });
      if (error?.response?.status === 409) suggestions.reload();
    } finally {
      busyRef.current = false;
      setBusyId(null);
    }
  };

  const openPreview = async (suggestion) => {
    const token = ++previewToken.current;
    setPreview({ id: suggestion.suggestion_id, status: "loading", data: null, error: null });
    try {
      const data = await previewSuggestion(suggestion.suggestion_id, { chatId });
      if (token === previewToken.current) {
        setPreview({ id: suggestion.suggestion_id, status: "ready", data, error: null });
      }
    } catch (error) {
      if (token === previewToken.current) {
        setPreview({
          id: suggestion.suggestion_id,
          status: "error",
          data: null,
          error: friendlyError(error, "We couldn't prepare the preview. Please try again."),
        });
      }
    }
  };

  const closePreview = () => {
    previewToken.current += 1; // ignore a preview that is still loading
    setPreview(null);
  };

  /* --------------------------------------------------- preference actions */

  const savePreference = async ({ topicId, topicName, styles: chosen }) => {
    const saved = topicId
      ? await setPreferenceByTopicId(topicId, chosen)
      : await setPreferenceByTopicName(topicName, chosen);
    preferences.reload();
    if (!topicId) topics.reload();
    return saved;
  };

  const removePreference = async (topicId) => {
    await deletePreference(topicId);
    preferences.reload();
  };

  return (
    <div className="ad-page">
      <div className="ad-shell">
        <header className="ad-header">
          <Link to="/chat" className="ad-back-link">
            <ArrowLeft size={16} aria-hidden="true" />
            Back to chat
          </Link>
          <h1 className="ad-title">
            <Sparkles size={26} aria-hidden="true" />
            Adaptive Learning
          </h1>
          <p className="ad-subtitle">
            Choose how you like topics explained. StudyPilot may suggest a different approach when it
            could help, and you decide whether to use it. Your preferences are personal choices, not a
            measure of ability, and you can change them anytime.
          </p>
        </header>

        <div className="ad-live" role="status" aria-live="polite">
          {notice && (
            <div className={`ad-notice ad-notice-${notice.kind}`} role={notice.kind === "error" ? "alert" : undefined}>
              {notice.text}
              <button type="button" className="ad-link-btn" onClick={() => setNotice(null)}>
                Dismiss
              </button>
            </div>
          )}
        </div>

        <main className="ad-main">
          <SuggestionsSection
            state={suggestions}
            catalogue={catalogue}
            preferences={savedPreferences}
            chatId={chatId}
            busyId={busyId}
            preview={preview}
            onPreview={openPreview}
            onClosePreview={closePreview}
            onDecide={decide}
          />

          <PreferencesSection
            preferencesState={preferences}
            stylesState={styles}
            choices={choices}
            catalogue={catalogue}
            maxStyles={maxStyles}
            topics={topicList}
            onSave={savePreference}
            onRemove={removePreference}
            onNotice={setNotice}
          />

          <ExplanationSection
            chatId={chatId}
            catalogue={catalogue}
            topics={topicList}
            savedPreferences={savedPreferences}
          />

          <EffectivenessSection state={effectiveness} catalogue={catalogue} />
        </main>
      </div>
    </div>
  );
}

export default AdaptivePage;
