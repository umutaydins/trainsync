"use client";

import { KeyRound } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useHevyError } from "@/features/hevy/errors";
import type { HevyConnection, HevyKeyIn } from "@/features/hevy/types";
import { put } from "@/lib/mutate";

/**
 * The Hevy API key field and its button (`PUT /v1/me/hevy`). The key is held only while it is typed:
 * submitting copies it into the request body and empties the field in the same handler, before the
 * request goes out, so neither the DOM nor the state holds it once the request has started, whatever
 * the answer (R1). The input has no `name`, so a submit before hydration sends nothing and the key
 * cannot end up in a URL; nothing is written to the browser's storage.
 */
export function ConnectForm({
  replace = false,
  onConnected,
}: {
  /** "Enter a new key" for a connection whose key Hevy refused. */
  replace?: boolean;
  onConnected: (connection: HevyConnection, created: boolean) => void;
}) {
  const t = useTranslations("hevy.connect");
  const message = useHevyError();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || value.trim() === "") return;
    const body: HevyKeyIn = { api_key: value };
    setValue("");
    setBusy(true);
    setError(null);
    const result = await put<HevyConnection>("/v1/me/hevy", body);
    setBusy(false);
    if (result.ok && result.data) return onConnected(result.data, result.status === 201);
    if (!result.ok) setError(message(result));
  }

  return (
    <form className="flex flex-col gap-3" onSubmit={(event) => void submit(event)} noValidate>
      <Field label={replace ? t("newKeyLabel") : t("keyLabel")} hint={t("keyHint")} error={error ?? undefined}>
        <Input
          type="password"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          disabled={busy}
        />
      </Field>
      <Button type="submit" className="self-start" disabled={busy || value.trim() === ""}>
        <KeyRound aria-hidden />
        {busy ? t("connecting") : replace ? t("saveKey") : t("connect")}
      </Button>
    </form>
  );
}
