import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  ChartNoAxesCombined,
  ChevronRight,
  Minus,
  RefreshCw,
  Sparkles,
  TrendingDown,
  TrendingUp,
  TriangleAlert,
} from "lucide-react";
import {
  DEFAULT_PROGRESS_PERIOD,
  PROGRESS_PERIODS,
  getProgressDashboard,
} from "../services/progressservice";
import {
  EVIDENCE_TYPE_LABELS,
  LEVEL_ORDER,
  NOT_ENOUGH_DATA,
  PERIOD_PHRASES,
  RECOMMENDATION_LABELS,
  confidenceLabel,
  countRows,
  formatDateTime,
  formatDay,
  formatDelta,
  formatPercent,
  humanize,
  isNum,
  progressErrorMessage,
  timelineBuckets,
  topicPath,
  trendDeltaText,
  trendInfo,
} from "../utils/progress";
import ProgressRing from "../components/progress/ProgressRing";
import ActivityChart from "../components/progress/ActivityChart";
import "./ProgressPage.css";

const TOPICS_COLLAPSED = 6; // long topic lists start short; the rest is one click away

/* ---------------------------------------------------------------- pieces */

function MeterBar({ value, label }) {
  // Only ever rendered for a real number; callers never pass a missing value.
  const clamped = Math.max(0, Math.min(100, value));
  return (
    <div
      className="pp-meter"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clamped}
    >
      <div className="pp-meter-fill" style={{ width: `${clamped}%` }} />
    </div>
  );
}

function Badge({ children, tone = "neutral" }) {
  return <span className={`pp-badge pp-badge-${tone}`}>{children}</span>;
}

// Status is carried by the icon and the word, never by colour alone.
function TrendBadge({ trend }) {
  const info = trendInfo(trend);
  const Icon =
    info.key === "improving" ? TrendingUp : info.key === "declining" ? TrendingDown : Minus;
  const delta = trendDeltaText(trend);
  return (
    <Badge tone={info.key}>
      <Icon size={13} aria-hidden="true" />
      {info.label}
      {delta && info.key !== "unknown" ? ` (${delta})` : ""}
    </Badge>
  );
}

function SectionHeading({ id, icon: Icon, title, hint }) {
  return (
    <div className="pp-section-head">
      <h2 id={id} className="pp-section-title">
        {Icon && <Icon size={17} aria-hidden="true" />}
        {title}
      </h2>
      {hint && <p className="pp-section-hint">{hint}</p>}
    </div>
  );
}

// The name is the link; its ::after covers the whole row, so the entire row is
// one click target and keyboard users still get a single, clearly labelled stop.
function TopicName({ topicId, name }) {
  const path = topicPath(topicId);
  if (!path) return <span className="pp-topic-name">{name}</span>;
  return (
    <Link to={path} className="pp-topic-name pp-topic-link">
      {name}
      <ChevronRight size={15} aria-hidden="true" />
    </Link>
  );
}

function Reasons({ reasons, summary = "Why?" }) {
  if (!Array.isArray(reasons) || reasons.length === 0) return null;
  return (
    <details className="pp-details">
      <summary>{summary}</summary>
      <ul className="pp-reasons">
        {reasons.map((reason, i) => (
          <li key={i}>{reason}</li>
        ))}
      </ul>
    </details>
  );
}

function PeriodFilter({ value, onChange }) {
  return (
    <div className="pp-period">
      <span className="pp-period-label" id="pp-period-label">
        Period
      </span>
      <div className="pp-seg" role="group" aria-labelledby="pp-period-label">
        {PROGRESS_PERIODS.map((option) => (
          <button
            key={option.value}
            type="button"
            className={`pp-seg-btn${value === option.value ? " is-selected" : ""}`}
            aria-pressed={value === option.value}
            onClick={() => onChange(option.value)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/* --------------------------------------------------------------- loading */

function LoadingState() {
  return (
    <div className="pp-loading" role="status" aria-live="polite">
      <span className="pp-sr-only">Loading your learning progress…</span>
      <div className="pp-grid-top" aria-hidden="true">
        <div className="pp-card pp-skeleton pp-skeleton-tall" />
        <div className="pp-card pp-skeleton pp-skeleton-tall" />
      </div>
      <div className="pp-card pp-skeleton pp-skeleton-block" aria-hidden="true" />
      <div className="pp-card pp-skeleton pp-skeleton-block" aria-hidden="true" />
    </div>
  );
}

function ErrorState({ error, onRetry }) {
  return (
    <div className="pp-card pp-state" role="alert">
      <TriangleAlert size={30} aria-hidden="true" className="pp-state-icon" />
      <h2 className="pp-state-title">We couldn't load your progress</h2>
      <p className="pp-state-text">{progressErrorMessage(error)}</p>
      <button type="button" className="pp-btn pp-btn-primary" onClick={onRetry}>
        <RefreshCw size={16} aria-hidden="true" />
        Try again
      </button>
    </div>
  );
}

function EmptyState() {
  return (
    <div className="pp-card pp-state">
      <Sparkles size={30} aria-hidden="true" className="pp-state-icon" />
      <h2 className="pp-state-title">No learning activity yet</h2>
      <p className="pp-state-text">
        Answer a few quiz questions or study some flashcards and your progress will appear
        here. Nothing is scored until there is enough activity to measure fairly.
      </p>
      <Link to="/chat" className="pp-btn pp-btn-primary">
        Go to your chats
      </Link>
    </div>
  );
}

/* --------------------------------------------------------------- overall */

function RequirementsNote({ requirements }) {
  const r = requirements || {};
  const parts = [];
  if (isNum(r.min_distinct_items)) parts.push(`at least ${r.min_distinct_items} different questions or cards answered`);
  if (isNum(r.min_study_occasions)) parts.push(`${r.min_study_occasions} separate study sessions`);
  if (isNum(r.min_delayed_items) && isNum(r.retention_gap_hours)) {
    parts.push(`${r.min_delayed_items} items revisited ${r.retention_gap_hours}+ hours after first studying`);
  }
  if (parts.length === 0) return null;
  return (
    <details className="pp-details">
      <summary>What is needed for a score?</summary>
      <p className="pp-note">A topic gets a mastery score once it has {parts.join(", ")}.</p>
    </details>
  );
}

function OverallCard({ overall, change, period, requirements }) {
  const hasScore = overall.status === "ok" && isNum(overall.mastery);
  const changePhrase = PERIOD_PHRASES[period?.name] || "the selected period";
  const deltaText = isNum(change?.delta) ? formatDelta(change.delta) : null;
  const levels = LEVEL_ORDER.filter((level) => isNum(overall.by_level?.[level]));
  const total = overall.topics ?? 0;

  return (
    <section className="pp-card" aria-labelledby="pp-overall-title">
      <SectionHeading id="pp-overall-title" title="Overall mastery" hint="Long-term understanding." />

      {hasScore ? (
        <div className="pp-overall-body">
          <ProgressRing value={overall.mastery} label="Overall mastery">
            {formatPercent(overall.mastery)}
          </ProgressRing>
          <div className="pp-overall-meta">
            {overall.level && <Badge tone="level">{humanize(overall.level)}</Badge>}
            {total > 0 && (
              <p className="pp-muted">
                {overall.topics_with_mastery ?? 0} of {total} topic{total === 1 ? "" : "s"} measured
              </p>
            )}
            {levels.length > 0 && (
              <ul className="pp-chips" aria-label="Topics by mastery level">
                {levels.map((level) => (
                  <li key={level} className="pp-chip">
                    <strong>{overall.by_level[level]}</strong> {level}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      ) : (
        <div className="pp-unavailable">
          <p className="pp-unavailable-title">{NOT_ENOUGH_DATA}</p>
          {overall.reason && <p className="pp-muted">{overall.reason}</p>}
          {overall.status === "partial" && isNum(overall.assessed_topics_average) && (
            <p className="pp-muted">
              Average of the {overall.topics_with_mastery} topic
              {overall.topics_with_mastery === 1 ? "" : "s"} measured so far:{" "}
              <strong>{formatPercent(overall.assessed_topics_average)}</strong> (not an overall
              score).
            </p>
          )}
          {total > 0 && (
            <p className="pp-muted">
              {overall.topics_with_mastery ?? 0} of {total} topic{total === 1 ? "" : "s"} measured
            </p>
          )}
          <RequirementsNote requirements={requirements} />
        </div>
      )}

      <div className="pp-change">
        <span className="pp-change-label">Change over {changePhrase}</span>
        {deltaText ? (
          <span className="pp-change-value">
            {deltaText}
            {isNum(change.from) && isNum(change.to) && (
              <span className="pp-muted">
                {" "}
                ({formatPercent(change.from)} → {formatPercent(change.to)})
              </span>
            )}
          </span>
        ) : (
          <span className="pp-muted">
            Not available yet.{" "}
            {change?.reason || "Needs an overall score at the start and the end of the period."}
          </span>
        )}
      </div>
    </section>
  );
}

function RecentCard({ recent }) {
  const hasScore = recent?.status === "ok" && isNum(recent.accuracy);
  return (
    <section className="pp-card" aria-labelledby="pp-recent-title">
      <SectionHeading
        id="pp-recent-title"
        title="Recent performance"
        hint="New questions lately. Separate from overall mastery."
      />
      {hasScore ? (
        <>
          <div className="pp-bigstat">
            <span className="pp-bigstat-value">{formatPercent(recent.accuracy)}</span>
            <span className="pp-muted">first-attempt accuracy</span>
          </div>
          <MeterBar value={recent.accuracy} label="Recent first-attempt accuracy" />
          <p className="pp-muted pp-coverage">
            Based on {recent.items} item{recent.items === 1 ? "" : "s"} first answered in the last{" "}
            {recent.window_days} days.
          </p>
        </>
      ) : (
        <div className="pp-unavailable">
          <p className="pp-unavailable-title">{NOT_ENOUGH_DATA}</p>
          {recent?.reason && <p className="pp-muted">{recent.reason}</p>}
        </div>
      )}
    </section>
  );
}

/* -------------------------------------------------------------- activity */

function ActivitySection({ activity, period }) {
  const summary = activity?.summary || {};
  const total = isNum(summary.total) ? summary.total : 0;
  const phrase = PERIOD_PHRASES[period?.name] || "the selected period";
  const byType = countRows(summary.by_type, EVIDENCE_TYPE_LABELS);
  const maxType = Math.max(1, ...byType.map((row) => row.count));
  const buckets = timelineBuckets(activity);
  const showChart = buckets.length >= 2 && buckets.some((b) => b.total > 0);

  const tiles = [
    { label: "Answers & checks", value: summary.total },
    { label: "Active days", value: summary.active_days },
    { label: "Study sessions", value: summary.study_occasions },
    { label: "Counted toward mastery", value: summary.counts_toward_mastery },
  ].filter((tile) => isNum(tile.value));

  return (
    <section className="pp-card" aria-labelledby="pp-activity-title">
      <SectionHeading id="pp-activity-title" title="Learning activity" hint={`Your activity in ${phrase}.`} />
      {total === 0 ? (
        <p className="pp-empty">No quiz, flashcard or chat activity recorded in this period.</p>
      ) : (
        <>
          <dl className="pp-tiles">
            {tiles.map((tile) => (
              <div key={tile.label} className="pp-tile">
                <dd className="pp-tile-value">{tile.value}</dd>
                <dt className="pp-tile-label">{tile.label}</dt>
              </div>
            ))}
          </dl>

          {showChart && <ActivityChart buckets={buckets} granularity={activity.granularity} />}

          {byType.length > 0 && (
            <ul className="pp-bars" aria-label="Activity by type">
              {byType.map((row) => (
                <li key={row.key} className="pp-bar-row">
                  <span className="pp-bar-label">{row.label}</span>
                  <span className="pp-bar-track" aria-hidden="true">
                    <span className="pp-bar-fill" style={{ width: `${(row.count / maxType) * 100}%` }} />
                  </span>
                  <span className="pp-bar-count">{row.count}</span>
                </li>
              ))}
            </ul>
          )}

          {isNum(summary.not_mastery_evidence) && summary.not_mastery_evidence > 0 && (
            <p className="pp-muted pp-sources">
              {summary.not_mastery_evidence} recorded item
              {summary.not_mastery_evidence === 1 ? " does" : "s do"} not count toward mastery
              (for example skipped questions, difficulty signals or quick checks).
            </p>
          )}
        </>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- topics */

function TopicRow({ topic }) {
  const hasScore = topic.status === "ok" && isNum(topic.mastery);
  const conf = confidenceLabel(topic.confidence);
  const recent = topic.recent_performance;
  const recentOk = recent?.status === "ok" && isNum(recent.accuracy);
  const lastActive = formatDay(topic.last_activity);

  return (
    <li className="pp-topic">
      <div className="pp-topic-top">
        <TopicName topicId={topic.topic_id} name={topic.topic} />
        <div className="pp-badges">
          {hasScore && topic.level && <Badge tone="level">{humanize(topic.level)}</Badge>}
          <TrendBadge trend={topic.trend} />
        </div>
      </div>

      {hasScore ? (
        <div className="pp-topic-score">
          <MeterBar value={topic.mastery} label={`${topic.topic} mastery`} />
          <span className="pp-topic-score-value">{formatPercent(topic.mastery)}</span>
        </div>
      ) : (
        <p className="pp-muted pp-topic-nodata">{NOT_ENOUGH_DATA}</p>
      )}

      {(recentOk || lastActive || conf) && (
        <p className="pp-topic-meta">
          {recentOk && <span>Recent accuracy {formatPercent(recent.accuracy)}</span>}
          {lastActive && <span>Last practised {lastActive}</span>}
          {conf && hasScore && <span>{conf}</span>}
        </p>
      )}
    </li>
  );
}

function TopicsSection({ topics }) {
  const [showAll, setShowAll] = useState(false);
  const collapsible = topics.length > TOPICS_COLLAPSED;
  const visible = collapsible && !showAll ? topics.slice(0, TOPICS_COLLAPSED) : topics;

  return (
    <section className="pp-card" aria-labelledby="pp-topics-title">
      <SectionHeading
        id="pp-topics-title"
        title="Topic mastery"
        hint="Select a topic to open it."
      />
      {topics.length === 0 ? (
        <p className="pp-empty">
          No topics yet. Topics appear here once you answer quiz or flashcard questions.
        </p>
      ) : (
        <>
          <ul className="pp-topic-list">
            {visible.map((topic, index) => (
              <TopicRow key={topic.topic_id || `${topic.topic}-${index}`} topic={topic} />
            ))}
          </ul>
          {collapsible && (
            <button
              type="button"
              className="pp-btn pp-btn-block"
              aria-expanded={showAll}
              onClick={() => setShowAll((value) => !value)}
            >
              {showAll ? "Show fewer topics" : `Show all ${topics.length} topics`}
            </button>
          )}
        </>
      )}
    </section>
  );
}

function FocusList({ title, hint, items, emptyText, icon }) {
  return (
    <section className="pp-card" aria-label={title}>
      <SectionHeading icon={icon} title={title} hint={hint} />
      {items.length === 0 ? (
        <p className="pp-empty">{emptyText}</p>
      ) : (
        <ul className="pp-focus-list">
          {items.map((item, index) => {
            const hasScore = isNum(item.mastery);
            return (
              <li key={item.topic_id || `${item.topic}-${index}`} className="pp-focus-item">
                <div className="pp-focus-top">
                  <TopicName topicId={item.topic_id} name={item.topic} />
                  {hasScore && <span className="pp-focus-score">{formatPercent(item.mastery)}</span>}
                </div>
                <div className="pp-badges">
                  {hasScore && item.level && <Badge tone="level">{humanize(item.level)}</Badge>}
                  <TrendBadge trend={item.trend} />
                </div>
                <Reasons reasons={item.reasons} />
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/* --------------------------------------------------------- recommendations */

function RecommendationsSection({ recommendations }) {
  return (
    <section className="pp-card" aria-labelledby="pp-recs-title">
      <SectionHeading
        id="pp-recs-title"
        title="Recommendations"
        hint="Based on your own results."
      />
      {recommendations.length === 0 ? (
        <p className="pp-empty">
          No recommendations right now. They appear once there is enough activity to base them on.
        </p>
      ) : (
        <ul className="pp-rec-list">
          {recommendations.map((rec, index) => {
            const conf = confidenceLabel(rec.confidence);
            return (
              <li key={`${rec.type}-${rec.topic_id || rec.topic}-${index}`} className="pp-rec">
                <div className="pp-rec-top">
                  <TopicName topicId={rec.topic_id} name={rec.topic} />
                  <div className="pp-badges">
                    <Badge tone={rec.priority === "high" ? "strong" : "neutral"}>
                      {RECOMMENDATION_LABELS[rec.type] || humanize(rec.type)}
                    </Badge>
                    {rec.priority && <Badge>{humanize(rec.priority)} priority</Badge>}
                    {conf && <Badge>{conf}</Badge>}
                  </div>
                </div>
                {Array.isArray(rec.suggested_actions) && rec.suggested_actions.length > 0 && (
                  <ul className="pp-actions">
                    {rec.suggested_actions.map((action, i) => (
                      <li key={i}>{action}</li>
                    ))}
                  </ul>
                )}
                <Reasons reasons={rec.reasons} summary="Why this is suggested" />
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/* ------------------------------------------------------------- dashboard */

const asArray = (value) => (Array.isArray(value) ? value : []);

function Dashboard({ data }) {
  const overall = data.overall || { status: "insufficient_data" };
  const topics = asArray(data.topics);
  const totalActivity = data.activity?.summary?.total;
  const hasAnything = (overall.topics ?? topics.length) > 0 || (isNum(totalActivity) && totalActivity > 0);

  if (!hasAnything) return <EmptyState />;

  const noTopics = (overall.topics ?? topics.length) === 0;
  const updated = formatDateTime(data.generated_at);

  return (
    <div className="pp-dashboard">
      <div className="pp-grid-top">
        <OverallCard
          overall={overall}
          change={data.change_over_period}
          period={data.period}
          requirements={data.requirements}
        />
        <RecentCard recent={data.recent_performance} />
      </div>

      <ActivitySection activity={data.activity} period={data.period} />

      <TopicsSection topics={topics} />

      <div className="pp-grid-two">
        <FocusList
          icon={TriangleAlert}
          title="Needs attention"
          hint="Low mastery or a declining trend."
          items={asArray(data.attention)}
          emptyText={
            noTopics
              ? "Nothing to show until you have some topic activity."
              : "No topics need attention right now."
          }
        />
        <FocusList
          icon={TrendingUp}
          title="Improved"
          hint="Trending upward in this period."
          items={asArray(data.improved)}
          emptyText={
            noTopics
              ? "Nothing to show until you have some topic activity."
              : "No topics have clearly improved in this period yet."
          }
        />
      </div>

      <RecommendationsSection recommendations={asArray(data.recommendations)} />

      {updated && <p className="pp-updated">Updated {updated}</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ page */

function ProgressPage() {
  const [period, setPeriod] = useState(DEFAULT_PROGRESS_PERIOD);
  const [reloadKey, setReloadKey] = useState(0);
  // The latest settled request, tagged with the request it answers. While the
  // tag does not match the current period the page is loading, so data from a
  // previous period can never be shown as the new period's result.
  const [result, setResult] = useState(null);

  const requestKey = `${period}#${reloadKey}`;

  useEffect(() => {
    const controller = new AbortController();
    getProgressDashboard(period, { signal: controller.signal })
      .then((data) => setResult({ key: requestKey, data, error: null }))
      .catch((error) => {
        if (controller.signal.aborted || error?.code === "ERR_CANCELED") return;
        console.error("Failed to load progress dashboard:", error?.message);
        setResult({ key: requestKey, data: null, error });
      });
    return () => controller.abort();
  }, [period, requestKey]);

  const loading = !result || result.key !== requestKey;

  return (
    <div className="pp-page">
      <div className="pp-shell">
        <header className="pp-header">
          <div className="pp-header-text">
            <Link to="/chat" className="pp-back-link">
              <ArrowLeft size={16} aria-hidden="true" />
              Back to chat
            </Link>
            <h1 className="pp-title">
              <ChartNoAxesCombined size={26} aria-hidden="true" />
              Learning Progress
            </h1>
            <p className="pp-subtitle">Your mastery, recent activity and what to revisit next.</p>
          </div>

          <PeriodFilter value={period} onChange={setPeriod} />
        </header>

        <main className="pp-main" aria-busy={loading}>
          {loading ? (
            <LoadingState />
          ) : result.error ? (
            <ErrorState error={result.error} onRetry={() => setReloadKey((key) => key + 1)} />
          ) : (
            <Dashboard data={result.data} />
          )}
        </main>
      </div>
    </div>
  );
}

export default ProgressPage;
