import { useState } from "react";
import SectionState from "./SectionState";
import { friendlyError, styleLabels, toggleStyle } from "../../utils/adaptive";

const NEW_TOPIC = "__new__";

function PreferencesSection({
  preferencesState,
  stylesState,
  choices,
  catalogue,
  maxStyles,
  topics,
  onSave,
  onRemove,
  onNotice,
}) {
  const [topicKey, setTopicKey] = useState("");
  const [newTopic, setNewTopic] = useState("");
  const [selected, setSelected] = useState([]);
  const [saving, setSaving] = useState(false);
  const [removingId, setRemovingId] = useState(null);

  const saved = preferencesState.data?.preferences || [];
  const topicName = (t) => t.canonical_topic || t.canonical_label || t.topic || t.topic_id;

  const pickTopic = (key) => {
    setTopicKey(key);
    const existing = saved.find((p) => p.topic_id === key);
    // Start from the saved choice, dropping a style the picker does not offer.
    const offered = new Set(choices.map((c) => c.id));
    setSelected(existing ? existing.styles.filter((id) => offered.has(id)) : []);
  };

  const editSaved = (pref) => {
    setTopicKey(pref.topic_id);
    const offered = new Set(choices.map((c) => c.id));
    setSelected(pref.styles.filter((id) => offered.has(id)));
  };

  const isNew = topicKey === NEW_TOPIC;
  const hasTopic = isNew ? newTopic.trim() !== "" : topicKey !== "";
  const canSave = hasTopic && selected.length > 0 && !saving;

  const submit = async (e) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    onNotice(null);
    try {
      await onSave(
        isNew
          ? { topicName: newTopic.trim(), styles: selected }
          : { topicId: topicKey, styles: selected }
      );
      onNotice({ kind: "success", text: "Saved. You can change this preference anytime." });
      setSelected([]);
      setTopicKey("");
      setNewTopic("");
    } catch (error) {
      onNotice({
        kind: "error",
        text: friendlyError(error, "We couldn't save your preference. Please try again."),
      });
    } finally {
      setSaving(false);
    }
  };

  const remove = async (pref) => {
    if (removingId) return;
    setRemovingId(pref.topic_id);
    onNotice(null);
    try {
      await onRemove(pref.topic_id);
      if (topicKey === pref.topic_id) {
        setTopicKey("");
        setSelected([]);
      }
      onNotice({ kind: "success", text: `Removed your preference for ${pref.topic}.` });
    } catch (error) {
      onNotice({
        kind: "error",
        text: friendlyError(error, "We couldn't remove that preference. Please try again."),
      });
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <section className="ad-section" aria-labelledby="ad-prefs-title">
      <h2 id="ad-prefs-title" className="ad-section-title">Your preferred teaching approach</h2>
      <p className="ad-section-hint">
        Choose how you&apos;d like each topic explained. You can change this preference anytime.
      </p>

      <h3 className="ad-subtitle-sm">Saved preferences</h3>
      <SectionState
        state={preferencesState}
        label="your preferences"
        empty={saved.length === 0}
        emptyText="You haven't chosen a teaching approach yet. You can pick one for any topic whenever you like."
      >
        <ul className="ad-list">
          {saved.map((pref) => (
            <li key={pref.topic_id} className="ad-card ad-card-compact">
              <div className="ad-card-head">
                <h4 className="ad-card-title">{pref.topic}</h4>
              </div>
              <span className="ad-chips">
                {styleLabels(pref.styles, catalogue).map((l) => (
                  <span key={l} className="ad-chip">{l}</span>
                ))}
              </span>
              <div className="ad-actions">
                <button type="button" className="ad-btn" onClick={() => editSaved(pref)}>
                  Change
                </button>
                <button
                  type="button"
                  className="ad-btn"
                  disabled={removingId !== null}
                  aria-label={`Remove preference for ${pref.topic}`}
                  onClick={() => remove(pref)}
                >
                  {removingId === pref.topic_id ? "Removing…" : "Remove"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      </SectionState>

      <h3 className="ad-subtitle-sm">Choose how you&apos;d like this topic explained</h3>
      <SectionState state={stylesState} label="the teaching options" empty={choices.length === 0} emptyText="No teaching options are available right now.">
        <form className="ad-form" onSubmit={submit}>
          <label className="ad-label" htmlFor="ad-topic-select">Topic</label>
          <select id="ad-topic-select" className="ad-input" value={topicKey} onChange={(e) => pickTopic(e.target.value)}>
            <option value="">Select a topic</option>
            {topics.map((t) => (
              <option key={t.topic_id} value={t.topic_id}>{topicName(t)}</option>
            ))}
            <option value={NEW_TOPIC}>Another topic…</option>
          </select>

          {isNew && (
            <>
              <label className="ad-label" htmlFor="ad-new-topic">Topic name</label>
              <input
                id="ad-new-topic"
                className="ad-input"
                type="text"
                maxLength={120}
                value={newTopic}
                onChange={(e) => setNewTopic(e.target.value)}
              />
            </>
          )}

          <fieldset className="ad-fieldset">
            <legend className="ad-label">
              Teaching approach (choose up to {maxStyles})
            </legend>
            <div className="ad-style-grid">
              {choices.map((style) => {
                const checked = selected.includes(style.id);
                const atLimit = !checked && selected.length >= maxStyles;
                return (
                  <label key={style.id} className={`ad-style${checked ? " is-selected" : ""}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={atLimit}
                      onChange={() => setSelected((cur) => toggleStyle(cur, style, catalogue, maxStyles))}
                    />
                    <span>{style.label}</span>
                  </label>
                );
              })}
            </div>
            <p className="ad-muted">
              Choosing one depth option (for example simple or advanced) replaces another depth option.
            </p>
          </fieldset>

          <button type="submit" className="ad-btn ad-btn-primary" disabled={!canSave}>
            {saving ? "Saving…" : "Save preference"}
          </button>
        </form>
      </SectionState>
    </section>
  );
}

export default PreferencesSection;
