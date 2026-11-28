import { describe, it, expect, vi, beforeEach } from "vitest";

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("../src/services/api", () => ({ default: apiMock }));

import { getProgressDashboard, DEFAULT_PROGRESS_PERIOD } from "../src/services/progressservice";

beforeEach(() => apiMock.get.mockReset().mockResolvedValue({ data: { ok: true } }));

describe("getProgressDashboard", () => {
  it("uses the shared api client, the dashboard endpoint and the 30d default", async () => {
    const data = await getProgressDashboard();
    expect(data).toEqual({ ok: true });
    expect(DEFAULT_PROGRESS_PERIOD).toBe("30d");
    expect(apiMock.get).toHaveBeenCalledWith("/learning/progress/dashboard", {
      params: { period: "30d" },
      signal: undefined,
    });
  });

  it("sends the selected period and an abort signal", async () => {
    const controller = new AbortController();
    await getProgressDashboard("all", { signal: controller.signal });
    expect(apiMock.get).toHaveBeenCalledWith("/learning/progress/dashboard", {
      params: { period: "all" },
      signal: controller.signal,
    });
  });

  it("adds chat_id and document only when given", async () => {
    await getProgressDashboard("7d", { chatId: "c1", document: "a.pdf" });
    expect(apiMock.get.mock.calls[0][1].params).toEqual({
      period: "7d",
      chat_id: "c1",
      document: "a.pdf",
    });
  });
});
