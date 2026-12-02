import { useState } from "react";
import SectionState from "./SectionState";
import { StyleChoice, StyleTag } from "./StyleChip";
import { friendlyError, splitStyleChoices, styleLabel, toggleStyle } from "../../utils/adaptive";

const NEW_TOPIC = "__new__";

const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x));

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
  const offered = new Set(choices.map((c) => c.id));
  const { depth, extras } = splitStyleChoices(choices);

  const savedForTopic = saved.find((p) => p.topic_id === topicKey);
  // Start from the saved choice, dropping a style the picker does not offer.
  const startingFrom = (pref) => (pref ? pref.styles.filter((id) => offered.has(id)) : []);

  const pickTopic = (key) => {
    setTopicKey(key);
    setSelected(startingFrom(saved.find((p) => p.topic_id === key)));
  };

  const editSaved = (pref) => {
    setTopicKey(pref.topic_id);
    setSelected(startingFrom(pref));
  };

  const reset = () => {
    setSelected([]);
    setTopicKey("");
    setNewTopic("");
  };

  const isNew = topicKey === NEW_TOPIC;
  const hasTopic = isNew ? newTopic.trim() !== "" : topicKey !== "";
  const unchanged = !!savedForTopic && sameSet(selected, savedForTopic.styles);
  const canSave = hasTopic && selected.length > 0 && !saving && !unchanged;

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
      reset();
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
      if (topicKey === pref.topic_id) reset();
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

  const renderChoice = (style) => {
    const checked = selected.includes(style.id);
    return (
      <StyleChoice
        key={style.id}
        style={style}
        checked={checked}
        disabled={!checked && selected.length >= maxStyles}
        onToggle={() => setSelected((cur) => toggleStyle(cur, style, catalogue, maxStyles))}
      />
    );
  };

  return (
    <section className="ad-section ad-s-preferences" aria-labelledby="ad-prefs-title">
      <div className="ad-section-head">
        <h2 id="ad-prefs-title" className="ad-section-title">Your preferred teaching approach</h2>
        <p className="ad-section-hint">
          Used when you ask for a personalized explanation of that topic. You can change this preference anytime.
        </p>
      </div>

      <SectionState
        state={preferencesState}
        label="your preferences"
        empty={saved.length === 0}
        emptyText="No saved preferences yet. Pick a topic below whenever you like."
      >
        <ul className="ad-list ad-list-tight">
          {saved.map((pref) => (
            <li key={pref.topic_id} className={`ad-pref${topicKey === pref.topic_id ? " is-editing" : ""}`}>
              <h4 className="ad-pref-title">{pref.topic}</h4>
              <span className="ad-chips">
                {pref.styles.map((id) => (
                  <StyleTag key={id} id={id} label={styleLabel(id, catalogue)} />
                ))}
              </span>
              <div className="ad-pref-actions">
                <button type="button" className="ad-btn ad-btn-small" onClick={() => editSaved(pref)}>
                  Change
                </button>
                <button
                  type="button"
                  className="ad-btn ad-btn-small ad-btn-ghost"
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

      <h3 className="ad-subhead">Choose how you&apos;d like this topic explained</h3>
      <SectionState
        state={stylesState}
        label="the teaching options"
        empty={choices.length === 0}
        emptyText="No teaching options are available right now."
      >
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
            <legend className="ad-legend">
              <span>Teaching approach</span>
              <span className="ad-count" aria-live="polite">
                {selected.length} of {maxStyles} selected
              </span>
            </legend>

            {depth.length > 0 && (
              <div className="ad-choice-group">
                <p className="ad-group-label">Depth <span>(pick one)</span></p>
                <div className="ad-choices">{depth.map(renderChoice)}</div>
              </div>
            )}
            {extras.length > 0 && (
              <div className="ad-choice-group">
                <p className="ad-group-label">Add-ons <span>(combine freely)</span></p>
                <div className="ad-choices">{extras.map(renderChoice)}</div>
              </div>
            )}
          </fieldset>

          <div className="ad-actions">
            <button type="submit" className="ad-btn ad-btn-primary" disabled={!canSave}>
              {saving ? "Saving…" : savedForTopic ? "Update preference" : "Save preference"}
            </button>
            {(hasTopic || selected.length > 0) && (
              <button type="button" className="ad-btn ad-btn-ghost" onClick={reset} disabled={saving}>
                Cancel
              </button>
            )}
          </div>
        </form>
      </SectionState>
    </section>
  );
}

export default PreferencesSection;
