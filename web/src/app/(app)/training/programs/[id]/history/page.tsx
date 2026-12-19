import type { Metadata } from "next";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { LoadFailed } from "@/features/shell/components/load-failed";
import { trainingApi } from "@/features/training/api";
import { ProgramHistory } from "@/features/training/components/program-history";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

const ID = /^\d{1,9}$/;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("training.versions");
  return { title: t("title") };
}

/** `/training/programs/[id]/history` (P9.8, spec items 3 and 7): a program's versions, their changes and the way back. */
export default async function ProgramHistoryPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: raw } = await params;
  if (!ID.test(raw)) notFound();
  const id = Number(raw);
  const t = await getTranslations("training.versions");
  const [program, versions] = await Promise.all([load(() => trainingApi.program(id)), load(() => trainingApi.versions(id))]);
  if ((!program.ok && program.status === 404) || (!versions.ok && versions.status === 404)) notFound();
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-5">
      <Link
        href="/training/programs"
        className="-ml-2 inline-flex h-touch items-center gap-1.5 self-start rounded-control px-2 text-sm font-semibold text-muted hover:text-text"
      >
        <ArrowLeft aria-hidden className="size-4" />
        {t("back")}
      </Link>
      <PageTitle title={t("title")} subtitle={program.ok ? program.data.name : undefined} />
      {program.ok && versions.ok ? (
        <ProgramHistory program={program.data} initial={versions.data} />
      ) : (
        <LoadFailed title={t("loadFailed")} status={program.ok ? (versions.ok ? 500 : versions.status) : program.status} />
      )}
    </div>
  );
}
