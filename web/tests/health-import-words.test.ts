import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { IMPORT_GUIDE_URL } from "@/features/health/types";
import {
  BFF_REFUSALS,
  FAULT_KEEPS,
  IMPORT_FAULTS,
  IMPORT_STATES,
  LEFT_OUT_CODES,
  MAX_SAMPLES,
  MAX_SOURCES,
  NO_ROOM_RETRY_S,
  OPENS_PER_DAY,
  OPENS_WINDOW_MS,
  REFUSAL_KEYS,
  SAMPLE_KINDS,
  STATE_KEYS,
  TOTAL_KINDS,
  faultKey,
  keepsKey,
  leftOutKey,
  nextOpenAt,
  refusalOf,
  type BffRoute,
} from "@/features/health/upload/words";
import type { Locale } from "@/i18n/config";
import { MESSAGES } from "./support/intl";

/**
 * Every code of the API's four lists has words in both languages, and what the words claim rests on
 * the API as built (P9.20, brief Fixed 5; Gate 1, A2 and A3): the lists come from `docs/openapi.json`
 * whatever their length, what a fault keeps from the guide's table, which `test_import_guide.py` holds
 * to the API's `FAULT_TEXTS`, and the numbers from the document and the guide.
 */
interface Operation {
  responses: Record<
    string,
    {
      description?: string;
      headers?: Record<string, { description?: string }>;
      content?: Record<string, { examples?: Record<string, { value?: { code?: string } }> }>;
    }
  >;
}
interface Doc {
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, { enum?: string[]; description?: string; properties?: Record<string, { exclusiveMinimum?: number }> }> };
}

const DOC = JSON.parse(readFileSync(join(process.cwd(), "..", "docs", "openapi.json"), "utf8")) as Doc;
const GUIDE = readFileSync(join(process.cwd(), "..", "docs", "apple-health-import.md"), "utf8");

function listOf(name: string): string[] {
  const values = DOC.components.schemas[name]?.enum;
  if (!values) throw new Error(`no enum ${name} in the API document`);
  return values;
}

function words(locale: Locale, key: string): unknown {
  return key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], MESSAGES[locale].health.import);
}

/** The rows of the guide's table that follows `heading`, as `code → text`. */
function guideTable(heading: string): Map<string, string> {
  const start = GUIDE.indexOf(heading);
  if (start < 0) throw new Error(`no ${heading} in the guide`);
  const rows = new Map<string, string>();
  let inTable = false;
  for (const line of GUIDE.slice(start + heading.length).split("\n")) {
    if (!inTable) {
      // The rows start after the table's `| --- |` line.
      inTable = line.startsWith("| ---");
      continue;
    }
    const match = /^\| `([a-z_0-9]+)` \| (.+) \|$/.exec(line);
    if (!match) break;
    rows.set(match[1]!, match[2]!);
  }
  return rows;
}

const LOCALES = ["en", "tr"] as const;

describe("every code of the API has words in en and tr (Fixed 5, A3)", () => {
  it("knows the four lists in the document's order, whatever their length", () => {
    expect(IMPORT_STATES).toEqual(listOf("ImportState"));
    expect(IMPORT_FAULTS).toEqual(listOf("ImportFault"));
    expect(LEFT_OUT_CODES).toEqual(listOf("LeftOutCode"));
    expect(Object.keys(REFUSAL_KEYS)).toEqual(listOf("RefusalCode"));
    expect([listOf("RefusalCode").length, listOf("ImportFault").length, listOf("LeftOutCode").length, listOf("ImportState").length]).toEqual([
      10, 15, 9, 7,
    ]);
    expect(SAMPLE_KINDS).toEqual(listOf("MeasurementKind"));
    expect(TOTAL_KINDS).toEqual(listOf("TotalKind"));
  });

  it.each(LOCALES)("%s: a state, a refusal, a fault, what it keeps, a left-out code and a kind each have a text", (locale) => {
    const keys = [
      ...listOf("ImportState").map((state) => STATE_KEYS[state as keyof typeof STATE_KEYS]),
      ...listOf("RefusalCode").flatMap((code) => REFUSAL_KEYS[code as keyof typeof REFUSAL_KEYS] ?? [`(none for ${code})`]),
      ...listOf("ImportFault").flatMap((fault) => [
        faultKey(fault as (typeof IMPORT_FAULTS)[number]),
        ...[false, true].map((countsShown) => keepsKey(fault as (typeof IMPORT_FAULTS)[number], countsShown)),
      ]),
      ...listOf("LeftOutCode").map((code) => leftOutKey(code as (typeof LEFT_OUT_CODES)[number])),
      ...[...listOf("MeasurementKind"), ...listOf("TotalKind")].map((kind) => `kinds.${kind}`),
    ];
    for (const key of keys) {
      const text = words(locale, key);
      expect(typeof text === "string" && text.length > 0, `health.import.${key} in ${locale}`).toBe(true);
    }
  });

  it.each(LOCALES)("%s: the words that take a time, a count or a bound name it", (locale) => {
    for (const key of ["refusal.too_many_imports", "refusal.no_room", "refusal.no_room_piece", "state.done", "resume"]) {
      expect(words(locale, key), key).toContain("{time}");
    }
    for (const code of LEFT_OUT_CODES) expect(words(locale, leftOutKey(code)), code).toContain("{count, number}");
    for (const code of ["too_many_sources", "too_many_samples"] as const) {
      expect(words(locale, leftOutKey(code)), code).toContain("{max, number}");
    }
  });
});

describe("what each fault keeps is what the API's text says (C1 of P9.3)", () => {
  const table = guideTable("### Why an import failed");

  it("reads every fault of the document from the guide's table", () => {
    expect([...table.keys()]).toEqual(listOf("ImportFault"));
  });

  it.each(listOf("ImportFault"))("%s", (fault) => {
    const text = table.get(fault) ?? "";
    const keeps = FAULT_KEEPS[fault as keyof typeof FAULT_KEEPS];
    // The document names the system's faults: "the file, or the system (the last two)".
    expect(DOC.components.schemas.ImportFault?.description).toContain("the system (the last two)");
    const system = listOf("ImportFault").slice(-2).includes(fault);
    const samples = text.includes("The samples read before the fault are stored");
    expect(keeps).toBe(system ? "stopped" : samples ? "samples" : "nothing");
  });

  it.each(LOCALES)("%s: the words of each class say what the API's text says", (locale) => {
    const samples = String(words(locale, "keeps.samples"));
    const nothing = String(words(locale, "keeps.nothing"));
    if (locale === "en") {
      expect(samples).toBe("The samples read before the fault are stored; no total of a day is.");
      expect(nothing).toBe("Nothing of this file was stored.");
    }
    expect(samples).not.toBe(nothing);
  });
});

describe("each refusal status of the three BFF routes is one code of the API document (A2)", () => {
  const ROUTES: Record<BffRoute, [string, string]> = {
    open: ["/v1/me/apple-health/imports", "post"],
    cancel: ["/v1/me/apple-health/imports/{import_id}", "delete"],
    token: ["/v1/me/apple-health/imports/{import_id}/token", "post"],
  };

  it.each(Object.entries(ROUTES))("%s", (route, [path, method]) => {
    const operation = DOC.paths[path]?.[method];
    if (!operation) throw new Error(`no ${method} ${path} in the API document`);
    const documented: Record<string, string> = {};
    for (const [status, response] of Object.entries(operation.responses)) {
      const examples = Object.values(response.content?.["application/json"]?.examples ?? {});
      const codes = new Set(examples.map((example) => example.value?.code).filter((code): code is string => typeof code === "string"));
      if (codes.size === 0) continue;
      expect(codes.size, `${method} ${path} ${status} has one code`).toBe(1);
      documented[status] = [...codes][0]!;
    }
    const mapped = Object.fromEntries(Object.entries(BFF_REFUSALS[route as BffRoute]).map(([status, code]) => [status, code]));
    expect(mapped).toEqual(documented);
    for (const [status, code] of Object.entries(documented)) expect(refusalOf(route as BffRoute, Number(status))).toBe(code);
    expect(refusalOf(route as BffRoute, 404)).toBeNull();
  });

  it("an open of 0 bytes is the 422 of an empty file", () => {
    expect(DOC.components.schemas.ImportOpenIn?.properties?.size?.exclusiveMinimum).toBe(0);
    expect(refusalOf("open", 422)).toBeNull();
  });
});

describe("the numbers the words name rest on the API", () => {
  it("no_room: Retry-After is an hour", () => {
    const open = DOC.paths["/v1/me/apple-health/imports"]?.post?.responses["503"];
    const piece = DOC.paths["/v1/health/imports/{import_id}/pieces/{offset}"]?.put?.responses["503"];
    expect(NO_ROOM_RETRY_S).toBe(3600);
    expect(open?.headers?.["Retry-After"]?.description).toBe(`\`${NO_ROOM_RETRY_S}\`: an hour`);
    expect(piece?.headers?.["Retry-After"]?.description).toContain(`\`${NO_ROOM_RETRY_S}\`, an hour`);
  });

  it("too_many_imports: three imports in 24 hours", () => {
    const refused = DOC.paths["/v1/me/apple-health/imports"]?.post?.responses["429"];
    expect(OPENS_PER_DAY).toBe(3);
    expect(OPENS_WINDOW_MS).toBe(86_400_000);
    expect(refused?.description).toBe(`You opened ${OPENS_PER_DAY} imports in the last 24 hours`);
    expect(refused?.headers?.["Retry-After"]?.description).toBe("Seconds until the oldest of those is 24 hours old");
    for (const locale of LOCALES) expect(String(words(locale, "refusal.too_many_imports_later"))).toMatch(locale === "en" ? /three imports .* 24 hours/ : /24 saatte en çok üç/);
  });

  it("the bounds of two left-out codes are the guide's", () => {
    const table = guideTable("| `left_out` | Why records were not stored |");
    expect([...table.keys()]).toEqual(listOf("LeftOutCode"));
    expect(MAX_SOURCES).toBe(1000);
    expect(MAX_SAMPLES).toBe(500000);
    expect(table.get("too_many_sources")).toContain(`more than ${MAX_SOURCES.toLocaleString("en")} sources`);
    expect(table.get("too_many_sources")).toContain(`after the first ${MAX_SOURCES.toLocaleString("en")}`);
    expect(table.get("too_many_samples")).toContain(`after the first ${MAX_SAMPLES.toLocaleString("en")} of a file`);
  });

  it("the next open is 24 hours after the third newest open of the last 24 hours, the API's rule", () => {
    const now = Date.parse("2026-12-20T12:00:00Z");
    const list = ["2026-12-20T11:00:00Z", "2026-12-20T08:00:00Z", "2026-12-19T15:30:00Z", "2026-12-19T13:00:00Z", "2026-12-18T09:00:00Z"];
    expect(nextOpenAt(list, now)).toBe(Date.parse("2026-12-20T15:30:00Z"));
    // Newest first or not: the order of the list does not decide it.
    expect(nextOpenAt([...list].reverse(), now)).toBe(Date.parse("2026-12-20T15:30:00Z"));
    // One opened more than 24 hours ago does not count.
    expect(nextOpenAt(["2026-12-20T11:00:00Z", "2026-12-20T08:00:00Z", "2026-12-19T11:59:00Z"], now)).toBeNull();
    expect(nextOpenAt([], now)).toBeNull();
  });

  it("the link to the guide opens its section on making the file", () => {
    const [, anchor] = IMPORT_GUIDE_URL.split("#");
    const headings = GUIDE.split("\n")
      .filter((line) => line.startsWith("## "))
      .map((line) =>
        line
          .slice(3)
          .toLowerCase()
          .replace(/[^a-z0-9 -]/g, "")
          .replace(/ /g, "-"),
      );
    expect(headings).toContain(anchor);
    expect(anchor).toMatch(/^3-make-the-file/);
  });
});
