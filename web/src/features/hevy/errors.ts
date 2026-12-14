import { useTranslations } from "next-intl";

/**
 * The Hevy routes' error codes (`detail`, passed on by the BFF as `error`) and their message keys
 * under `hevy.errors`. The API document gives most of them only in words; the source is
 * `src/trainsync/modules/hevy/schemas.py`.
 */
const CODES = {
  invalid_key: "invalidKey",
  invalid_request: "invalidRequest",
  hevy_not_connected: "notConnected",
  hevy_account_taken: "accountTaken",
  hevy_account_differs: "accountDiffers",
  hevy_disconnecting: "disconnecting",
  hevy_unavailable: "unavailable",
  hevy_link_not_found: "linkNotFound",
  exercise_not_found: "exerciseNotFound",
} as const;

/** What the API says for every Hevy route while the server has Hevy turned off. */
export const HEVY_OFF = "Not Found";

export type HevyErrorKey = (typeof CODES)[keyof typeof CODES] | "off" | "backendDown" | "failed";

/** A failed Hevy request (`mutate` or `bffGet`; status 0: no answer) → its message key. */
export function hevyErrorKey({ status, error }: { status: number; error: string }): HevyErrorKey {
  if (Object.hasOwn(CODES, error)) return CODES[error as keyof typeof CODES];
  if (status === 404 && error === HEVY_OFF) return "off";
  if (status === 0 || status === 502 || status === 504) return "backendDown";
  return "failed";
}

/** The message of a failed Hevy request, in the user's language. */
export function useHevyError(): (failure: { status: number; error: string }) => string {
  const t = useTranslations("hevy.errors");
  const states = useTranslations("common.states");
  return (failure) => {
    const key = hevyErrorKey(failure);
    return key === "backendDown" ? states("backendDown") : t(key);
  };
}
