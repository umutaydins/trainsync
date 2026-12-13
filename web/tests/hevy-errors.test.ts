// @vitest-environment node
import { describe, expect, it } from "vitest";

import { hevyErrorKey, type HevyErrorKey } from "@/features/hevy/errors";
import { connectionState } from "@/features/hevy/state";
import { SKIP_REASONS } from "@/features/hevy/types";
import enHevy from "@/i18n/messages/en/hevy.json";
import trHevy from "@/i18n/messages/tr/hevy.json";
import { hevyConnection } from "./support/hevy-fixtures";

describe("Hevy error codes (R3, P9.12's B3)", () => {
  // [status, error as the BFF passes it, message key]
  const TABLE: [number, string, HevyErrorKey][] = [
    [422, "invalid_key", "invalidKey"],
    [422, "invalid_request", "invalidRequest"],
    [404, "hevy_not_connected", "notConnected"],
    [409, "hevy_account_taken", "accountTaken"],
    [409, "hevy_account_differs", "accountDiffers"],
    [409, "hevy_disconnecting", "disconnecting"],
    [503, "hevy_unavailable", "unavailable"],
    [404, "hevy_link_not_found", "linkNotFound"],
    [400, "exercise_not_found", "exerciseNotFound"],
    [404, "Not Found", "off"],
    [0, "network error", "backendDown"],
    [502, "The trainsync backend is not answering", "backendDown"],
    [504, "trainsync API error (504)", "backendDown"],
    [404, "not found", "failed"],
    [500, "trainsync API error (500)", "failed"],
    [409, "toString", "failed"],
  ];

  it.each(TABLE)("%i %s → %s", (status, error, key) => {
    expect(hevyErrorKey({ status, error })).toBe(key);
  });

  it("has every message in both languages", () => {
    for (const [, , key] of TABLE) {
      if (key === "backendDown") continue;
      expect(enHevy.errors[key], key).toBeTruthy();
      expect(trHevy.errors[key], key).toBeTruthy();
    }
    for (const reason of SKIP_REASONS) {
      expect(enHevy.skipped.reasons[reason], reason).toBeTruthy();
      expect(trHevy.skipped.reasons[reason], reason).toBeTruthy();
    }
  });
});

describe("connectionState (R5: Hevy off or not connected)", () => {
  it("is connected with an answer", () => {
    const connection = hevyConnection();
    expect(connectionState({ ok: true, data: connection })).toEqual({ kind: "connected", connection });
  });

  it("is none only for the API's hevy_not_connected", () => {
    expect(connectionState({ ok: false, status: 404, error: "hevy_not_connected" })).toEqual({ kind: "none" });
  });

  it("is off for the API's plain 404 while Hevy is turned off", () => {
    expect(connectionState({ ok: false, status: 404, error: "Not Found" })).toEqual({ kind: "off" });
  });

  it.each([
    [502, "The trainsync backend is not answering"],
    [500, "hevy_not_connected"],
    [0, "network error"],
  ])("is failed for %i %s", (status, error) => {
    expect(connectionState({ ok: false, status, error })).toEqual({ kind: "failed" });
  });
});
