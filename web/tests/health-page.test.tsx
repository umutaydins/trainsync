import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import HealthPage from "@/app/(app)/me/health/page";
import { ToastProvider } from "@/components/ui/toast";
import { healthApi } from "@/features/health/api";
import { TokenBlock } from "@/features/health/components/token-block";
import { GUIDE_URL, type AppleHealth, type HealthToken } from "@/features/health/types";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";

const locale = vi.hoisted(() => ({ current: "en" as Locale }));
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});

const URL_ = "http://localhost:8000/v1/health/ingest";
/** Made-up values in the form of the API's answer (`Bearer ` and 43 characters). */
const TOKEN: HealthToken = { url: URL_, authorization: "Bearer test-health-value-not-real-000000000000000" };
const NEW_TOKEN: HealthToken = { url: URL_, authorization: "Bearer test-health-value-not-real-111111111111111" };

function status(overrides: Partial<AppleHealth> = {}): AppleHealth {
  return { url: URL_, token_set: false, token_created_at: null, last_request_at: null, last_data_at: null, ...overrides };
}

const SET = status({
  token_set: true,
  token_created_at: "2026-12-17T18:00:00Z",
  last_request_at: "2026-12-19T05:31:12Z",
  last_data_at: null,
});

const fetchMock = vi.fn<typeof fetch>();
const clipboard = { writeText: vi.fn(async () => undefined) };
let pushState: ReturnType<typeof vi.spyOn>;
let replaceState: ReturnType<typeof vi.spyOn>;
let setItem: ReturnType<typeof vi.spyOn>;

function json(body: unknown, status_ = 200): Response {
  return new Response(JSON.stringify(body), { status: status_, headers: { "content-type": "application/json" } });
}

function calls(): string[] {
  return fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url)}${init?.body ? ` ${String(init.body)}` : ""}`);
}

function renderBlock(initial: AppleHealth, lang: Locale = "en") {
  return renderWithIntl(
    <ToastProvider>
      <TokenBlock initial={initial} />
    </ToastProvider>,
    lang,
  );
}

/** Nothing of the token anywhere a page keeps it: the DOM, storage, the URL, a cookie. */
function nowhere(value: string) {
  expect(document.body.innerHTML).not.toContain(value);
  expect(window.location.href).not.toContain(value);
  expect(document.cookie).not.toContain(value);
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
  for (const spy of [pushState, replaceState, setItem]) expect(JSON.stringify(spy.mock.calls)).not.toContain(value);
}

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  clipboard.writeText.mockClear();
  vi.stubGlobal("fetch", fetchMock);
  Object.defineProperty(navigator, "clipboard", { value: clipboard, configurable: true });
  // Desktop: ResponsiveSheet renders a dialog.
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  window.localStorage.clear();
  window.sessionStorage.clear();
  pushState = vi.spyOn(window.history, "pushState");
  replaceState = vi.spyOn(window.history, "replaceState");
  setItem = vi.spyOn(Storage.prototype, "setItem");
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Apple Health: the token (Fixed 5)", () => {
  it("makes a token, shows both values once with a copy button each, and drops them on Done", async () => {
    fetchMock
      .mockResolvedValueOnce(json(TOKEN, 201))
      .mockResolvedValueOnce(json(status({ token_set: true, token_created_at: "2026-12-19T09:00:00Z" })));
    renderBlock(status());
    expect(screen.getByTestId("health-token-none")).toHaveTextContent("You have no token yet.");
    expect(screen.queryByTestId("health-token-times")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make a new token" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Make a token" }));
    const shown = await screen.findByTestId("health-token-shown");
    expect(shown).toHaveTextContent(
      "It is shown once: copy both values into the Shortcut now. trainsync keeps only a fingerprint of it and cannot show it again.",
    );
    expect(within(shown).getByLabelText("Address")).toHaveValue(TOKEN.url);
    expect(within(shown).getByLabelText("Authorization header value")).toHaveValue(TOKEN.authorization);
    // Neither button shows while the token is on screen.
    expect(screen.queryByRole("button", { name: "Make a new token" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove token" })).not.toBeInTheDocument();
    await userEvent.click(within(shown).getByRole("button", { name: "Copy Address" }));
    await userEvent.click(within(shown).getByRole("button", { name: "Copy Authorization header value" }));
    expect(clipboard.writeText.mock.calls).toEqual([[TOKEN.url], [TOKEN.authorization]]);
    for (const toast of screen.queryAllByTestId("toast")) expect(toast.textContent).toBe("Copied");
    // The POST without a body, then the status read again for its times.
    expect(calls()).toEqual(["POST /api/ts/v1/me/apple-health/token", "GET /api/ts/v1/me/apple-health"]);

    await userEvent.click(within(shown).getByRole("button", { name: "Done" }));
    expect(screen.queryByTestId("health-token-shown")).not.toBeInTheDocument();
    expect(screen.getByTestId("health-token-times")).toHaveTextContent("Token made on Dec 19, 2026, 9:00 AM.");
    expect(screen.getByTestId("health-token-times")).toHaveTextContent("Last request: none yet");
    expect(screen.getByTestId("health-token-times")).toHaveTextContent("Last data: none yet");
    nowhere(TOKEN.authorization);
  });

  it("never shows the token after a reload, only when it was made and used", () => {
    renderBlock(SET);
    const times = screen.getByTestId("health-token-times");
    expect(within(times).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Token made on Dec 17, 2026, 6:00 PM. If that was not you, make a new one.",
      "Last request: Dec 19, 2026, 5:31 AM",
      "Last data: none yet",
    ]);
    expect(screen.queryByTestId("health-token-shown")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make a token" })).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("test-health-value");
  });

  it("drops the token when the page is left and opened again", async () => {
    fetchMock.mockResolvedValueOnce(json(TOKEN, 201)).mockResolvedValueOnce(json(SET));
    const { unmount } = renderBlock(status());
    await userEvent.click(screen.getByRole("button", { name: "Make a token" }));
    await screen.findByTestId("health-token-shown");
    unmount();
    renderBlock(SET);
    expect(screen.queryByTestId("health-token-shown")).not.toBeInTheDocument();
    nowhere(TOKEN.authorization);
  });

  it("makes a new token after confirming: the new value replaces the old one", async () => {
    fetchMock.mockResolvedValueOnce(json(NEW_TOKEN, 201)).mockResolvedValueOnce(json(status({ ...SET, last_request_at: null })));
    renderBlock(SET);
    await userEvent.click(screen.getByRole("button", { name: "Make a new token" }));
    const dialog = await screen.findByRole("dialog", { name: "Make a new token?" });
    expect(dialog).toHaveTextContent("The old token stops working at once: put the new value into your Shortcut.");
    expect(fetchMock).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Make a new token" }));
    const shown = await screen.findByTestId("health-token-shown");
    expect(within(shown).getByLabelText("Authorization header value")).toHaveValue(NEW_TOKEN.authorization);
    expect(document.body.innerHTML).not.toContain(TOKEN.authorization);
    expect(calls()).toEqual(["POST /api/ts/v1/me/apple-health/token", "GET /api/ts/v1/me/apple-health"]);
  });

  it("removes the token after confirming, then offers to make one", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 })).mockResolvedValueOnce(json(status()));
    renderBlock(SET);
    await userEvent.click(screen.getByRole("button", { name: "Remove token" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove the token?" });
    expect(dialog).toHaveTextContent("Removing it stops your Shortcut; what it sent stays in trainsync.");
    expect(fetchMock).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove token" }));
    expect(await screen.findByRole("button", { name: "Make a token" })).toBeInTheDocument();
    expect(screen.queryByTestId("health-token-times")).not.toBeInTheDocument();
    expect(calls()).toEqual(["DELETE /api/ts/v1/me/apple-health/token", "GET /api/ts/v1/me/apple-health"]);
  });

  it("keeps the button disabled while the request runs", async () => {
    let answer: (response: Response) => void = () => undefined;
    fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => (answer = resolve))).mockResolvedValueOnce(json(SET));
    renderBlock(status());
    const button = screen.getByRole("button", { name: "Make a token" });
    await userEvent.click(button);
    expect(button).toBeDisabled();
    await userEvent.click(button);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    answer(json(TOKEN, 201));
    expect(await screen.findByTestId("health-token-shown")).toBeInTheDocument();
  });

  it.each([
    [502, "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes."],
    [500, "That did not work. Try again."],
  ])("says why a token was not made (%i)", async (code, text) => {
    fetchMock.mockResolvedValueOnce(json({ error: "boom" }, code));
    renderBlock(status());
    await userEvent.click(screen.getByRole("button", { name: "Make a token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByTestId("health-token-shown")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make a token" })).toBeEnabled();
  });
});

describe("Apple Health: the page /me/health (spec item 5)", () => {
  async function renderPage(lang: Locale = "en") {
    locale.current = lang;
    return renderWithIntl(<ToastProvider>{await HealthPage()}</ToastProvider>, lang);
  }

  it("says what the Shortcut does, links to the guide and shows the token's times", async () => {
    vi.spyOn(healthApi, "status").mockResolvedValue(SET);
    await renderPage();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Apple Health");
    expect(screen.getByRole("link", { name: "Me" })).toHaveAttribute("href", "/me");
    for (const text of [
      "Your iPhone sends your health data with a Shortcut that you build once, and runs it when you open an app you choose.",
      "It takes seven kinds: weight, body fat, lean body mass, height and resting heart rate, and steps and active energy as one total a day.",
      "The token lets the Shortcut send data to your account and nothing else; it reads nothing back but the counts of what it sent.",
      "A new token replaces the old one, which stops working at once. A new password does not end it.",
      "A locked iPhone cannot read Health, so a run while it is locked brings nothing, and trainsync does not tell you when your Shortcut stops sending. If these times stop moving, open your app once with the phone unlocked.",
    ]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "How to build it" })).toHaveAttribute("href", GUIDE_URL);
    expect(GUIDE_URL).toBe("https://github.com/umutaydins/trainsync/blob/main/docs/apple-health-shortcut.md");
    expect(screen.getByTestId("health-token-times")).toHaveTextContent("Last request: Dec 19, 2026, 5:31 AM");
  });

  it("says so when the status cannot be read", async () => {
    vi.spyOn(healthApi, "status").mockRejectedValue(new ApiError(502, "down"));
    await renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load your Apple Health connection");
    expect(screen.queryByTestId("health-token")).not.toBeInTheDocument();
  });

  it.each([
    ["en", status()],
    ["tr", status()],
    ["en", SET],
    ["tr", SET],
  ] as const)("renders axe-clean (%s)", async (lang, answer) => {
    vi.spyOn(healthApi, "status").mockResolvedValue(answer);
    locale.current = lang;
    expect(await violations(<ToastProvider>{await HealthPage()}</ToastProvider>, lang)).toEqual([]);
  });
});
