"use client";

import { Copy } from "lucide-react";
import { useId } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";

/**
 * A value shown once in a read-only field with a copy button (select-all on focus as a fallback).
 * Like the admin's `CopyLink`, with its own failure text; the toast never repeats the value.
 */
export function CopyValue({ label, value }: { label: string; value: string }) {
  const t = useTranslations("hevy.webhook");
  const common = useTranslations("common.actions");
  const toast = useToast();
  const id = useId();

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      toast(common("copied"), "ok");
    } catch {
      toast(t("copyFailed"), "bad");
    }
  }

  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      <div className="flex gap-2">
        <Input id={id} readOnly value={value} className="min-w-0 font-mono" spellCheck={false} onFocus={(event) => event.target.select()} />
        <Button type="button" variant="primary" size="icon" aria-label={t("copyLabel", { label })} onClick={() => void copy()}>
          <Copy aria-hidden />
        </Button>
      </div>
    </div>
  );
}
