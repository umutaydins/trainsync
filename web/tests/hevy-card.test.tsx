import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { HevyCard, POLL_MS } from "@/features/hevy/components/hevy-card";
import type { HevyConnection, HevySync } from "@/features/hevy/types";
import type { Locale } from "@/i18n/config";
import { violations } from "./support/axe";
import { FAKE_KEY, FAKE_WEBHOOK, hevyConnection, hevySync } from "./support/hevy-fixtures";
import { renderWithIntl } from "./support/intl";

const fetchMock = vi.fn<typeof fetch>();
const clipboard = { writeText: vi.fn(async () => undefined) };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

/** The BFF's answer for a refused request: `{error, detail}` with the API's code. */
function refused(code: string, status: number): Response {
  return json({ error: code, detail: code }, status);
}

function calls(): { call: string; body: string | null }[] {
  return fetchMock.mock.calls.map(([url, init]) => ({
    call: `${init?.method ?? "GET"} ${String(url)}`,
    body: init?.body ? String(init.body) : null,
  }));
}

function writes() {
  return calls().filter(({ call }) => !call.startsWith("GET "));
}

function renderCard(
  props: { initial: HevyConnection | null; sync?: HevySync | null; pollMs?: number },
  locale: Locale = "en",
) {
  return renderWithIntl(
    <ToastProvider>
      <HevyCard initial={props.initial} sync={props.sync ?? null} pollMs={props.pollMs ?? 60_000} />
    </ToastProvider>,
    locale,
  );
}

/**
 * Passes `count` poll intervals on the fake clock, one `act` each: React commits a round's answer
 * when its `act` ends, and only then arms the next round's timer.
 */
async function passIntervals(count: number) {
  for (let i = 0; i < count; i += 1) await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
}

function keyField(): HTMLInputElement {
  return screen.getByLabelText(/Hevy API key/) as HTMLInputElement;
}

function storagesEmpty() {
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
}

beforeEach(() => {
  fetchMock.mockReset();
  clipboard.writeText.mockClear();
  vi.stubGlobal("fetch", fetchMock);
  Object.defineProperty(navigator, "clipboard", { value: clipboard, configurable: true });
  // Desktop: ResponsiveSheet renders a dialog.
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: true,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  window.localStorage.clear();
  window.sessionStorage.clear();
});

// The polling tests run on fake timers; every other test of the file keeps real ones.
afterEach(() => vi.useRealTimers());

describe("Hevy card: not connected and connecting (scope item 1, R1)", () => {
  it("says what connecting does, links Hevy's site and plans, and offers a password field without a name", () => {
    renderCard({ initial: null });
    const card = screen.getByRole("region", { name: "Hevy" });
    expect(within(card).getByRole("status")).toHaveTextContent("Not connected");
    expect(card).toHaveTextContent("Your Hevy workouts are imported and kept in sync, read-only.");
    expect(card).toHaveTextContent("Your body weight, body fat and lean mass are read from Hevy.");
    expect(card).toHaveTextContent("Settings → Developer");
    expect(within(card).getByRole("link", { name: "hevy.com" })).toHaveAttribute("href", "https://hevy.com");
    expect(within(card).getByRole("link", { name: "Hevy Pro" })).toHaveAttribute("href", "https://hevy.com/plans");
    const field = keyField();
    expect(field).toHaveAttribute("type", "password");
    expect(field).not.toHaveAttribute("name");
    expect(field).toHaveAttribute("autocomplete", "off");
    expect(screen.getByRole("button", { name: "Connect Hevy" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Disconnect Hevy" })).not.toBeInTheDocument();
  });

  it("empties the field before the request goes out and keeps the key out of the DOM after a 201", async () => {
    let answer: (response: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => (answer = resolve)));
    renderCard({ initial: null });
    await userEvent.type(keyField(), FAKE_KEY);
    await userEvent.click(screen.getByRole("button", { name: "Connect Hevy" }));

    // The request is out and not answered: the field is already empty and disabled.
    expect(keyField().value).toBe("");
    expect(keyField()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Connecting…" })).toBeDisabled();
    expect(document.body.innerHTML).not.toContain(FAKE_KEY);

    await act(async () => answer(json(hevyConnection({ backfill_finished_at: null, last_synced_at: null }), 201)));
    expect(await screen.findByText("Connected as lifter_1")).toBeInTheDocument();
    expect(screen.getByText("Starting the import of your Hevy history…")).toBeInTheDocument();
    expect((await screen.findByTestId("toast")).textContent).toBe("Hevy connected. Your history is being imported.");
    expect(writes()).toEqual([{ call: "PUT /api/ts/v1/me/hevy", body: JSON.stringify({ api_key: FAKE_KEY }) }]);
    expect(JSON.stringify(calls()).split(FAKE_KEY)).toHaveLength(2);
    expect(document.body.innerHTML).not.toContain(FAKE_KEY);
    storagesEmpty();
  });

  it("keeps the field empty and says why after a 422 invalid_key", async () => {
    fetchMock.mockResolvedValueOnce(refused("invalid_key", 422));
    renderCard({ initial: null });
    await userEvent.type(keyField(), FAKE_KEY);
    await userEvent.click(screen.getByRole("button", { name: "Connect Hevy" }));
    expect(await screen.findByText("Hevy did not accept this key. Check it and enter it again.")).toBeInTheDocument();
    expect(keyField().value).toBe("");
    expect(keyField()).toHaveAttribute("aria-invalid", "true");
    expect(document.body.innerHTML).not.toContain(FAKE_KEY);
    storagesEmpty();
  });

  it.each([
    ["hevy_account_taken", 409, "This Hevy account is already connected to another trainsync account."],
    ["hevy_unavailable", 503, "Hevy cannot be reached right now. Nothing was saved; try again later."],
  ])("shows the text of %s", async (code, status, text) => {
    fetchMock.mockResolvedValueOnce(refused(code, status));
    renderCard({ initial: null });
    await userEvent.type(keyField(), FAKE_KEY);
    await userEvent.click(screen.getByRole("button", { name: "Connect Hevy" }));
    expect(await screen.findByText(text)).toBeInTheDocument();
  });
});

describe("Hevy card: connected", () => {
  it("shows the import's pages with a progress bar while it runs", () => {
    const running = hevySync({ first_import: { started_at: "2026-12-09T08:00:02Z", finished_at: null, pages_read: 2, page_count: 5 } });
    renderCard({ initial: hevyConnection({ backfill_finished_at: null }), sync: running });
    expect(screen.getByText("Importing your Hevy history: page 2 of 5")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Importing your Hevy history: page 2 of 5" });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    expect(screen.queryByTestId("hevy-imported")).not.toBeInTheDocument();
  });

  it("shows the finished import: date, last sync, workouts, skipped sets by reason and the links' counts", () => {
    const sync = hevySync({ workouts: 48, skipped_sets: { untracked: 9, not_projected_type: 21, brand_new_reason: 2, no_reps: 0 } });
    renderCard({ initial: hevyConnection(), sync });
    expect(screen.getByTestId("hevy-status")).toHaveTextContent("Connected as lifter_1");
    expect(screen.getByTestId("hevy-status")).toHaveTextContent("Syncing");
    expect(screen.getByTestId("hevy-status")).toHaveTextContent("Last sync Dec 10, 2026, 9:15 AM");
    expect(screen.getByTestId("hevy-imported")).toHaveTextContent("History imported on Dec 9, 2026");
    expect(screen.getByTestId("hevy-workouts")).toHaveTextContent("48 Hevy workouts imported");
    const skipped = screen.getByTestId("hevy-skipped");
    expect(within(skipped).getByText("32 sets not imported")).toBeInTheDocument();
    const rows = [...skipped.querySelectorAll("li")].map((li) => [li.dataset.reason, li.textContent]);
    expect(rows).toEqual([
      ["not_projected_type", "Timed or distance sets, not stored here21"],
      ["untracked", "The exercise is set to not tracked9"],
      ["brand_new_reason", "brand_new_reason2"],
    ]);
    const links = screen.getByTestId("hevy-links");
    expect(links).toHaveTextContent("12 Hevy exercises linked");
    expect(links).toHaveTextContent("2 made for you, 5 made when first used, 3 not tracked");
    expect(within(links).getByRole("link", { name: "Review exercise links" })).toHaveAttribute("href", "/me/connections/hevy/exercises");
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("asks again while the import runs and stops once it has finished", async () => {
    vi.useFakeTimers();
    const pages = (read: number, finished: string | null) =>
      hevySync({ first_import: { started_at: "2026-12-09T08:00:02Z", finished_at: finished, pages_read: read, page_count: 5 } });
    const answers = [
      [hevyConnection({ backfill_finished_at: null }), pages(3, null)],
      [hevyConnection(), pages(5, "2026-12-09T08:04:30Z")],
    ] as const;
    let round = 0;
    fetchMock.mockImplementation(async (url) => {
      if (String(url) === "/api/ts/v1/me/hevy") return json(answers[Math.min(round, 1)]![0]);
      const body = { hevy: answers[Math.min(round, 1)]![1] };
      round += 1;
      return json(body);
    });
    renderCard({ initial: hevyConnection({ backfill_finished_at: null }), pollMs: POLL_MS });
    // Each round runs only when the fake clock passes one interval: no race with the poll.
    await passIntervals(1);
    expect(screen.getByText("Importing your Hevy history: page 3 of 5")).toBeInTheDocument();
    await passIntervals(1);
    expect(screen.getByTestId("hevy-imported")).toBeInTheDocument();
    const settled = fetchMock.mock.calls.length;
    expect(calls().slice(0, 4).map(({ call }) => call)).toEqual([
      "GET /api/ts/v1/me/hevy",
      "GET /api/ts/v1/sync/status",
      "GET /api/ts/v1/me/hevy",
      "GET /api/ts/v1/sync/status",
    ]);
    await passIntervals(6);
    expect(fetchMock.mock.calls.length).toBe(settled);
  });

  it("does not ask again once the import has finished", async () => {
    vi.useFakeTimers();
    renderCard({ initial: hevyConnection(), pollMs: POLL_MS });
    await passIntervals(6);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("hides the card when a poll finds Hevy turned off (spec item 7)", async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue(json({ error: "Not Found" }, 404));
    renderCard({ initial: hevyConnection({ backfill_finished_at: null }), pollMs: POLL_MS });
    expect(screen.getByRole("region", { name: "Hevy" })).toBeInTheDocument();
    await passIntervals(1);
    expect(screen.queryByRole("region", { name: "Hevy" })).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain("Hevy");
  });
});

describe("Hevy card: invalid key", () => {
  it("says the key was refused and takes a new one with the same PUT", async () => {
    fetchMock.mockResolvedValueOnce(json(hevyConnection(), 200));
    renderCard({ initial: hevyConnection({ status: "invalid", last_error: "invalid_key" }) });
    expect(screen.getByRole("alert")).toHaveTextContent("Hevy refused your key. Syncing and the push to Hevy wait until you enter a new one.");
    expect(screen.getByTestId("hevy-status")).toHaveTextContent("Hevy refused the key");
    await userEvent.type(screen.getByLabelText("New Hevy API key"), FAKE_KEY);
    await userEvent.click(screen.getByRole("button", { name: "Enter a new key" }));
    expect((await screen.findByTestId("toast")).textContent).toBe("New key saved");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("New Hevy API key")).not.toBeInTheDocument();
    expect(screen.getByTestId("hevy-status")).toHaveTextContent("Syncing");
    expect(writes()).toEqual([{ call: "PUT /api/ts/v1/me/hevy", body: JSON.stringify({ api_key: FAKE_KEY }) }]);
    expect(document.body.innerHTML).not.toContain(FAKE_KEY);
  });
});

describe("Hevy card: disconnect", () => {
  it("says what is deleted and what stays, then shows only the removal until the connection is gone", async () => {
    vi.useFakeTimers();
    let gone = false;
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === "DELETE") return json({ status: "disconnecting", deleted_at_hevy: false }, 202);
      return gone ? refused("hevy_not_connected", 404) : json(hevyConnection({ status: "disconnecting" }));
    });
    renderCard({ initial: hevyConnection({ webhook_secret_set: true }), pollMs: POLL_MS });
    // fireEvent, not user-event: user-event's calls and findBy end by awaiting a setTimeout(0) that
    // Testing Library advances only for Jest's fake timers, so on Vitest's fake clock they never end.
    fireEvent.click(screen.getByRole("button", { name: "Disconnect Hevy" }));
    const dialog = screen.getByRole("dialog", { name: "Disconnect Hevy?" });
    const details = within(dialog).getByTestId("hevy-disconnect-details");
    expect(details).toHaveTextContent(
      "Deleted hereYour Hevy key at once, then the imported workouts and their sets, the exercise links, the routine mapping and the body measurements from Hevy.",
    );
    expect(details).toHaveTextContent("Stays hereThe exercises the sync made for you, and everything you logged in trainsync.");
    expect(details).toHaveTextContent("Stays at HevyEverything in your Hevy account, the routines trainsync sent included.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Disconnect Hevy" }));
    // The DELETE's answer arrives without moving the clock: no poll has run yet.
    await act(() => vi.advanceTimersByTimeAsync(0));

    expect(screen.getByTestId("hevy-disconnecting")).toHaveTextContent("Removing your Hevy data here…");
    expect(screen.queryByRole("button", { name: "Disconnect Hevy" })).not.toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    expect(screen.queryByTestId("hevy-webhook")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Review exercise links" })).not.toBeInTheDocument();
    // Polls while the worker removes the data.
    await passIntervals(2);
    expect(calls().filter(({ call }) => call === "GET /api/ts/v1/me/hevy").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTestId("hevy-disconnecting")).toBeInTheDocument();
    gone = true;
    await passIntervals(1);
    expect(screen.getByRole("button", { name: "Connect Hevy" })).toBeInTheDocument();
    expect(screen.getByTestId("toast").textContent).toBe("Hevy disconnected");
    expect(calls().some(({ call }) => call === "GET /api/ts/v1/sync/status")).toBe(false);
  });

  it("starts in the removal state from the read, and counts a 404 hevy_not_connected answer as done", async () => {
    const { unmount } = renderCard({ initial: hevyConnection({ status: "disconnecting" }) });
    expect(screen.getByTestId("hevy-disconnecting")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disconnect Hevy" })).not.toBeInTheDocument();
    unmount();

    fetchMock.mockResolvedValueOnce(refused("hevy_not_connected", 404));
    renderCard({ initial: hevyConnection() });
    await userEvent.click(screen.getByRole("button", { name: "Disconnect Hevy" }));
    const dialog = await screen.findByRole("dialog", { name: "Disconnect Hevy?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Disconnect Hevy" }));
    expect(await screen.findByRole("button", { name: "Connect Hevy" })).toBeInTheDocument();
  });

  it("keeps the sheet open with the message when the DELETE fails", async () => {
    fetchMock.mockResolvedValueOnce(json({ error: "trainsync API error (500)" }, 500));
    renderCard({ initial: hevyConnection() });
    await userEvent.click(screen.getByRole("button", { name: "Disconnect Hevy" }));
    const dialog = await screen.findByRole("dialog", { name: "Disconnect Hevy?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Disconnect Hevy" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("That did not work. Try again.");
    expect(screen.queryByTestId("hevy-disconnecting")).not.toBeInTheDocument();
  });
});

describe("Hevy card: webhook (flow 1e, R1)", () => {
  const ROTATED = { ...FAKE_WEBHOOK, authorization: "Bearer test-webhook-value-not-real-1111" };

  it("shows the URL and the header value once with copy buttons and the two steps, and drops them on Done", async () => {
    fetchMock.mockResolvedValueOnce(json(FAKE_WEBHOOK, 201));
    renderCard({ initial: hevyConnection() });
    expect(screen.getByTestId("hevy-webhook")).not.toHaveTextContent("Last delivery");
    await userEvent.click(screen.getByRole("button", { name: "Create webhook secret" }));
    const shown = await screen.findByTestId("hevy-webhook-shown");
    expect(within(shown).getByLabelText("Webhook URL")).toHaveValue(FAKE_WEBHOOK.url);
    expect(within(shown).getByLabelText("Authorization header value")).toHaveValue(FAKE_WEBHOOK.authorization);
    const steps = within(shown).getAllByRole("listitem").map((li) => li.textContent);
    expect(steps).toEqual([
      "In Hevy's developer settings on hevy.com, add a webhook and paste this URL.",
      "Paste this value as its authorization header, exactly as shown, and save.",
    ]);
    await userEvent.click(within(shown).getByRole("button", { name: "Copy Webhook URL" }));
    await userEvent.click(within(shown).getByRole("button", { name: "Copy Authorization header value" }));
    expect(clipboard.writeText.mock.calls).toEqual([[FAKE_WEBHOOK.url], [FAKE_WEBHOOK.authorization]]);
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/me/hevy/webhook-secret", body: null }]);

    await userEvent.click(within(shown).getByRole("button", { name: "Done" }));
    expect(screen.queryByTestId("hevy-webhook-shown")).not.toBeInTheDocument();
    expect(screen.getByTestId("hevy-webhook-last")).toHaveTextContent("No delivery from Hevy yet");
    expect(document.body.innerHTML).not.toContain(FAKE_WEBHOOK.authorization);
    for (const toast of screen.queryAllByTestId("toast")) expect(toast.textContent).toBe("Copied");
    storagesEmpty();
  });

  it("never shows the secret again after a reload", () => {
    renderCard({ initial: hevyConnection({ webhook_secret_set: true, last_webhook_at: "2026-12-09T18:02:41Z" }) });
    expect(screen.getByTestId("hevy-webhook-last")).toHaveTextContent("Last delivery from Hevy Dec 9, 2026, 6:02 PM");
    expect(screen.queryByTestId("hevy-webhook-shown")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create webhook secret" })).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("test-webhook-value");
  });

  it("rotates after confirming: the new value replaces the old one", async () => {
    fetchMock.mockResolvedValueOnce(json(FAKE_WEBHOOK, 201)).mockResolvedValueOnce(json(ROTATED, 201));
    renderCard({ initial: hevyConnection() });
    await userEvent.click(screen.getByRole("button", { name: "Create webhook secret" }));
    await userEvent.click(await screen.findByRole("button", { name: "Done" }));
    await userEvent.click(screen.getByRole("button", { name: "Rotate secret" }));
    const dialog = await screen.findByRole("dialog", { name: "Make a new webhook secret?" });
    expect(dialog).toHaveTextContent("The old secret stops working at once.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Rotate secret" }));
    const shown = await screen.findByTestId("hevy-webhook-shown");
    expect(within(shown).getByLabelText("Authorization header value")).toHaveValue(ROTATED.authorization);
    expect(document.body.innerHTML).not.toContain(FAKE_WEBHOOK.authorization);
    expect(writes().map(({ call }) => call)).toEqual(["POST /api/ts/v1/me/hevy/webhook-secret", "POST /api/ts/v1/me/hevy/webhook-secret"]);
  });

  it("removes after confirming, from the state after Done, then offers Create again", async () => {
    fetchMock.mockResolvedValueOnce(json(FAKE_WEBHOOK, 201)).mockResolvedValueOnce(new Response(null, { status: 204 }));
    renderCard({ initial: hevyConnection() });
    await userEvent.click(screen.getByRole("button", { name: "Create webhook secret" }));
    await screen.findByTestId("hevy-webhook-shown");
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove webhook" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove the webhook secret?" });
    expect(dialog).toHaveTextContent("Remove the webhook on Hevy's site too.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove webhook" }));
    expect(await screen.findByRole("button", { name: "Create webhook secret" })).toBeInTheDocument();
    expect(writes().map(({ call }) => call)).toEqual(["POST /api/ts/v1/me/hevy/webhook-secret", "DELETE /api/ts/v1/me/hevy/webhook-secret"]);
    expect(document.body.innerHTML).not.toContain(FAKE_WEBHOOK.authorization);
  });

  it("says why a create was refused", async () => {
    fetchMock.mockResolvedValueOnce(refused("hevy_disconnecting", 409));
    renderCard({ initial: hevyConnection() });
    await userEvent.click(screen.getByRole("button", { name: "Create webhook secret" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your Hevy data is still being removed. Try again in a minute.");
    expect(screen.queryByTestId("hevy-webhook-shown")).not.toBeInTheDocument();
  });
});

describe("Hevy card: the routine push (spec item 8)", () => {
  it("sends PATCH with the switch's value and shows the answer's value and counts", async () => {
    const on = hevyConnection({ push_routines: true, routines: { managed: 4, unmanaged: 2, errors: 1, pushed_at: "2026-12-09T18:20:00Z" } });
    fetchMock.mockResolvedValueOnce(json(on)).mockResolvedValueOnce(json({ ...on, push_routines: false }));
    renderCard({ initial: hevyConnection() });
    const toggle = screen.getByRole("switch", { name: "Send my program to Hevy" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByTestId("hevy-push-managed")).not.toBeInTheDocument();
    expect(screen.queryByTestId("hevy-push-unmanaged")).not.toBeInTheDocument();
    expect(screen.queryByTestId("hevy-push-errors")).not.toBeInTheDocument();

    await userEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    expect(screen.getByTestId("hevy-push-managed")).toHaveTextContent("4 routines kept up to date in Hevy. Last sent Dec 9, 2026, 6:20 PM.");
    expect(screen.getByTestId("hevy-push-unmanaged")).toHaveTextContent(
      "2 routines trainsync made no longer match a day of your program. They stay in Hevy, which does not let trainsync delete them; delete them in the Hevy app if you like.",
    );
    expect(screen.getByTestId("hevy-push-errors")).toHaveTextContent(
      "1 program day was not sent completely: Hevy refused it, an exercise was left out, or the day has nothing to send. Changing the day sends it again.",
    );

    await userEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
    expect(writes()).toEqual([
      { call: "PATCH /api/ts/v1/me/hevy", body: JSON.stringify({ push_routines: true }) },
      { call: "PATCH /api/ts/v1/me/hevy", body: JSON.stringify({ push_routines: false }) },
    ]);
  });

  it("shows no routine has been sent yet while the push is on", () => {
    renderCard({ initial: hevyConnection({ push_routines: true }) });
    expect(screen.getByTestId("hevy-push-managed")).toHaveTextContent("No routines in Hevy yet. Not sent yet.");
  });

  it("lets the answer win over the click", async () => {
    fetchMock.mockResolvedValueOnce(json(hevyConnection({ push_routines: false })));
    renderCard({ initial: hevyConnection() });
    const toggle = screen.getByRole("switch", { name: "Send my program to Hevy" });
    await userEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(writes()).toEqual([{ call: "PATCH /api/ts/v1/me/hevy", body: JSON.stringify({ push_routines: true }) }]);
  });

  it("puts the switch back with the message when the PATCH is refused", async () => {
    fetchMock.mockResolvedValueOnce(refused("hevy_disconnecting", 409));
    renderCard({ initial: hevyConnection({ push_routines: true }) });
    const toggle = screen.getByRole("switch", { name: "Send my program to Hevy" });
    await userEvent.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your Hevy data is still being removed. Try again in a minute.");
    expect(toggle).toHaveAttribute("aria-checked", "true");
  });
});

describe("Hevy card: accessibility", () => {
  const STATES: [string, () => ReactElement][] = [
    ["not connected", () => <HevyCard initial={null} sync={null} />],
    ["importing", () => <HevyCard initial={hevyConnection({ backfill_finished_at: null })} sync={hevySync({ first_import: { started_at: null, finished_at: null, pages_read: 1, page_count: 4 } })} />],
    ["finished", () => (
      <HevyCard
        initial={hevyConnection({ webhook_secret_set: true, push_routines: true, routines: { managed: 4, unmanaged: 2, errors: 1, pushed_at: null } })}
        sync={hevySync()}
      />
    )],
    ["invalid", () => <HevyCard initial={hevyConnection({ status: "invalid", last_error: "invalid_key" })} sync={null} />],
    ["disconnecting", () => <HevyCard initial={hevyConnection({ status: "disconnecting" })} sync={null} />],
  ];

  it.each(STATES.flatMap(([name, ui]) => (["en", "tr"] as const).map((locale) => [name, locale, ui] as const)))(
    "%s is axe-clean (%s)",
    async (_name, locale, ui) => {
      expect(await violations(<ToastProvider>{ui()}</ToastProvider>, locale)).toEqual([]);
    },
  );
});
