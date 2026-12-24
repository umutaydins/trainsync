import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ForgotPasswordPage from "@/app/forgot-password/page";
import LoginPage from "@/app/login/page";
import PrivacyPage from "@/app/privacy/page";
import ResetPasswordPage from "@/app/reset-password/page";
import TermsPage from "@/app/terms/page";
import { ResetForm } from "@/features/auth/components/reset-form";
import { SignOutButton } from "@/features/auth/components/sign-out-button";
import type { Locale } from "@/i18n/config";
import { OWNER_CONTACT_PLACEHOLDER } from "@/lib/env";
import { renderWithIntl } from "./support/intl";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next-intl/server", async () => {
  const { translatorFor: forLocale } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => forLocale(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/" }));

const NO_PARAMS = Promise.resolve({});

/** axe over a whole page (the auth layout brings its own landmarks). */
async function pageViolations(ui: ReactElement, lang: Locale = "en"): Promise<string[]> {
  const { container } = renderWithIntl(ui, lang);
  const result = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  return result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

describe("signed-out pages (P8.13)", () => {
  beforeEach(() => {
    locale.current = "en";
  });

  it("sign-in shows the reset notice and links the legal pages", async () => {
    renderWithIntl(await LoginPage({ searchParams: Promise.resolve({ reset: "1" }) }));
    expect(screen.getByRole("heading", { level: 1, name: "Back at it." })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Password changed.");
    expect(screen.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(screen.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
  });

  it("forgot password explains the owner's reset link", async () => {
    renderWithIntl(await ForgotPasswordPage());
    expect(screen.getByText(/Ask the owner for a reset link/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/login");
  });

  it("a reset page without a token says what is missing", async () => {
    renderWithIntl(await ResetPasswordPage({ searchParams: NO_PARAMS }));
    expect(screen.getByRole("alert")).toHaveTextContent("needs the reset link");
  });

  it.each<[string, () => Promise<ReactElement>]>([
    ["login", () => LoginPage({ searchParams: NO_PARAMS })],
    ["forgot password", () => ForgotPasswordPage()],
    ["reset password", () => ResetPasswordPage({ searchParams: Promise.resolve({ token: "t0k" }) })],
    ["privacy", () => PrivacyPage()],
    ["terms", () => TermsPage()],
  ])("%s has no axe violations", async (_name, page) => {
    expect(await pageViolations(await page())).toEqual([]);
  });
});

describe("reset form", () => {
  it("checks the confirmation, posts the token and goes to sign-in", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    renderWithIntl(<ResetForm token="t0k" />);
    await userEvent.type(screen.getByLabelText("New password"), "a brand new password");
    await userEvent.type(screen.getByLabelText("Repeat the new password"), "a different password");
    await userEvent.click(screen.getByRole("button", { name: "Save the new password" }));
    expect(screen.getByText("The passwords do not match.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    await userEvent.clear(screen.getByLabelText("Repeat the new password"));
    await userEvent.type(screen.getByLabelText("Repeat the new password"), "a brand new password");
    await userEvent.click(screen.getByRole("button", { name: "Save the new password" }));
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ token: "t0k", password: "a brand new password" });
    expect(router.push).toHaveBeenCalledWith("/login?reset=1");
  });

  it("says when the link is used up", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(new Response("{}", { status: 400 })));
    renderWithIntl(<ResetForm token="old" />, "tr");
    await userEvent.type(screen.getByLabelText("Yeni şifre"), "a brand new password");
    await userEvent.type(screen.getByLabelText("Yeni şifreyi tekrar yaz"), "a brand new password");
    await userEvent.click(screen.getByRole("button", { name: "Yeni şifreyi kaydet" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Bu sıfırlama bağlantısı geçersiz");
  });
});

describe("sign out", () => {
  it("posts to the logout route", () => {
    const { container } = renderWithIntl(<SignOutButton />, "tr");
    expect(container.querySelector("form")).toHaveAttribute("action", "/api/auth/logout");
    expect(screen.getByRole("button", { name: /Çıkış|Oturumu kapat/ })).toHaveAttribute("type", "submit");
  });
});

describe("legal pages", () => {
  it.each<["en" | "tr", string, string]>([
    ["en", "Your Strava data", "Not medical advice"],
    ["tr", "Strava verilerin", "Tıbbi tavsiye değildir"],
  ])("render in %s with the contact address", async (lang, privacyHeading, termsHeading) => {
    locale.current = lang;
    vi.stubEnv("OWNER_CONTACT_EMAIL", "");
    const privacy = renderWithIntl(await PrivacyPage(), lang);
    expect(screen.getByRole("heading", { level: 2, name: new RegExp(privacyHeading) })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: OWNER_CONTACT_PLACEHOLDER })).toHaveAttribute(
      "href",
      `mailto:${OWNER_CONTACT_PLACEHOLDER}`,
    );
    privacy.unmount();
    vi.stubEnv("OWNER_CONTACT_EMAIL", "me@trainsync.example");
    renderWithIntl(await TermsPage(), lang);
    expect(screen.getByRole("heading", { level: 2, name: new RegExp(termsHeading) })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "me@trainsync.example" })).toBeInTheDocument();
  });

  it.each<["en" | "tr", string, string[]]>([
    [
      "en",
      "Your Hevy data",
      [
        "If you connect Hevy: your Hevy workouts as Hevy sent them",
        "your Hevy API key, which is stored encrypted",
        "reads your Hevy workouts, your exercise templates and your body measurements",
        "keeps only a hash of its secret",
        "Those routines stay in your Hevy account: Hevy does not let trainsync delete them.",
        "The key is deleted at once; then your imported Hevy workouts and their sets, the exercise links, the routine mapping and the body measurements from Hevy are deleted from trainsync.",
        "The exercises the sync made for you stay, and nothing is deleted in your Hevy account.",
        "A body measurement from Hevy that you delete in trainsync comes back with the next read while Hevy still holds it",
        "workouts imported from Strava or Hevy included, are sent to Anthropic's Claude API, an AI provider",
      ],
    ],
    [
      "tr",
      "Hevy verilerin",
      [
        "Hevy'yi bağlarsan: Hevy antrenmanların",
        "şifreli saklanan Hevy API anahtarın",
        "Hevy antrenmanlarını, egzersiz şablonlarını ve vücut ölçümlerini",
        "anahtarın yalnızca bir özetini (hash) saklar",
        "Bu rutinler Hevy hesabında kalır",
        "Anahtar hemen silinir",
        "Eşitlemenin senin için oluşturduğu egzersizler kalır ve Hevy hesabında hiçbir şey silinmez.",
        "bir sonraki okumada geri gelir",
        "Strava'dan ya da Hevy'den aktarılan antrenmanlar dahil",
      ],
    ],
  ])("privacy in %s says what Hevy data is read, kept and removed (scope item 5)", async (lang, heading, sentences) => {
    locale.current = lang;
    renderWithIntl(await PrivacyPage(), lang);
    expect(screen.getByRole("heading", { level: 2, name: heading })).toBeInTheDocument();
    const text = document.body.textContent ?? "";
    for (const sentence of sentences) expect(text, sentence).toContain(sentence);
  });

  it.each<["en" | "tr", string, string[]]>([
    [
      "en",
      "December 20, 2026",
      [
        "the changes the weekly review proposes for your program and your targets, what became of each, and the note you write when you reject one.",
        "programs and their earlier versions",
        "your body weight and the other body measurements you enter or connect, and your goals.",
        "If you send data from Apple Health with an iOS Shortcut: your weight, body fat, lean body mass, height and resting heart rate, each with the name of the device or app that measured it (where the Shortcut sends one), and your steps and active energy as one total a day. Of your health token only a fingerprint is kept.",
        "for a draft, the text you write and the plan of your active program (its goal, the weekdays, and each exercise with its muscle, equipment, sets, rep range and rest) go to Anthropic's Claude API",
        "for an explanation of a proposal for your program, its reasons and numbers, a strength goal among them, with the exercises it names and the weights you lifted, where it has any.",
        "Your body weight, the names you gave and anything about your food are never sent; an explanation of your calorie and protein targets sends nothing.",
        "Anthropic keeps what it receives for up to 30 days, longer when it flags it under its usage policy.",
        "If you link Telegram: the id of your chat with the bot. What you write to the bot and what it sends you pass through Telegram, whose servers can read a bot's messages:",
        "the weekly message with your trend weight and your goals, and the proposals for your program and for your calorie and protein targets with the estimate of what you burn.",
      ],
    ],
    [
      "tr",
      "20 Aralık 2026",
      [
        "haftalık değerlendirmenin programın ve hedeflerin için önerdiği değişiklikler, her birine ne olduğu ve birini reddederken yazdığın not.",
        "programlar ve önceki sürümleri",
        "kilon ve girdiğin ya da bağladığın diğer vücut ölçümlerin, ve hedeflerin.",
        "Apple Health'ten bir iOS kestirmesiyle veri gönderirsen:",
        "her biri onu ölçen cihazın ya da uygulamanın adıyla (kestirme bu adı gönderdiğinde), ve adımların ile aktif enerjin günde birer toplam olarak.",
        "Sağlık anahtarından yalnızca bir parmak izi saklanır.",
        "bir taslak için yazdığın metin ve aktif programının planı",
        "Kilon, verdiğin adlar ve beslenmenle ilgili hiçbir şey gönderilmez; kalori ve protein hedeflerinin açıklaması hiçbir şey göndermez.",
        "Anthropic aldığını 30 güne kadar, kullanım politikasına göre işaretlerse daha uzun süre saklar.",
        "Telegram'ın sunucuları bir botun mesajlarını okuyabilir",
        "programın ile kalori ve protein hedeflerin için öneriler, ne kadar yaktığının tahminiyle birlikte.",
      ],
    ],
  ])("privacy in %s names the proposals, the health data and what goes to Anthropic and through Telegram (P9.21, item 9)", async (lang, updated, sentences) => {
    locale.current = lang;
    renderWithIntl(await PrivacyPage(), lang);
    const text = document.body.textContent ?? "";
    expect(text).toContain(updated);
    for (const sentence of sentences) expect(text, sentence).toContain(sentence);
    // The old sentence on Telegram ("so it can message you") is gone: it named the chat's id alone.
    expect(text).not.toMatch(/so it can message you|böylece bot sana yazabilir/);
  });

  it.each<["en" | "tr", string, string, string, string, string[]]>([
    [
      "en",
      "December 20, 2026",
      "What is stored",
      "If you import the export of the Health app: of the whole file trainsync takes only your weight, body fat, lean body mass, height and resting heart rate, each with the name of the device or app that recorded it (where the file names one), and your steps and active energy as one total a day; nothing else the file holds is kept.",
      "Your Apple Health export",
      [
        "You can import the export of the Health app in Me → Apple Health.",
        "The file itself is kept on the server only while it is uploaded, waits to be read and is read.",
        "It is in none of trainsync's backups.",
        "It is deleted when the import ends, however it ends: read to its end, stopped by a fault, or cancelled by you.",
        "An upload left unfinished stops 24 hours after its start; a job that runs every ten minutes then ends the import and deletes its file.",
        "Deleting your account cancels an import that has not ended and deletes its file at once.",
        "Of each import a record is kept for 30 days after it ended: its size, its times, its state and the counts of what it stored and left out, never a value, a date or a name from the file.",
        "The export of your data holds it for as long.",
        "Of the upload's token only a fingerprint is kept, and only until the import ends.",
        "Deleting your account deletes these records too.",
      ],
    ],
    [
      "tr",
      "20 Aralık 2026",
      "Neler saklanıyor",
      "Sağlık uygulamasının dışa aktarımını içe aktarırsan: dosyanın tamamından trainsync yalnızca kilonu, yağ oranını, yağsız kütleni, boyunu ve dinlenik nabzını, her biri onu kaydeden cihazın ya da uygulamanın adıyla (dosya bu adı verdiğinde), ve adımlarını ile aktif enerjini günde birer toplam olarak alır; dosyanın içerdiği başka hiçbir şey saklanmaz.",
      "Apple Health dışa aktarımın",
      [
        "Sağlık uygulamasının dışa aktarımını Ben → Apple Health bölümünden içe aktarabilirsin.",
        "Dosyanın kendisi sunucuda yalnızca yüklenirken, okunmayı beklerken ve okunurken tutulur.",
        "trainsync'in hiçbir yedeğinde yer almaz.",
        "Dosya, içe aktarma nasıl biterse bitsin, bitince silinir: sonuna kadar okunduğunda, bir hatayla durduğunda ya da sen iptal ettiğinde.",
        "Yarım bırakılan bir yükleme, başlangıcından 24 saat sonra durur; ardından on dakikada bir çalışan bir iş içe aktarmayı sona erdirir ve dosyasını siler.",
        "Hesabını silmek, bitmemiş bir içe aktarmayı iptal eder ve dosyasını hemen siler.",
        "Her içe aktarmanın bir kaydı, bittikten sonra 30 gün tutulur: boyutu, zamanları, durumu ve neyi saklayıp neyi dışarıda bıraktığının sayıları; dosyadan hiçbir değer, tarih ya da ad değil.",
        "Verilerinin dışa aktarımı da onu bu süre boyunca içerir.",
        "Yükleme anahtarından yalnızca bir parmak izi saklanır, o da yalnızca içe aktarma bitene kadar.",
        "Hesabını silmek bu kayıtları da siler.",
      ],
    ],
  ])(
    "privacy in %s names the import of a Health export: what it takes, keeps and deletes (P9.20, Fixed 7)",
    async (lang, updated, storedHeading, item, heading, sentences) => {
      locale.current = lang;
      renderWithIntl(await PrivacyPage(), lang);
      expect(document.body.textContent, "the date of the last change").toContain(updated);
      // What the import takes is an item of its own in the list of what is stored, whole.
      const stored = within(screen.getByRole("region", { name: storedHeading }));
      expect(stored.getAllByRole("listitem").map((li) => li.textContent)).toContain(item);
      // What it keeps and deletes is in its own section, each sentence whole.
      const text = screen.getByRole("region", { name: heading }).textContent ?? "";
      for (const sentence of sentences) expect(text, sentence).toContain(sentence);
    },
  );

  it.each<[string, () => Promise<ReactElement>]>([
    ["privacy", () => PrivacyPage()],
    ["terms", () => TermsPage()],
  ])("Turkish %s has no axe violations", async (_name, page) => {
    locale.current = "tr";
    expect(await pageViolations(await page(), "tr")).toEqual([]);
  });
});

