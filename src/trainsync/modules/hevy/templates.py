"""The template sync (P9.13 spec, item 2; ADR 0040, "Exercise links, in detail").

The job reads the user's whole template list from Hevy, then writes one link for every template
without one: the committed map first (A8), then a muscle group without a counterpart (`untracked`),
then the user's own template (an exercise made at once, `created`), and any other built-in
template is `pending` until a workout first uses it (P9.14). A link that exists only gets Hevy's
values refreshed. A template gone from the list keeps its link
(docs/research/hevy-builtin-template-ids.md, implication 7).
"""

from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import ExerciseTemplate, ExerciseTemplatesPage
from trainsync.modules.hevy import mapping
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository, SyncedLink
from trainsync.modules.hevy.models import HevyConnection, HevyStatus, LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository

# 20 pages of 100: Hevy's library has 451 built-in templates (5 pages) and room for a user's own.
MAX_PAGES = 20
# The daily run: one bucket per hour of the day (Q9).
HOURS_PER_DAY = 24


@dataclass(frozen=True, slots=True)
class TemplateList:
    pages: int
    templates: list[ExerciseTemplate]


@dataclass(frozen=True, slots=True)
class StoredLinks:
    """What one sync wrote: links added (by origin) and links whose Hevy values changed."""

    added: int
    refreshed: int
    created: int
    untracked: int
    pending: int


def decide(template: ExerciseTemplate, builtin_ids: Mapping[str, int]) -> LinkOrigin:
    """The origin of a new link: the map beats the muscle rule (A8), and only the user's own
    template gets an exercise at once (A4)."""
    if template.id in builtin_ids:
        return LinkOrigin.BUILTIN
    if mapping.muscle(template.primary_muscle_group) is None:
        return LinkOrigin.UNTRACKED
    if template.is_custom:
        return LinkOrigin.CREATED
    return LinkOrigin.PENDING


def _page(number: int) -> Callable[[HevyClient, SecretStr], Awaitable[ExerciseTemplatesPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> ExerciseTemplatesPage:
        return await hevy.exercise_templates(key, number, priority="low")

    return request


async def read_templates(access: HevyAccess, user_id: int) -> TemplateList:
    """The user's template list, page by page up to `MAX_PAGES`, with no session open while
    Hevy answers. A template on two pages (the list moved while it was read) counts once."""
    found: dict[str, ExerciseTemplate] = {}
    number, page_count = 0, 1
    while number < min(page_count, MAX_PAGES):
        number += 1
        page = await access.call(user_id, _page(number))
        page_count = page.page_count
        for template in page.exercise_templates:
            found[template.id] = template
    return TemplateList(pages=number, templates=list(found.values()))


async def store_templates(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    templates: list[ExerciseTemplate],
    now: datetime,
) -> StoredLinks | None:
    """Write the links in one transaction, while the connection is held exclusively, first: the
    user's other Hevy writers and a disconnect wait for it (A39). `None` when there is no
    connection or it is being removed: nothing is written."""
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            return None
        links = HevyExerciseLinkRepository(session, user_id)
        existing = await links.existing()
        builtin_ids = await links.builtin_exercises()
        proposed: list[SyncedLink] = []
        # In template id order: two runs at once make the same exercises in the same order.
        for template in sorted(templates, key=lambda t: t.id):
            if template.id in existing:
                origin, exercise_id = existing[template.id]
            else:
                origin = decide(template, builtin_ids)
                exercise_id = await _exercise_of(links, template, origin, builtin_ids)
            proposed.append(SyncedLink(template, origin, exercise_id))
        written = await links.upsert_synced(proposed, now)
    added = Counter(link.origin for link in written if link.added)
    return StoredLinks(
        added=added.total(),
        refreshed=sum(1 for link in written if not link.added),
        created=added[LinkOrigin.CREATED],
        untracked=added[LinkOrigin.UNTRACKED],
        pending=added[LinkOrigin.PENDING],
    )


async def _exercise_of(
    links: HevyExerciseLinkRepository,
    template: ExerciseTemplate,
    origin: LinkOrigin,
    builtin_ids: Mapping[str, int],
) -> int | None:
    if origin is LinkOrigin.BUILTIN:
        return builtin_ids[template.id]
    if origin is LinkOrigin.CREATED:
        return await links.make_exercise(
            template.id,
            template.title,
            template.primary_muscle_group,
            template.secondary_muscle_groups,
            template.equipment,
        )
    return None


async def connections_due(sessionmaker: async_sessionmaker[AsyncSession], hour: int) -> list[int]:
    """The users whose daily template sync falls in this hour (UTC): an `active` connection with
    `user_id % 24 == hour`. A scheduling read across users, as `athletes_due` of the incremental
    Strava sync."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(HevyConnection.user_id)
            .where(
                HevyConnection.status == HevyStatus.ACTIVE.value,
                HevyConnection.user_id % HOURS_PER_DAY == hour,
            )
            .order_by(HevyConnection.user_id)
        )
        return list(rows)


async def has_repairable_skips(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> bool:
    """Whether a set of the user's Hevy workouts was skipped as `no_link` and its template has a
    link now: then one re-projection repairs it (P9.14, R10)."""
    async with sessionmaker() as session:
        return await HevyWorkoutRepository(session, user_id).has_repairable_skips()
