"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { ProfileFields } from "@/features/nutrition/components/profile-fields";
import { type ProfileField, type TargetKey, profileValues, restartTargets, targetsOf, toProfile } from "@/features/nutrition/profile";
import { saveProfile } from "@/features/nutrition/profile-save";
import { useNutritionFormat } from "@/features/nutrition/use-nutrition-format";
import type { Profile } from "@/features/nutrition/types";
import { SaveButton, StepFrame, type StepProps, useSave } from "@/features/onboarding/components/step-frame";

/**
 * Nutrition profile for the basal-rate estimate → `PUT /v1/nutrition/profile` (the Food page's fields).
 * "Set up again" opens it with the existing profile, so it saves as Food does: a target an approval
 * changed since it was opened is never written back (`saveProfile`, P9.21).
 */
export function ProfileStep({ onNext, profile }: StepProps & { profile: Profile | null }) {
  const t = useTranslations("onboarding.profile");
  const words = useTranslations("nutrition.profile.conflict");
  const fmt = useNutritionFormat();
  const [values, setValues] = useState(() => profileValues(profile));
  const [opened, setOpened] = useState(() => targetsOf(profile));
  const [conflicts, setConflicts] = useState<{ key: TargetKey; value: number | null }[]>([]);
  const [invalid, setInvalid] = useState<ProfileField | null>(null);
  const { busy, failed, run } = useSave(onNext);

  const save = () => {
    const checked = toProfile(values);
    if (!checked.ok) return setInvalid(checked.field);
    setInvalid(null);
    setConflicts([]);
    void run(async () => {
      const result = await saveProfile(checked.body, opened);
      if (result.kind !== "conflict") return result.kind === "saved";
      setValues(restartTargets(values, checked.body, opened, result.current));
      setOpened(result.current);
      setConflicts(result.conflicts.map((key) => ({ key, value: result.current[key] })));
      return false;
    });
  };

  return (
    <StepFrame title={t("title")} body={t("body")} error={failed && conflicts.length === 0} action={<SaveButton busy={busy} onClick={save} />}>
      <ProfileFields values={values} invalid={invalid} onChange={setValues} />
      {conflicts.length > 0 ? (
        <div role="alert" className="flex flex-col gap-1 rounded-control bg-surface-2 p-3 text-sm font-medium" data-testid="profile-conflict">
          {conflicts.map(({ key, value }) => {
            const which = key === "kcal_target" ? "kcal" : "protein";
            return <p key={key}>{value === null ? words(`${which}Removed`) : words(which, { value: key === "kcal_target" ? fmt.kcal(value) : fmt.grams(value) })}</p>;
          })}
        </div>
      ) : null}
    </StepFrame>
  );
}
