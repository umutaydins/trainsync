import { act, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { REFRESH_MS, SyncStatusView } from "@/features/sync/components/sync-status-view";
import { jsonResponse } from "./support/env";
import { renderWithIntl as render } from "./support/intl";
import { syncStatus } from "./support/fixtures";
import { hevySync } from "./support/hevy-fixtures";

describe("SyncStatusView", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("shows runs, webhook counts, rate-limit bars and breaker badges", () => {
    render(<SyncStatusView initial={syncStatus()} />);
    const backfill = screen.getByTestId("run-backfill");
    expect(backfill).toHaveAttribute("data-status", "succeeded");
    expect(within(backfill).getByText("Succeeded")).toHaveClass("text-ok");
    expect(within(screen.getByTestId("run-incremental")).getByText("never ran")).toBeInTheDocument();
    expect(screen.getByText("Dead letters").nextElementSibling).toHaveTextContent("1");
    expect(screen.getByRole("progressbar", { name: "15 minutes" })).toHaveAttribute("aria-valuenow", "85");
    expect(screen.getByRole("progressbar", { name: "Daily" })).toHaveAttribute("aria-valuenow", "10");
    expect(screen.getByText("worker-1").nextElementSibling).toHaveTextContent("Half-open");
    expect(screen.getByText("api").nextElementSibling).toHaveClass("text-ok");
  });

  it("refreshes every 15 s through the BFF", async () => {
    const next = syncStatus({ circuit: { state: "open", processes: [] } });
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(next));
    vi.stubGlobal("fetch", fetchMock);
    render(<SyncStatusView initial={syncStatus()} />);
    expect(REFRESH_MS).toBe(15_000);

    await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS - 1));
    expect(fetchMock).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(fetchMock).toHaveBeenCalledWith("/api/ts/v1/sync/status", { cache: "no-store" });
    expect(screen.getByText("Open")).toHaveClass("text-bad");
    expect(screen.getByText("No process has reported yet.")).toBeInTheDocument();
  });

  it("keeps the last data and shows an error when a refresh fails", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ error: "trainsync API unavailable" }, 502)));
    render(<SyncStatusView initial={syncStatus()} />);
    await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
    expect(screen.getByRole("alert")).toHaveTextContent("Refresh failed, showing the last known state");
    expect(screen.getByRole("alert")).not.toHaveTextContent("trainsync API unavailable");
    expect(screen.getByTestId("run-backfill")).toHaveAttribute("data-status", "succeeded");
  });

  it("shows empty states before anything is connected", () => {
    render(<SyncStatusView initial={syncStatus({ athletes: [], rate_limit: null })} />);
    expect(screen.getByText("No Strava account connected")).toBeInTheDocument();
    expect(screen.getByText("No usage yet")).toBeInTheDocument();
  });

  it("shows the hevy block: status, import, workouts, skipped sets, budget and breaker (scope item 4)", () => {
    const hevy = hevySync({
      status: "invalid",
      last_error: "invalid_key",
      workouts: 48,
      first_import: { started_at: "2026-12-09T08:00:02Z", finished_at: null, pages_read: 2, page_count: 5 },
      skipped_sets: { no_link: 3, untracked: 9 },
      budget: { window_start: "2026-12-10T09:15:00Z", used_ratio: 0.42, blocked_until: "2026-12-10T09:20:00Z" },
      circuit: { state: "open", processes: [] },
    });
    render(<SyncStatusView initial={syncStatus({ hevy })} />);
    const block = screen.getByTestId("hevy-sync");
    expect(block).toHaveAttribute("data-status", "invalid");
    expect(screen.getByRole("heading", { name: "Hevy" }).parentElement).toHaveTextContent("Key refused");
    expect(within(block).getByTestId("hevy-sync-error")).toHaveTextContent("Hevy refused your key.");
    expect(within(block).getByRole("link", { name: "Enter a new key in Connections" })).toHaveAttribute("href", "/me/connections");
    expect(within(block).getByTestId("hevy-sync-import")).toHaveTextContent("2 of 5 pages");
    expect(within(block).getByTestId("hevy-sync-workouts")).toHaveTextContent("48");
    expect([...within(block).getByTestId("hevy-skipped").querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "Not linked to a trainsync exercise yet3",
      "The exercise is set to not tracked9",
    ]);
    expect(within(block).getByRole("progressbar", { name: "Hevy requests, 5 minutes (shared)" })).toHaveAttribute("aria-valuenow", "42");
    expect(block).toHaveTextContent("Blocked after a 429 from Hevy until");
    expect(within(block).getByText("Open")).toHaveClass("text-bad");
  });

  it("shows a finished first import and no error for an active connection", () => {
    render(<SyncStatusView initial={syncStatus({ hevy: hevySync() })} />);
    const block = screen.getByTestId("hevy-sync");
    expect(within(block).getByTestId("hevy-sync-import")).toHaveTextContent("Finished Dec 9, 2026");
    expect(within(block).queryByTestId("hevy-sync-error")).toBeNull();
  });

  it("has no hevy block without a Hevy connection, or from an API without the key", () => {
    const { unmount } = render(<SyncStatusView initial={syncStatus({ hevy: null })} />);
    expect(screen.queryByTestId("hevy-sync")).toBeNull();
    unmount();
    const older: Partial<ReturnType<typeof syncStatus>> = syncStatus({ hevy: hevySync() });
    delete older.hevy;
    render(<SyncStatusView initial={older as ReturnType<typeof syncStatus>} />);
    expect(screen.queryByTestId("hevy-sync")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Hevy" })).toBeNull();
  });

  it("speaks Turkish", () => {
    render(<SyncStatusView initial={syncStatus()} />, "tr");
    expect(within(screen.getByTestId("run-backfill")).getByText("Başarılı")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "15 dakika" })).toBeInTheDocument();
  });

  describe("a failed run", () => {
    const RAW = "StravaAuthError: refresh token rejected (invalid_grant)";
    function failed() {
      const status = syncStatus();
      const run = { ...status.athletes[0]!.backfill!, status: "failed", error_code: "strava_auth" as const, error: RAW };
      return { ...status, athletes: [{ ...status.athletes[0]!, backfill: run }] };
    }

    it("says what happened and offers Reconnect; no raw exception for a member", () => {
      render(<SyncStatusView initial={{ ...failed(), athletes: failed().athletes.map((a) => ({ ...a, backfill: { ...a.backfill!, error: null } })) }} />);
      const error = screen.getByTestId("run-error");
      expect(error).toHaveAttribute("data-code", "strava_auth");
      expect(within(error).getByText("Strava connection expired")).toBeInTheDocument();
      expect(within(error).getByRole("link", { name: "Reconnect Strava" })).toHaveAttribute("href", "/api/strava/connect");
      expect(screen.queryByTestId("run-error-detail")).not.toBeInTheDocument();
      expect(document.body).not.toHaveTextContent("StravaAuthError");
    });

    it("never shows the raw text to a member, even if the API sent it", () => {
      render(<SyncStatusView initial={failed()} />);
      expect(document.body).not.toHaveTextContent("StravaAuthError");
    });

    it("the owner gets the technical detail folded away", () => {
      render(<SyncStatusView initial={failed()} isOwner />);
      const detail = screen.getByTestId("run-error-detail");
      expect(detail.tagName).toBe("DETAILS");
      expect(detail).not.toHaveAttribute("open");
      expect(within(detail).getByText("Technical details")).toBeInTheDocument();
      expect(within(detail).getByText(RAW)).toBeInTheDocument();
    });

    it("in Turkish, and an unknown failure without a reconnect", () => {
      const status = failed();
      const other = { ...status, athletes: [{ ...status.athletes[0]!, backfill: { ...status.athletes[0]!.backfill!, error_code: "internal" as const } }] };
      render(<SyncStatusView initial={other} />, "tr");
      const error = screen.getByTestId("run-error");
      expect(within(error).getByText("Senkron başarısız")).toBeInTheDocument();
      expect(within(error).queryByRole("link")).not.toBeInTheDocument();
    });
  });
});
