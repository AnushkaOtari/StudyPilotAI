import {
  BookOpen,
  Check,
  Feather,
  Lightbulb,
  ListOrdered,
  Repeat,
  Rocket,
  Shapes,
  Target,
} from "lucide-react";

// Icons are decoration only, keyed by the backend style id. A style the map
// does not know simply has no icon; nothing else depends on it.
const ICONS = {
  simple: Feather,
  detailed: BookOpen,
  advanced: Rocket,
  step_by_step: ListOrdered,
  examples: Lightbulb,
  analogy: Shapes,
  revision: Repeat,
  practice: Target,
};

function StyleIcon({ id, size = 15 }) {
  const Icon = ICONS[id];
  return Icon ? <Icon size={size} aria-hidden="true" /> : null;
}

// Read-only tag, used on suggestion cards and saved preferences.
export function StyleTag({ id, label }) {
  return (
    <span className="ad-chip">
      <StyleIcon id={id} size={13} />
      {label}
    </span>
  );
}

// Selectable chip. A real checkbox sits inside the label, so keyboard and
// screen-reader behaviour is native; the visual is the chip around it.
export function StyleChoice({ style, checked, disabled, onToggle }) {
  return (
    <label className={`ad-choice${checked ? " is-selected" : ""}${disabled ? " is-disabled" : ""}`}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={onToggle} />
      <StyleIcon id={style.id} />
      <span className="ad-choice-text">{style.label}</span>
      <Check size={14} className="ad-choice-check" aria-hidden="true" />
    </label>
  );
}
