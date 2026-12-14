import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import HevyLinksPage from "@/app/(app)/me/connections/hevy/exercises/page";
import { ToastProvider } from "@/components/ui/toast";
import { hevyApi } from "@/features/hevy/api";
import { LinksList } from "@/features/hevy/components/links-list";
import { defaultLinkState, type HevyLink, type HevyLinkCounts, type LinkState } from "@/features/hevy/types";
import { trainingApi } from "@/features/training/api";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { hevyConnection, hevyLink, hevyLinkPage } from "./support/hevy-fixtures";
import { renderWithIntl } from "./support/intl";
import { BENCH, CURL } from "./support/training-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
const NOT_FOUND = "NEXT_NOT_FOUND";
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/me/connections/hevy/exercises",
  notFound: () => {
    throw new Error(NOT_FOUND);
  },
}));

const fetchMock = vi.fn<typeof fetch>();
const COUNTS: HevyLinkCounts = { total: 6, created: 1, untracked: 1, pending: 1 };
const UUID = "0b9c7a52-5d0e-4c43-9a8e-2f1d6c7b8a90";

const ROWS: HevyLink[] = [
  hevyLink(),
  hevyLink({ hevy_template_id: UUID, hevy_title: "My Landmine Twist", hevy_type: "weight_reps", exercise_id: 401, exercise_name: "My Landmine Twist", origin: "created" }),
  hevyLink({ hevy_template_id: "A1B2C3D4", hevy_title: "Treadmill", hevy_type: "duration", exercise_id: null, exercise_name: null, origin: "untracked" }),
  hevyLink({ hevy_template_id: "B1B2C3D4", hevy_title: "Seated Calf Raise", exercise_id: null, exercise_name: null, origin: "pending" }),
  hevyLink({ hevy_template_id: "C1B2C3D4", hevy_title: "Curl de bíceps", exercise_id: 31, exercise_name: "Dumbbell Curl", origin: "manual" }),
  hevyLink({ hevy_template_id: "D1B2C3D4", hevy_title: "Chest Fly (trainsync)", exercise_id: 55, exercise_name: "Chest Fly", origin: "pushed" }),
];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function calls(): string[] {
  return fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url)} ${init?.body ?? ""}`.trim());
}

function renderList(props: { state?: LinkState; items?: HevyLink[]; cursor?: string | null } = {}, lang: Locale = "en") {
  return renderWithIntl(
    <ToastProvider>
      <LinksList
        initialState={props.state ?? "all"}
        initial={hevyLinkPage(props.items ?? ROWS, props.cursor ?? null)}
        counts={COUNTS}
        exercises={[BENCH, CURL]}
      />
    </ToastProvider>,
    lang,
  );
}

function row(templateId: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-template-id="${templateId}"]`);
  if (!element) throw new Error(`no row ${templateId}`);
  return element;
}

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: true,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.spyOn(hevyApi, "connection").mockResolvedValue(hevyConnection({ exercise_links: COUNTS }));
  vi.spyOn(hevyApi, "links").mockResolvedValue(hevyLinkPage(ROWS));
  vi.spyOn(trainingApi, "exercises").mockResolvedValue({ items: [BENCH, CURL] });
});

describe("Hevy exercise links list (scope items 2 and 8)", () => {
  it("shows Hevy's own title, the linked exercise and every origin, and calls a built-in match a guess", () => {
    renderList();
    const expected: [string, string, string, string][] = [
      ["79D0BB3A", "Bench Press (Barbell)", "Bench Press", "Matched from Hevy's library"],
      [UUID, "My Landmine Twist", "My Landmine Twist", "Made for you"],
      ["A1B2C3D4", "Treadmill", "Not tracked", "Not tracked"],
      ["B1B2C3D4", "Seated Calf Raise", "Not tracked", "Made when first used"],
      ["C1B2C3D4", "Curl de bíceps", "Dumbbell Curl", "Your choice"],
      ["D1B2C3D4", "Chest Fly (trainsync)", "Chest Fly", "Made in Hevy by trainsync"],
    ];
    for (const [id, title, exercise, origin] of expected) {
      const element = row(id);
      expect(element.querySelector("p")?.textContent).toBe(title);
      expect(element).toHaveTextContent(`In trainsync: ${exercise}`);
      expect(element).toHaveTextContent(origin);
      expect(element).toHaveTextContent(id === "79D0BB3A" ? "trainsync's guess; change it if it is wrong" : origin);
      if (id !== "79D0BB3A") expect(element).not.toHaveTextContent("trainsync's guess");
    }
    expect(row("D1B2C3D4").dataset.origin).toBe("pushed");
  });

  it("labels the filter with the counts and reads the chosen state from the API", async () => {
    fetchMock.mockResolvedValueOnce(json(hevyLinkPage([ROWS[1]!])));
    renderList({ state: "untracked", items: [ROWS[2]!] });
    const group = screen.getByRole("radiogroup", { name: "Show" });
    const labels = within(group).getAllByRole("radio").map((radio) => radio.textContent);
    expect(labels).toEqual(["Not tracked (1)", "Made for you (1)", "Made at first use (1)", "All (6)"]);
    expect(within(group).getByRole("radio", { name: "Not tracked (1)" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(within(group).getByRole("radio", { name: "Made for you (1)" }));
    await waitFor(() => expect(row(UUID)).toBeInTheDocument());
    expect(document.querySelector('[data-template-id="A1B2C3D4"]')).toBeNull();
    expect(calls()).toEqual(["GET /api/ts/v1/me/hevy/exercises?state=created&limit=100"]);
  });

  it("loads the next page with the cursor", async () => {
    fetchMock.mockResolvedValueOnce(json(hevyLinkPage([ROWS[5]!], null)));
    renderList({ items: ROWS.slice(0, 2), cursor: UUID });
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(row("D1B2C3D4")).toBeInTheDocument());
    expect(calls()).toEqual([`GET /api/ts/v1/me/hevy/exercises?state=all&limit=100&cursor=${UUID}`]);
    expect(screen.getByText("End of list")).toBeInTheDocument();
    expect(document.querySelectorAll("[data-template-id]")).toHaveLength(3);
  });

  it("re-links with the existing picker, and the row takes the answer", async () => {
    fetchMock.mockResolvedValueOnce(json(hevyLink({ hevy_template_id: "A1B2C3D4", hevy_title: "Treadmill", exercise_id: 31, exercise_name: "Dumbbell Curl", origin: "manual" })));
    renderList();
    await userEvent.click(within(row("A1B2C3D4")).getByRole("button", { name: "Change the link of Treadmill" }));
    const dialog = await screen.findByRole("dialog", { name: "Link Treadmill" });
    await userEvent.type(within(dialog).getByRole("searchbox"), "curl");
    await userEvent.click(within(dialog).getByRole("button", { name: /Dumbbell Curl/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls()).toEqual(['PUT /api/ts/v1/me/hevy/exercises/A1B2C3D4 {"exercise_id":31}']);
    expect(row("A1B2C3D4")).toHaveTextContent("In trainsync: Dumbbell Curl");
    expect(row("A1B2C3D4")).toHaveTextContent("Your choice");
    expect((await screen.findByTestId("toast")).textContent).toBe("Link saved. Your Hevy workouts are updated in the background.");
  });

  it("sets a link to not tracked with an explicit null, also for a template with a UUID", async () => {
    fetchMock.mockResolvedValueOnce(json({ ...ROWS[1]!, exercise_id: null, exercise_name: null, origin: "manual" }));
    renderList();
    await userEvent.click(within(row(UUID)).getByRole("button", { name: "Change the link of My Landmine Twist" }));
    const dialog = await screen.findByRole("dialog", { name: "Link My Landmine Twist" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Set to not tracked" }));
    await waitFor(() => expect(row(UUID)).toHaveTextContent("In trainsync: Not tracked"));
    expect(calls()).toEqual([`PUT /api/ts/v1/me/hevy/exercises/${UUID} {"exercise_id":null}`]);
  });

  it("keeps the sheet open with the message when the API refuses the exercise", async () => {
    fetchMock.mockResolvedValueOnce(json({ error: "exercise_not_found", detail: "exercise_not_found" }, 400));
    renderList();
    await userEvent.click(within(row("79D0BB3A")).getByRole("button", { name: "Change the link of Bench Press (Barbell)" }));
    const dialog = await screen.findByRole("dialog", { name: "Link Bench Press (Barbell)" });
    await userEvent.click(within(dialog).getByRole("button", { name: /Dumbbell Curl/ }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("That exercise is not available. Pick another one.");
    expect(screen.getByRole("dialog", { name: "Link Bench Press (Barbell)" })).toBe(dialog);
    expect(within(dialog).getByRole("button", { name: "Set to not tracked" })).toBeInTheDocument();
    expect(row("79D0BB3A")).toHaveTextContent("Matched from Hevy's library");
  });

  it.each([
    [{ total: 6, untracked: 2, created: 1, pending: 3 }, "untracked"],
    [{ total: 6, untracked: 0, created: 1, pending: 3 }, "created"],
    [{ total: 6, untracked: 0, created: 0, pending: 3 }, "pending"],
    [{ total: 6, untracked: 0, created: 0, pending: 0 }, "all"],
  ] as const)("starts with the first filter that has links: %o → %s", (counts, state) => {
    expect(defaultLinkState(counts)).toBe(state);
  });

  it.each(["en", "tr"] as const)("is axe-clean (%s)", async (lang) => {
    expect(
      await violations(
        <ToastProvider>
          <LinksList initialState="all" initial={hevyLinkPage(ROWS, "D1B2C3D4")} counts={COUNTS} exercises={[BENCH, CURL]} />
        </ToastProvider>,
        lang,
      ),
    ).toEqual([]);
  });
});

describe("Hevy exercise links page", () => {
  async function renderPage(state?: string, lang: Locale = "en") {
    locale.current = lang;
    const ui = await HevyLinksPage({ searchParams: Promise.resolve(state ? { state } : {}) });
    return renderWithIntl(<ToastProvider>{ui}</ToastProvider>, lang);
  }

  it("is not found while the server has Hevy off (spec item 7)", async () => {
    vi.mocked(hevyApi.connection).mockRejectedValue(new ApiError(404, "Not Found"));
    await expect(HevyLinksPage({ searchParams: Promise.resolve({}) })).rejects.toThrow(NOT_FOUND);
    expect(hevyApi.links).not.toHaveBeenCalled();
  });

  it("leads back to Connections without a connection", async () => {
    vi.mocked(hevyApi.connection).mockRejectedValue(new ApiError(404, "hevy_not_connected"));
    await renderPage();
    expect(screen.getByText("Hevy is not connected")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Connections" })).toHaveAttribute("href", "/me/connections");
    expect(hevyApi.links).not.toHaveBeenCalled();
  });

  it("says so when the connection cannot be read", async () => {
    vi.mocked(hevyApi.connection).mockRejectedValue(new ApiError(502, "down"));
    await renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load your Hevy connection");
  });

  it("opens on the first filter with links, or on the one in the URL", async () => {
    const { unmount } = await renderPage();
    expect(hevyApi.links).toHaveBeenLastCalledWith("untracked");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Hevy exercise links");
    expect(screen.getByRole("link", { name: "Connections" })).toHaveAttribute("href", "/me/connections");
    unmount();
    await renderPage("pending");
    expect(hevyApi.links).toHaveBeenLastCalledWith("pending");
    expect(screen.getByRole("radio", { name: "Made at first use (1)" })).toHaveAttribute("aria-checked", "true");
    await renderPage("bogus");
    expect(hevyApi.links).toHaveBeenLastCalledWith("untracked");
  });

  it.each(["en", "tr"] as const)("is axe-clean (%s)", async (lang) => {
    const { container } = await renderPage(undefined, lang);
    const { default: axe } = await import("axe-core");
    const result = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
    expect(result.violations.map((v) => v.id)).toEqual([]);
  });
});
