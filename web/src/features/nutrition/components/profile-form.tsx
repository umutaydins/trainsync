"use client";

import { Info } from "lucide-react";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Failure } from "@/components/ui/states";
import { isBackendDown } from "@/features/shell/components/load-failed";
import { ProfileFields } from "@/features/nutrition/components/profile-fields";
import { type ProfileField, type TargetKey, profileValues, restartTargets, targetsOf, toProfile } from "@/features/nutrition/profile";
import { saveProfile } from "@/features/nutrition/profile-save";
import type { Profile } from "@/features/nutrition/types";
import { useNutritionFormat } from "@/features/nutrition/use-nutrition-format";
import { put } from "@/lib/mutate";

const WEIGHT_MAX_KG = 500;
const CENTS = 100;

type Problem = "weightError" | { status: number };

const CONFLICT_KEY = { kcal_target: "conflict.kcal", protein_target_g: "conflict.protein" } as const;

/**
 * Profile and targets (`PUT /v1/nutrition/profile`, the same fields as the onboarding) and the
 * day's body weight. A target below the estimated basal rate is saved as entered; the page says so
 * as information, in the user's language. A target an approval changed since the form was opened is
 * never written back (`saveProfile`, P9.21).
 */
export function ProfileForm({ profile, date }: { profile: Profile | null; date: string }) {
  const t = useTranslations("nutrition.profile");
  const states = useTranslations("common.states");
  const fmt = useNutritionFormat();
  const router = useRouter();
  const [values, setValues] = useState(() => profileValues(profile));
  // The targets as the form last knew them from the server: what "left as it was" is measured against.
  const [opened, setOpened] = useState(() => targetsOf(profile));
  const [conflicts, setConflicts] = useState<{ key: TargetKey; value: number | null }[]>([]);
  const [invalid, setInvalid] = useState<ProfileField | null>(null);
  const [weight, setWeight] = useState(profile?.weight_kg != null ? String(profile.weight_kg) : "");
  const [belowBmr, setBelowBmr] = useState<number | null>(profile?.warning ? (profile.bmr_kcal ?? null) : null);
  const [hasNote, setHasNote] = useState(Boolean(profile?.warning));
  const [saved, setSaved] = useState<string | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState(false);
  const dayText = fmt.day(date);

  async function save(event: FormEvent) {
    event.preventDefault();
    const checked = toProfile(values);
    if (!checked.ok) return setInvalid(checked.field);
    setInvalid(null);
    setBusy(true);
    setProblem(null);
    setSaved(null);
    setConflicts([]);
    const result = await saveProfile(checked.body, opened);
    setBusy(false);
    if (result.kind === "conflict") {
      setValues(restartTargets(values, checked.body, opened, result.current));
      setOpened(result.current);
      return setConflicts(result.conflicts.map((key) => ({ key, value: result.current[key] })));
    }
    if (result.kind === "failed") return setProblem({ status: result.status });
    const data = result.profile;
    setOpened(targetsOf(data));
    setHasNote(Boolean(data.warning));
    setBelowBmr(data.bmr_kcal);
    setSaved(data.bmr_kcal === null ? t("saved") : t("savedWithBmr", { bmr: fmt.kcal(data.bmr_kcal) }));
    router.refresh();
  }

  async function saveWeight(event: FormEvent) {
    event.preventDefault();
    const kg = Number(weight.replace(",", "."));
    if (!Number.isFinite(kg) || kg <= 0 || kg >= WEIGHT_MAX_KG) return setProblem("weightError");
    setBusy(true);
    setProblem(null);
    const result = await put(`/v1/training/body-metrics/${date}`, { weight_kg: Math.round(kg * CENTS) / CENTS });
    setBusy(false);
    if (!result.ok) return setProblem({ status: result.status });
    setSaved(t("weightSaved", { date: dayText }));
    router.refresh();
  }

  return (
    <Card aria-labelledby="profile-title">
      <form onSubmit={(e) => void save(e)} className="flex flex-col gap-4" aria-labelledby="profile-title">
        <div>
          <h2 id="profile-title" className="text-lg font-bold tracking-tight">
            {t("title")}
          </h2>
          <p className="mt-1 text-sm text-muted">{t("body")}</p>
        </div>
        <ProfileFields values={values} invalid={invalid} onChange={setValues} />
        {conflicts.length > 0 ? (
          <div role="alert" className="flex flex-col gap-1 rounded-control bg-surface-2 p-3 text-sm font-medium" data-testid="profile-conflict">
            {conflicts.map(({ key, value }) => (
              <p key={key}>{value === null ? t(`${CONFLICT_KEY[key]}Removed`) : t(CONFLICT_KEY[key], { value: key === "kcal_target" ? fmt.kcal(value) : fmt.grams(value) })}</p>
            ))}
          </div>
        ) : null}
        <Button type="submit" className="self-start" disabled={busy}>
          {t("save")}
        </Button>
      </form>

      <form onSubmit={(e) => void saveWeight(e)} className="mt-5 flex items-end gap-2 border-t border-border pt-4">
        <Field label={t("weight", { date: dayText })} className="min-w-0 flex-1">
          <Input inputMode="decimal" value={weight} onChange={(e) => setWeight(e.target.value)} />
        </Field>
        <Button type="submit" variant="secondary" disabled={busy}>
          {t("saveWeight")}
        </Button>
      </form>

      {hasNote ? (
        <p role="note" className="mt-4 flex gap-2 rounded-control border border-border bg-surface-2 p-3 text-sm" data-testid="profile-note">
          <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-accent-ink" />
          <span>
            <span className="font-semibold">{t("note")}: </span>
            {t("belowBmr", { bmr: belowBmr === null ? "—" : fmt.kcal(belowBmr) })}
          </span>
        </p>
      ) : null}
      {problem ? (
        <div className="mt-4">
          <Failure
            title={t("notSaved")}
            message={typeof problem === "string" ? t(problem) : isBackendDown(problem.status) ? states("backendDown") : undefined}
          />
        </div>
      ) : null}
      <p role="status" className="mt-2 text-sm font-medium text-ok">
        {saved}
      </p>
    </Card>
  );
}
