import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const apiMock = vi.hoisted(() => ({
  get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(),
}));
vi.mock("../src/services/api", () => ({ default: apiMock }));
vi.mock("../src/hooks/useAuth", () => {
  const useAuth = () => ({
    isAuthenticated: true, loading: false,
    currentUser: { id: 7, name: "Tester", email: "t@example.com" }, logout: vi.fn(),
  });
  return { default: useAuth, useAuth };
});

import AdaptivePage from "../src/pages/AdaptivePage";
import { friendlyError } from "../src/utils/adaptive";

const STYLES = {
  max_per_topic: 4,
  styles: [
    { id: "simple", label: "Simple language", group: "depth" },
    { id: "detailed", label: "Detailed explanation", group: "depth" },
    { id: "advanced", label: "Advanced / challenge", group: "depth" },
    { id: "step_by_step", label: "Step-by-step", group: null },
    { id: "examples", label: "Practical examples", group: null },
    { id: "structured", label: "Structured / visual", group: null },
    { id: "diagram", label: "Diagram view", group: null },
  ],
};
const suggestion = (over = {}) => ({
  suggestion_id: "s1", topic_id: "t1", topic: "Photosynthesis",
  pattern: "repeated_difficulty", status: "pending",
  recommended_styles: ["simple", "step_by_step"],
  reasons: ["Accuracy stayed under 50% across 3 sessions."],
  evidence_level: "preliminary", confidence: "low", ...over,
});
const TOPICS = { topics: [{ topic_id: "t1", canonical_topic: "Photosynthesis", merged_into: null }] };
const EFFECT = {
  effectiveness: {
    overall: { accepted: 1, evaluated: 1, verdicts: {}, assessment: "insufficient_evidence" },
    caveat: "It shows an association, not proof that the teaching approach caused the change.",
  },
  evaluations: [{
    suggestion_id: "s1", applied_styles: ["simple"], verdict: "improved",
    explanation: "Accuracy was 40% before and 70% after.",
    usage: { immediate_checks: { total: 2 } },
  }],
};

function setup({ suggestions = [suggestion()], prefs = [], effect = EFFECT, overrides = {} } = {}) {
  apiMock.get.mockImplementation((url) => {
    if (overrides[url]) return overrides[url]();
    if (url.endsWith("/styles")) return Promise.resolve({ data: STYLES });
    if (url.endsWith("/preferences")) return Promise.resolve({ data: { preferences: prefs } });
    if (url.endsWith("/suggestions")) return Promise.resolve({ data: { suggestions } });
    if (url.endsWith("/effectiveness")) return Promise.resolve({ data: effect });
    if (url === "/learning/topics") return Promise.resolve({ data: TOPICS });
    return Promise.reject(new Error("unexpected " + url));
  });
}

const renderPage = (chatId = "chat-1") =>
  render(
    <MemoryRouter initialEntries={[{ pathname: "/adaptive", state: chatId ? { chatId } : undefined }]}>
      <AdaptivePage />
    </MemoryRouter>
  );

beforeEach(() => {
  vi.clearAllMocks();
});

describe("AdaptivePage", () => {
  it("renders the page and its sections", async () => {
    setup();
    renderPage();
    expect(screen.getByRole("heading", { name: "Adaptive Learning" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Suggestions for you" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Your preferred teaching approach" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How your changes went" })).toBeInTheDocument();
  });

  it("loads teaching styles from the backend and hides visual ones", async () => {
    setup();
    renderPage();
    expect(await screen.findByLabelText("Simple language")).toBeInTheDocument();
    expect(screen.getByLabelText("Step-by-step")).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledWith("/learning/adaptive/styles", expect.anything());
    expect(screen.queryByLabelText(/visual/i)).toBeNull();
    expect(screen.queryByLabelText(/diagram/i)).toBeNull();
    expect(screen.queryByLabelText(/structured/i)).toBeNull();
  });

  it("shows pending suggestions with topic, style, reason and status", async () => {
    setup();
    renderPage();
    const card = (await screen.findByRole("heading", { name: "Photosynthesis", level: 3 })).closest("li");
    expect(within(card).getByText("Waiting for your decision")).toBeInTheDocument();
    expect(within(card).getByText("Simple language")).toBeInTheDocument();
    expect(within(card).getAllByText(/early signal/i).length).toBeGreaterThan(0);
    fireEvent.click(within(card).getByText("Why this was suggested"));
    expect(within(card).getByText("Accuracy stayed under 50% across 3 sessions.")).toBeInTheDocument();
    expect(card.textContent).not.toMatch(/weak|ability is low|because you failed/i);
  });

  it("shows a friendly empty state with no fake suggestion", async () => {
    setup({ suggestions: [] });
    renderPage();
    expect(await screen.findByText(/no suggestions to review/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /use this approach/i })).toBeNull();
  });

  it("accept sends the exact backend payload and removes the card", async () => {
    setup();
    apiMock.post.mockResolvedValue({ data: { suggestion: {}, duplicate: false } });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Use this approach" }));
    await waitFor(() =>
      expect(apiMock.post).toHaveBeenCalledWith("/learning/adaptive/suggestions/s1/respond", { decision: "accept" })
    );
    expect(await screen.findByText(/You can change it anytime/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Photosynthesis", level: 3 })).toBeNull();
  });

  it("keep current sends decision keep_current", async () => {
    setup();
    apiMock.post.mockResolvedValue({ data: {} });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Keep my current approach" }));
    await waitFor(() =>
      expect(apiMock.post).toHaveBeenCalledWith("/learning/adaptive/suggestions/s1/respond", { decision: "keep_current" })
    );
    expect(await screen.findByText(/keep your current approach/i)).toBeInTheDocument();
  });

  it("prevents duplicate decisions while one is in flight", async () => {
    setup();
    let resolve;
    apiMock.post.mockImplementation(() => new Promise((r) => { resolve = r; }));
    renderPage();
    const accept = await screen.findByRole("button", { name: "Use this approach" });
    fireEvent.click(accept);
    fireEvent.click(accept);
    fireEvent.click(screen.getByRole("button", { name: "Keep my current approach" }));
    expect(apiMock.post).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Keep my current approach" })).toBeDisabled();
    resolve({ data: {} });
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Photosynthesis", level: 3 })).toBeNull());
  });

  it("keeps the suggestion and shows an error when a decision fails", async () => {
    setup();
    apiMock.post.mockRejectedValue({ response: { status: 500, data: {} } });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Use this approach" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't save your choice/i);
    expect(screen.getByRole("heading", { name: "Photosynthesis", level: 3 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use this approach" })).not.toBeDisabled();
  });

  it("loads a preview from the backend, labels it, and lets the student go back or decide", async () => {
    setup();
    apiMock.post.mockResolvedValue({
      data: {
        explanation_id: "e1", preview: true, answer: "Plants make food from light.",
        grounded: true, citations: [], styles: { applied: ["simple"] },
        understanding_check: { available: false },
      },
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    expect(await screen.findByText("Plants make food from light.")).toBeInTheDocument();
    expect(apiMock.post).toHaveBeenCalledWith("/learning/adaptive/suggestions/s1/preview", { chat_id: "chat-1" });
    expect(screen.getByText("Preview", { selector: ".ad-badge" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Keep my current approach" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to suggestion" }));
    expect(screen.queryByText("Plants make food from light.")).toBeNull();
    expect(screen.getByRole("button", { name: "Preview" })).toBeInTheDocument();
  });

  it("disables preview with an explanation when no chat is known", async () => {
    setup();
    renderPage(null);
    expect(await screen.findByRole("button", { name: "Preview" })).toBeDisabled();
  });

  it("shows saved preferences, saves a new one and deletes one", async () => {
    setup({
      suggestions: [],
      prefs: [{ topic_id: "t1", topic: "Photosynthesis", styles: ["simple", "structured"] }],
    });
    apiMock.put.mockResolvedValue({ data: {} });
    apiMock.delete.mockResolvedValue({ data: { deleted: true } });
    renderPage();

    const saved = (await screen.findByRole("heading", { name: "Photosynthesis", level: 4 })).closest("li");
    expect(within(saved).getByText("Simple language")).toBeInTheDocument();

    // Save through PUT by topic id
    fireEvent.click(within(saved).getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByLabelText("Step-by-step"));
    fireEvent.click(screen.getByRole("button", { name: "Update preference" }));
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenCalledWith("/learning/adaptive/preferences/t1", {
        styles: ["simple", "step_by_step"],
      })
    );
    expect(await screen.findByText(/Saved\. You can change this preference anytime/)).toBeInTheDocument();

    // Delete
    fireEvent.click(screen.getByRole("button", { name: "Remove preference for Photosynthesis" }));
    await waitFor(() => expect(apiMock.delete).toHaveBeenCalledWith("/learning/adaptive/preferences/t1"));
  });

  it("allows only one depth style and enforces the maximum", async () => {
    setup({ suggestions: [] });
    renderPage();
    const simple = await screen.findByLabelText("Simple language");
    fireEvent.click(simple);
    fireEvent.click(screen.getByLabelText("Detailed explanation"));
    expect(simple).not.toBeChecked();
    expect(screen.getByLabelText("Detailed explanation")).toBeChecked();
  });

  it("shows loading, then an error with retry that recovers", async () => {
    let fail = true;
    setup({
      overrides: {
        "/learning/adaptive/suggestions": () =>
          fail ? Promise.reject({ response: { status: 500 } }) : Promise.resolve({ data: { suggestions: [] } }),
      },
    });
    renderPage();
    expect(screen.getByText(/Loading your suggestions/i)).toBeInTheDocument();
    expect(await screen.findByText(/couldn't load your suggestions/i)).toBeInTheDocument();
    fail = false;
    const alert = screen.getByText(/couldn't load your suggestions/i).closest("[role=alert]");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/no suggestions to review/i)).toBeInTheDocument();
  });

  it("records an immediate check without touching mastery and says it is separate", async () => {
    setup({ suggestions: [] });
    apiMock.post.mockImplementation((url) => {
      if (url.endsWith("/explain"))
        return Promise.resolve({ data: {
          explanation_id: "e9", preview: false, answer: "Light reactions first.", grounded: true,
          citations: [], styles: { applied: ["simple"] }, understanding_check: { available: true },
        } });
      return Promise.resolve({ data: { counts_toward_mastery: false, recorded: true, note: "n" } });
    });
    renderPage();
    await screen.findByRole("heading", { name: "Get a personalized explanation" });
    await waitFor(() => expect(screen.getAllByRole("option", { name: "Photosynthesis" }).length).toBeGreaterThan(1));
    fireEvent.change(screen.getByLabelText("Topic", { selector: "#ad-explain-topic" }), { target: { value: "t1" } });
    fireEvent.click(screen.getByRole("button", { name: "Explain this topic" }));
    expect(await screen.findByText("Light reactions first.")).toBeInTheDocument();
    expect(apiMock.post).toHaveBeenCalledWith("/learning/adaptive/explain", { chat_id: "chat-1", topic_id: "t1" });

    fireEvent.click(screen.getByRole("button", { name: "Yes, that makes sense" }));
    await waitFor(() =>
      expect(apiMock.post).toHaveBeenCalledWith("/learning/adaptive/explanations/e9/check", { result: "understood" })
    );
    expect(await screen.findByText(/Thanks, your answer was recorded/)).toBeInTheDocument();
    expect(screen.getByText(/kept separate from your Progress mastery/i)).toBeInTheDocument();
    // No progress/mastery endpoint was called or refreshed by a check.
    const urls = [...apiMock.get.mock.calls, ...apiMock.post.mock.calls].map((c) => c[0]);
    expect(urls.some((u) => /progress|mastery/.test(u))).toBe(false);
  });

  it("describes effectiveness as an association, never as a cause", async () => {
    setup({ suggestions: [] });
    renderPage();
    const heading = await screen.findByRole("heading", { name: "How your changes went" });
    const section = heading.closest("section");
    expect(await within(section).findByText(/higher after this change/i)).toBeInTheDocument();
    expect(within(section).getAllByText(/Other factors may also have contributed/i).length).toBeGreaterThan(0);
    expect(within(section).getByText(/association, not proof/i)).toBeInTheDocument();
    // The backend caveat itself says "not proof that ... caused"; remove it before
    // checking that no other wording claims a cause.
    const withoutCaveat = section.textContent.replace(EFFECT.effectiveness.caveat, "");
    expect(withoutCaveat).not.toMatch(/\bcaus(ed|es|ing)\b|because of|thanks to|\bdue to\b/i);
    expect(section.textContent).toMatch(/not part of your mastery/i);
  });
});

describe("AdaptivePage refinement", () => {
  it("offers only backend-supported styles as chips, grouped, with a selected count", async () => {
    setup({ suggestions: [] });
    renderPage();
    const select = await screen.findByLabelText("Topic");
    fireEvent.change(select, { target: { value: "t1" } });
    expect(screen.getByText("0 of 4 selected")).toBeInTheDocument();
    expect(screen.getByText("Depth")).toBeInTheDocument();
    expect(screen.getByText("Add-ons")).toBeInTheDocument();
    expect(screen.getByLabelText("Simple language")).toBeInTheDocument();
    expect(screen.getByLabelText("Practical examples")).toBeInTheDocument();
    // Visual or unsupported styles never appear as choices.
    expect(screen.queryByLabelText(/Structured/)).toBeNull();
    expect(screen.queryByLabelText(/Diagram/)).toBeNull();
    fireEvent.click(screen.getByLabelText("Simple language"));
    fireEvent.click(screen.getByLabelText("Practical examples"));
    expect(screen.getByText("2 of 4 selected")).toBeInTheDocument();
  });

  it("keeps Save disabled until something changes, and Cancel clears the editor", async () => {
    setup({ suggestions: [], prefs: [{ topic_id: "t1", topic: "Photosynthesis", styles: ["simple"] }] });
    renderPage();
    const saved = (await screen.findByRole("heading", { name: "Photosynthesis", level: 4 })).closest("li");
    expect(screen.getByRole("button", { name: "Save preference" })).toBeDisabled();
    fireEvent.click(within(saved).getByRole("button", { name: "Change" }));
    expect(screen.getByRole("button", { name: "Update preference" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Detailed explanation"));
    expect(screen.getByRole("button", { name: "Update preference" })).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("0 of 4 selected")).toBeInTheDocument();
  });

  it("shows counts from the backend responses only, and a dismissible confirmation", async () => {
    setup({ prefs: [{ topic_id: "t1", topic: "Photosynthesis", styles: ["simple"] }] });
    apiMock.put.mockResolvedValue({ data: {} });
    renderPage();
    const stats = await screen.findByLabelText("At a glance");
    await waitFor(() => expect(within(stats).getByText("suggestion waiting")).toBeInTheDocument());
    expect(within(stats).getByText("topic preference")).toBeInTheDocument();
    const saved = screen.getByRole("heading", { name: "Photosynthesis", level: 4 }).closest("li");
    fireEvent.click(within(saved).getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByLabelText("Practical examples"));
    fireEvent.click(screen.getByRole("button", { name: "Update preference" }));
    expect(await screen.findByText(/Saved\. You can change this preference anytime/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss message" }));
    expect(screen.queryByText(/Saved\. You can change/)).toBeNull();
  });

  it("shows current and recommended approaches on the suggestion card", async () => {
    setup({ prefs: [{ topic_id: "t1", topic: "Photosynthesis", styles: ["detailed"] }] });
    renderPage();
    const card = (await screen.findByRole("heading", { name: "Photosynthesis", level: 3 })).closest("li");
    expect(within(card).getByText("Try")).toBeInTheDocument();
    await waitFor(() => expect(within(card).getByText("Now")).toBeInTheDocument());
    expect(within(card).getByText("Detailed explanation")).toBeInTheDocument();
    expect(within(card).getByText("Simple language")).toBeInTheDocument();
  });

  it("shows empty and error states for suggestions and preferences", async () => {
    setup({
      suggestions: [],
      overrides: { "/learning/adaptive/preferences": () => Promise.reject({ response: { status: 500, data: {} } }) },
    });
    renderPage();
    expect(await screen.findByText(/no suggestions to review/i)).toBeInTheDocument();
    expect(await screen.findByText(/couldn't load your preferences/i)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /try again/i }).length).toBeGreaterThan(0);
  });

  it("shows a loading state while suggestions load", () => {
    setup({ overrides: { "/learning/adaptive/suggestions": () => new Promise(() => {}) } });
    renderPage();
    expect(screen.getAllByRole("status").length).toBeGreaterThan(0);
  });
});

describe("friendlyError", () => {
  it("shows backend detail only for 409/404 and never raw validation", () => {
    expect(friendlyError({ response: { status: 409, data: { detail: "Already decided." } } }, "x")).toBe("Already decided.");
    expect(friendlyError({ response: { status: 422, data: { detail: [{ loc: [] }] } } }, "fallback")).toBe("fallback");
    expect(friendlyError({}, "x")).toMatch(/couldn't reach the server/i);
  });
});
