import type { Metadata } from "next";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { Failure } from "@/components/ui/states";
import { GoalsManager } from "@/features/progress/components/goals-manager";
import { loadGoals } from "@/features/progress/load-goals";
import { trainingApi } from "@/features/training/api";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("progress.goals");
  return { title: t("title") };
}

/** `/progress/goals` (P9.8, spec item 2): every goal with its bar; make, change, end and delete them. */
export default async function GoalsPage() {
  const t = await getTranslations("progress.goals");
  const [goals, exercises] = await Promise.all([loadGoals(false), load(trainingApi.exercises)]);
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-5">
      <Link
        href="/progress"
        className="-ml-2 inline-flex h-touch items-center gap-1.5 self-start rounded-control px-2 text-sm font-semibold text-muted hover:text-text"
      >
        <ArrowLeft aria-hidden className="size-4" />
        {t("back")}
      </Link>
      <PageTitle title={t("title")} subtitle={t("subtitle")} />
      {goals.ok ? (
        <GoalsManager cards={goals.data} exercises={exercises.ok ? exercises.data.items : null} />
      ) : (
        <Failure title={t("loadFailed")} message={goals.error} />
      )}
    </div>
  );
}
