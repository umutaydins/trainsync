import type { Metadata } from "next";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { Empty, Failure } from "@/components/ui/states";
import { hevyApi } from "@/features/hevy/api";
import { LinksList, defaultLinkState } from "@/features/hevy/components/links-list";
import { connectionState } from "@/features/hevy/state";
import { isLinkState } from "@/features/hevy/types";
import { trainingApi } from "@/features/training/api";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("hevy.links");
  return { title: t("title") };
}

/**
 * `/me/connections/hevy/exercises` (P9.18, scope item 2): the user's Hevy exercise links, the ones to
 * review first; `?state=` picks the filter. Not found while the server has Hevy off (spec item 7).
 */
export default async function HevyLinksPage({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("hevy.links");
  const connection = connectionState(await load(hevyApi.connection));
  if (connection.kind === "off") notFound();

  const back = (
    <Link
      href="/me/connections"
      className="-ml-2 inline-flex h-touch items-center gap-1.5 self-start rounded-control px-2 text-sm font-semibold text-muted hover:text-text"
    >
      <ArrowLeft aria-hidden className="size-4" />
      {t("back")}
    </Link>
  );

  let body;
  if (connection.kind === "failed") {
    body = <Failure title={t("connectionFailed")} />;
  } else if (connection.kind === "none") {
    body = (
      <Empty title={t("notConnected")} action={<Link href="/me/connections" className="font-semibold text-accent-ink underline underline-offset-2">{t("connect")}</Link>}>
        {t("notConnectedHint")}
      </Empty>
    );
  } else {
    const asked = (await searchParams).state;
    const counts = connection.connection.exercise_links;
    const state = isLinkState(asked) ? asked : defaultLinkState(counts);
    const [page, exercises] = await Promise.all([load(() => hevyApi.links(state)), load(trainingApi.exercises)]);
    body =
      page.ok && exercises.ok ? (
        <LinksList initialState={state} initial={page.data} counts={counts} exercises={exercises.data.items} />
      ) : (
        <Failure title={t("loadFailed")} />
      );
  }

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-5">
      {back}
      <PageTitle title={t("title")} subtitle={t("subtitle")} />
      {body}
    </div>
  );
}
