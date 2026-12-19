import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { proposalsApi } from "@/features/proposals/api";
import { LoadFailed } from "@/features/shell/components/load-failed";
import { trainingApi } from "@/features/training/api";
import { ProgramBuilder } from "@/features/training/components/program-builder";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("training.programs");
  return { title: t("title") };
}

export default async function ProgramsPage() {
  const t = await getTranslations("training.programs");
  const [programs, exercises, pending] = await Promise.all([
    load(() => trainingApi.programs()),
    load(() => trainingApi.exercises()),
    load(proposalsApi.pending),
  ]);
  // A program a proposal waits for gets a note; without the read, none does.
  const waiting = pending.ok ? pending.data.items.flatMap((p) => (p.kind === "program" && p.program_id != null ? [p.program_id] : [])) : [];
  return (
    <>
      <PageTitle title={t("title")} subtitle={t("subtitle")} />
      {programs.ok ? (
        <ProgramBuilder initial={programs.data.items} exercises={exercises.ok ? exercises.data.items : []} waiting={waiting} />
      ) : (
        <LoadFailed title={t("loadFailed")} status={programs.status} />
      )}
    </>
  );
}
