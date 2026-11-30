import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const apiMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }));
const authState = vi.hoisted(() => ({ isAuthenticated: true, loading: false }));

vi.mock("../src/services/api", () => ({ default: apiMock }));
vi.mock("../src/hooks/useAuth", () => {
  const useAuth = () => ({
    isAuthenticated: authState.isAuthenticated,
    loading: authState.loading,
    currentUser: { id: 7, name: "Tester", email: "t@example.com" },
    logout: vi.fn(),
  });
  return { default: useAuth, useAuth };
});

import App from "../src/App";
import Sidebar from "../src/components/Sidebar";
import ProgressPage from "../src/pages/ProgressPage";

const topic = (over = {}) => ({
  topic_id: "t1",
  topic: "Photosynthesis",
  status: "ok",
  mastery: 72.4,
  level: "proficient",
  confidence: { level: "medium", basis: "x" },
  sufficiency: "sufficient",
  trend: { direction: "improving", basis: "mastery", delta: 8.1, from: 64.3, to: 72.4, reason: "r" },
  recent_performance: { window_days: 14, items: 6, accuracy: 80, status: "ok", reason: null },
  last_activity: "2026-11-27T10:00:00.123456",
  ...over,
});

const dashboard = (over = {}) => ({
  scope: { type: "overall", chat_id: null, document: null },
  period: { name: "30d", from: "2026-10-29T00:00:00", to: "2026-11-28T00:00:00" },
  generated_at: "2026-11-28T08:00:00",
  overall: {
    status: "ok", mastery: 68.5, level: "proficient", assessed_topics_average: 68.5,
    topics: 2, topics_with_mastery: 2, coverage: 100, by_level: { proficient: 2 },
    by_confidence: { medium: 2 }, reason: null,
  },
  change_over_period: { from: 60, to: 68.5, delta: 8.5, reason: null },
  recent_performance: { window_days: 14, items: 6, accuracy: 80, status: "ok", reason: null },
  long_term: { mastery: 68.5, level: "proficient", status: "ok", basis: "engine" },
  topics: [topic(), topic({ topic_id: "t2", topic: "Cell Division", status: "insufficient_data", mastery: null, level: null, confidence: { level: "none", basis: "" }, trend: { direction: "insufficient_data", basis: "none", delta: null }, recent_performance: { status: "insufficient_data", accuracy: null, reason: "Needs more." }, last_activity: null })],
  attention: [{ topic_id: "t3", topic: "Mitosis", mastery: 41, level: "developing", confidence: { level: "low" }, trend: { direction: "declining" }, reasons: ["Mastery is 41 (developing), below 60."] }],
  improved: [topic({ reasons: ["Mastery went from 64.3 to 72.4."] })],
  activity: { granularity: "day", summary: { total: 24, by_source: { quiz: 20, flashcard: 4 }, by_type: { quiz_answer: 20, flashcard_recall: 4 }, by_outcome: {}, counts_toward_mastery: 22, not_mastery_evidence: 2, distinct_sessions: 5, active_days: 4, study_occasions: 6 } },
  recommendations: [{ type: "needs_revision", topic_id: "t3", topic: "Mitosis", priority: "high", confidence: "low", reasons: ["Below proficient."], suggested_actions: ["Revise this topic."], evidence: {} }],
  adaptation: { pending_suggestions: 0, topic_preferences: 0 },
  requirements: { min_distinct_items: 4, min_study_occasions: 3, min_delayed_items: 2, retention_gap_hours: 24 },
  ...over,
});

const insufficient = () =>
  dashboard({
    overall: { status: "insufficient_data", mastery: null, level: null, assessed_topics_average: null, topics: 1, topics_with_mastery: 0, coverage: 0, by_level: {}, by_confidence: {}, reason: "No topic has enough evidence for a mastery score yet." },
    change_over_period: { from: null, to: null, delta: null, reason: "Needs an overall mastery figure at both the start of the period and now." },
    recent_performance: { window_days: 14, items: 2, accuracy: null, status: "insufficient_data", reason: "Needs at least 4 distinct items answered in the last 14 days (has 2)." },
    long_term: { mastery: null, level: null, status: "insufficient_data", basis: "" },
    topics: [topic({ status: "insufficient_data", mastery: null, level: null })],
    attention: [], improved: [], recommendations: [],
  });

const renderPage = () => render(<MemoryRouter><ProgressPage /></MemoryRouter>);

beforeEach(() => {
  apiMock.get.mockReset();
  authState.isAuthenticated = true;
  authState.loading = false;
});

describe("ProgressPage data", () => {
  it("shows a loading state, then the dashboard from the API", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.queryByText("68.5%")).not.toBeInTheDocument();

    expect(await screen.findByText("68.5%")).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledWith("/learning/progress/dashboard", expect.objectContaining({ params: { period: "30d" } }));
    const topics = screen.getByRole("region", { name: "Topic mastery" });
    expect(within(topics).getByText("Photosynthesis")).toHaveAttribute("href", "/progress/topics/t1");
    expect(within(topics).getByText("Cell Division")).toBeInTheDocument();
    const attention = screen.getByRole("region", { name: "Needs attention" });
    expect(within(attention).getByText("Mitosis")).toBeInTheDocument();
    const improved = screen.getByRole("region", { name: "Improved" });
    expect(within(improved).getByText("Photosynthesis")).toBeInTheDocument();
    expect(screen.getByText("Revise this topic.")).toBeInTheDocument();
    expect(screen.getByText("+8.5 points")).toBeInTheDocument();
  });

  it("keeps recent performance separate from overall mastery", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const recent = (await screen.findByRole("region", { name: "Recent performance" }));
    expect(within(recent).getByText("80%")).toBeInTheDocument();
    const overall = screen.getByRole("region", { name: "Overall mastery" });
    expect(within(overall).queryByText("80%")).not.toBeInTheDocument();
  });

  it("never shows missing mastery as 0%", async () => {
    apiMock.get.mockResolvedValue({ data: insufficient() });
    const { container } = renderPage();
    await screen.findAllByText("Not enough learning data yet");
    expect(container.textContent).not.toMatch(/\b0%/);
    expect(container.querySelector('[role="progressbar"]')).toBeNull();
    expect(screen.getByText(/at least 4 different questions/)).toBeInTheDocument();
  });

  it("shows only a labelled average for partial overall data", async () => {
    apiMock.get.mockResolvedValue({
      data: dashboard({
        overall: { status: "partial", mastery: null, level: null, assessed_topics_average: 55, topics: 4, topics_with_mastery: 1, coverage: 25, by_level: { developing: 1 }, by_confidence: {}, reason: "Only 1 of 4 topics have enough evidence." },
      }),
    });
    renderPage();
    const overall = await screen.findByRole("region", { name: "Overall mastery" });
    expect(within(overall).getByText("Not enough learning data yet")).toBeInTheDocument();
    expect(within(overall).getByText(/not an overall score/)).toBeInTheDocument();
    expect(within(overall).queryByRole("progressbar")).toBeNull();
  });

  it("shows an empty state when there is no activity at all", async () => {
    apiMock.get.mockResolvedValue({
      data: dashboard({
        overall: { status: "insufficient_data", mastery: null, topics: 0, topics_with_mastery: 0, coverage: 0, by_level: {}, by_confidence: {} },
        topics: [], attention: [], improved: [], recommendations: [],
        activity: { granularity: "day", summary: { total: 0 } },
      }),
    });
    renderPage();
    expect(await screen.findByText("No learning activity yet")).toBeInTheDocument();
  });

  it("tolerates missing optional fields", async () => {
    apiMock.get.mockResolvedValue({ data: { overall: { status: "ok", mastery: 50, topics: 1 }, topics: [{ topic: "Solo", status: "ok", mastery: 50 }] } });
    renderPage();
    expect(await screen.findByText("Solo")).toBeInTheDocument();
    expect(screen.getByText("No recommendations right now.", { exact: false })).toBeInTheDocument();
  });
});

describe("ProgressPage period filter", () => {
  it("refetches for the new period and hides the old period's data meanwhile", async () => {
    let resolveSecond;
    apiMock.get
      .mockResolvedValueOnce({ data: dashboard() })
      .mockImplementationOnce(() => new Promise((r) => { resolveSecond = r; }));
    renderPage();
    await screen.findByText("68.5%");

    fireEvent.click(screen.getByRole("button", { name: "7 days" }));

    expect(screen.queryByText("68.5%")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenLastCalledWith("/learning/progress/dashboard", expect.objectContaining({ params: { period: "7d" } }));

    resolveSecond({ data: dashboard({ overall: { ...dashboard().overall, mastery: 71 }, period: { name: "7d" } }) });
    expect(await screen.findByText("71%")).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledTimes(2);
  });

  it("ignores a slow response for a period that is no longer selected", async () => {
    let resolveFirst;
    apiMock.get
      .mockImplementationOnce(() => new Promise((r) => { resolveFirst = r; }))
      .mockResolvedValueOnce({ data: dashboard({ overall: { ...dashboard().overall, mastery: 90 } }) });
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "90 days" }));
    expect(await screen.findByText("90%")).toBeInTheDocument();
    resolveFirst({ data: dashboard() });
    await Promise.resolve();
    expect(screen.queryByText("68.5%")).not.toBeInTheDocument();
  });
});

describe("ProgressPage errors", () => {
  it("shows a friendly message without technical detail and retries", async () => {
    apiMock.get
      .mockRejectedValueOnce({ message: "Request failed with status code 500", response: { status: 500, data: { detail: "Traceback: secret" } } })
      .mockResolvedValueOnce({ data: dashboard() });
    const { container } = renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn't load your progress");
    expect(container.textContent).not.toMatch(/Traceback|status code/);

    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByText("68.5%")).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledTimes(2);
  });
});

describe("Progress navigation", () => {
  it("the sidebar has a Progress link to /progress next to the existing items", () => {
    render(
      <MemoryRouter>
        <Sidebar currentUser={{ name: "T" }} conversations={[]} />
      </MemoryRouter>
    );
    expect(screen.getByRole("link", { name: /Progress/ })).toHaveAttribute("href", "/progress");
    expect(screen.getByRole("link", { name: /AI Quiz/ })).toHaveAttribute("href", "/quiz");
    expect(screen.getByRole("link", { name: /Flashcards/ })).toHaveAttribute("href", "/flashcards");
  });

  it("/progress opens directly for a signed-in user", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    render(<MemoryRouter initialEntries={["/progress"]}><App /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Learning Progress" })).toBeInTheDocument();
  });

  it("/progress sends a signed-out user away without calling the API", () => {
    authState.isAuthenticated = false;
    render(<MemoryRouter initialEntries={["/progress"]}><App /></MemoryRouter>);
    expect(screen.queryByRole("heading", { name: "Learning Progress" })).not.toBeInTheDocument();
    expect(apiMock.get).not.toHaveBeenCalled();
  });

  it("topic links land on the placeholder, not the catch-all redirect", () => {
    render(<MemoryRouter initialEntries={["/progress/topics/t1"]}><App /></MemoryRouter>);
    expect(screen.getByText("Topic details are coming soon")).toBeInTheDocument();
  });
});

const withTimeline = () =>
  dashboard({
    activity: {
      granularity: "week",
      summary: { total: 9, by_source: {}, by_type: { quiz_answer: 7, adaptive_check: 2 }, by_outcome: {}, counts_toward_mastery: 7, not_mastery_evidence: 2, distinct_sessions: 3, active_days: 3, study_occasions: 3 },
      timeline: [
        { from: "2026-11-01T00:00:00", to: "2026-11-08T00:00:00", total: 2, by_type: {}, counts_toward_mastery: 2 },
        { from: "2026-11-08T00:00:00", to: "2026-11-15T00:00:00", total: 0, by_type: {}, counts_toward_mastery: 0 },
        { from: "2026-11-15T00:00:00", to: "2026-11-22T00:00:00", total: 7, by_type: {}, counts_toward_mastery: 5 },
      ],
    },
  });

describe("Progress dashboard refinement", () => {
  it("period filter is a labelled group of buttons with the current period pressed", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    await screen.findByText("68.5%");
    const group = screen.getByRole("group", { name: "Period" });
    const buttons = within(group).getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(["7 days", "30 days", "90 days", "All time"]);
    expect(within(group).getByRole("button", { name: "30 days" })).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(within(group).getByRole("button", { name: "All time" }));
    expect(apiMock.get).toHaveBeenLastCalledWith("/learning/progress/dashboard", expect.objectContaining({ params: { period: "all" } }));
    expect(within(screen.getByRole("group", { name: "Period" })).getByRole("button", { name: "All time" })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the overall mastery as a ring with the real value", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const overall = await screen.findByRole("region", { name: "Overall mastery" });
    const ring = within(overall).getByRole("progressbar", { name: "Overall mastery" });
    expect(ring).toHaveAttribute("aria-valuenow", "68.5");
    expect(within(ring).getByText("68.5%")).toBeInTheDocument();
  });

  it("draws the activity chart only from the backend timeline", async () => {
    apiMock.get.mockResolvedValue({ data: withTimeline() });
    renderPage();
    const chart = await screen.findByRole("group", { name: "Activity per week" });
    const bars = within(chart).getAllByRole("button");
    expect(bars).toHaveLength(3);
    expect(bars[0]).toHaveAccessibleName(/: 2 items$/);
    expect(bars[1]).toHaveAccessibleName(/: 0 items$/);
    expect(bars[2]).toHaveAccessibleName(/: 7 items$/);
    // heights are relative to the busiest real bucket (7)
    expect(bars[2].firstChild.style.height).toBe("100%");
    expect(bars[0].firstChild.style.height).toBe(`${(2 / 7) * 100}%`);
    expect(bars[1].firstChild.style.height).toBe("0%");
  });

  it("chart bars reveal their numbers on focus and move with the arrow keys", async () => {
    apiMock.get.mockResolvedValue({ data: withTimeline() });
    renderPage();
    const chart = await screen.findByRole("group", { name: "Activity per week" });
    const bars = within(chart).getAllByRole("button");
    expect(bars[2]).toHaveAttribute("tabindex", "0"); // one tab stop, starting at the latest bucket
    expect(bars[0]).toHaveAttribute("tabindex", "-1");
    fireEvent.focus(bars[2]);
    expect(screen.getByText(/7 items, 5 counted toward mastery/)).toBeInTheDocument();
    fireEvent.keyDown(bars[2], { key: "ArrowLeft" });
    expect(screen.getByText(/0 items, 0 counted toward mastery/)).toBeInTheDocument();
    fireEvent.keyDown(bars[1], { key: "Home" });
    expect(screen.getByText(/2 items, 2 counted toward mastery/)).toBeInTheDocument();
  });

  it("no timeline from the backend means no chart (summary tiles only, nothing invented)", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const activity = await screen.findByRole("region", { name: "Learning activity" });
    expect(within(activity).queryByRole("group", { name: /Activity per/ })).toBeNull();
    expect(within(activity).getByText("24")).toBeInTheDocument();
    expect(within(activity).getByText("Active days")).toBeInTheDocument();
  });

  it("a timeline of only empty buckets draws no chart", async () => {
    const data = withTimeline();
    data.activity.timeline = data.activity.timeline.map((b) => ({ ...b, total: 0 }));
    apiMock.get.mockResolvedValue({ data });
    renderPage();
    const activity = await screen.findByRole("region", { name: "Learning activity" });
    expect(within(activity).queryByRole("group", { name: /Activity per/ })).toBeNull();
  });

  it("quick checks are labelled as not part of mastery and kept apart from mastery evidence", async () => {
    apiMock.get.mockResolvedValue({ data: withTimeline() });
    renderPage();
    const activity = await screen.findByRole("region", { name: "Learning activity" });
    expect(within(activity).getByText(/Quick checks after explanations \(not part of mastery\)/)).toBeInTheDocument();
    expect(within(activity).getByText(/2 recorded items do not count toward mastery/)).toBeInTheDocument();
    // the overall mastery card never mentions or includes them
    const overall = screen.getByRole("region", { name: "Overall mastery" });
    expect(overall.textContent).not.toMatch(/check/i);
  });

  it("the whole topic row is one link to the topic route (name is the link)", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const topics = await screen.findByRole("region", { name: "Topic mastery" });
    const links = within(topics).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/progress/topics/t1", "/progress/topics/t2"]);
    expect(links[0]).toHaveClass("pp-topic-link");
  });

  it("long topic lists start short and expand on demand", async () => {
    const many = Array.from({ length: 9 }, (_, i) => topic({ topic_id: `x${i}`, topic: `Topic ${i}` }));
    apiMock.get.mockResolvedValue({ data: dashboard({ topics: many }) });
    renderPage();
    const topics = await screen.findByRole("region", { name: "Topic mastery" });
    expect(within(topics).getAllByRole("link")).toHaveLength(6);
    const toggle = within(topics).getByRole("button", { name: "Show all 9 topics" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(within(topics).getAllByRole("link")).toHaveLength(9);
    fireEvent.click(within(topics).getByRole("button", { name: "Show fewer topics" }));
    expect(within(topics).getAllByRole("link")).toHaveLength(6);
  });

  it("short topic lists have no expand control", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const topics = await screen.findByRole("region", { name: "Topic mastery" });
    expect(within(topics).queryByRole("button")).toBeNull();
  });

  it("reasons are available under a disclosure instead of always on screen", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard() });
    renderPage();
    const attention = await screen.findByRole("region", { name: "Needs attention" });
    const summary = within(attention).getByText("Why?");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    expect(within(attention).getByText("Mastery is 41 (developing), below 60.")).toBeInTheDocument(); // still in the page for readers
  });

  it("does not claim that any adaptation caused a change", async () => {
    apiMock.get.mockResolvedValue({ data: dashboard({ adaptation: { pending_suggestions: 2, topic_preferences: 1 } }) });
    const { container } = renderPage();
    await screen.findByText("68.5%");
    expect(container.textContent).not.toMatch(/adapt|because of|caused|thanks to/i);
  });
});
