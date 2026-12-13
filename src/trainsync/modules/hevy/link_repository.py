"""A user's Hevy exercise links (ADR 0040, "Exercise links, in detail"; ADR 0035: every read and
write is the user's).

Answers are rows and frozen dataclasses, never API schemas: the router builds those, and the
worker jobs of P9.14 use this repository too.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import (
    Boolean,
    ColumnElement,
    Row,
    Select,
    case,
    exists,
    func,
    literal_column,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.logging import get_logger
from trainsync.integrations.hevy.models import ExerciseTemplate
from trainsync.modules.hevy import mapping
from trainsync.modules.hevy.builtin_map import template_of_slug
from trainsync.modules.hevy.models import HevyExerciseLink, LinkOrigin
from trainsync.modules.hevy.projection import TemplateLink
from trainsync.modules.training.models import Exercise
from trainsync.modules.training.repository import ExerciseRepository

log = get_logger(__name__)

# Which links `GET /v1/me/hevy/exercises` lists; the counts count by the same rules (`in_state`).
LinkState = Literal["all", "created", "untracked", "pending"]
# template id, title, type, origin, exercise id, exercise name, updated at
_ViewRow = tuple[str, str, str, str, int | None, str, datetime]
# Hevy's values of a link, which every sync refreshes; never `origin` or `exercise_id`.
HEVY_VALUES = (
    "hevy_title",
    "hevy_type",
    "hevy_primary_muscle",
    "hevy_secondary_muscles",
    "hevy_equipment",
)
# `template_for`: the user's own choice first, then the map's, then an exercise the sync made,
# then a template the routine push made (P9.17).
_PREFERRED = {
    LinkOrigin.MANUAL.value: 0,
    LinkOrigin.BUILTIN.value: 1,
    LinkOrigin.CREATED.value: 2,
    LinkOrigin.PUSHED.value: 3,
}


class ExerciseNotFoundError(Exception):
    """The exercise is neither built-in nor the user's own: another user's, or none."""


@dataclass(frozen=True, slots=True)
class LinkCounts:
    total: int
    created: int
    untracked: int
    pending: int


@dataclass(frozen=True, slots=True)
class LinkView:
    """A link as the user sees it, with the name of its exercise."""

    hevy_template_id: str
    hevy_title: str
    hevy_type: str
    origin: LinkOrigin
    exercise_id: int | None
    exercise_name: str | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SyncedLink:
    """A template of the user's list and the link it proposes: for a new link the sync's
    decision, for an existing one the link's own `origin` and exercise, which the write keeps."""

    template: ExerciseTemplate
    origin: LinkOrigin
    exercise_id: int | None


@dataclass(frozen=True, slots=True)
class WrittenLink:
    hevy_template_id: str
    origin: LinkOrigin
    added: bool  # False: an existing link whose Hevy values changed


def in_state(state: LinkState) -> ColumnElement[bool]:
    """The links of `state`: the one rule for what the list shows and what the counts count."""
    link = HevyExerciseLink
    if state == "created":
        return link.origin == LinkOrigin.CREATED.value
    if state == "untracked":
        # No exercise and none to come: no counterpart, or the user's "not tracked".
        return link.exercise_id.is_(None) & (link.origin != LinkOrigin.PENDING.value)
    if state == "pending":
        return link.origin == LinkOrigin.PENDING.value
    return true()


class HevyExerciseLinkRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _mine(self) -> ColumnElement[bool]:
        return HevyExerciseLink.user_id == self._user_id

    async def counts(self) -> LinkCounts:
        """The user's links by state, in one query."""
        total, created, untracked, pending = (
            await self._session.execute(
                select(
                    func.count(),
                    func.count().filter(in_state("created")),
                    func.count().filter(in_state("untracked")),
                    func.count().filter(in_state("pending")),
                ).where(self._mine())
            )
        ).one()
        return LinkCounts(total=total, created=created, untracked=untracked, pending=pending)

    async def page(
        self, state: LinkState, limit: int, after: str | None
    ) -> tuple[list[LinkView], str | None]:
        """Up to `limit` links of `state` after the template id `after`, ordered by template id,
        and the cursor of the next page (`None` on the last)."""
        stmt = (
            self._views()
            .where(in_state(state))
            .order_by(HevyExerciseLink.hevy_template_id)
            .limit(limit + 1)
        )
        if after is not None:
            stmt = stmt.where(HevyExerciseLink.hevy_template_id > after)
        rows = (await self._session.execute(stmt)).all()
        items = [_view(row) for row in rows[:limit]]
        return items, items[-1].hevy_template_id if len(rows) > limit else None

    async def relink(
        self, template_id: str, exercise_id: int | None, now: datetime
    ) -> LinkView | None:
        """The user's choice for a template: an exercise they can see, or `None` for "not
        tracked". The link becomes `manual`, which later syncs keep. `None` when the user has no
        link for the template; `ExerciseNotFoundError` for an exercise the user cannot see."""
        exercises = ExerciseRepository(self._session, self._user_id)
        if exercise_id is not None and await exercises.get(exercise_id) is None:
            raise ExerciseNotFoundError
        changed = await self._session.scalar(
            update(HevyExerciseLink)
            .where(self._mine(), HevyExerciseLink.hevy_template_id == template_id)
            .values(exercise_id=exercise_id, origin=LinkOrigin.MANUAL.value, updated_at=now)
            .returning(HevyExerciseLink.hevy_template_id)
        )
        if changed is None:
            return None
        row = (
            await self._session.execute(
                self._views().where(HevyExerciseLink.hevy_template_id == template_id)
            )
        ).one()
        return _view(row)

    async def template_for(self, exercise_id: int) -> str | None:
        """The Hevy template that stands for this exercise (read by the routine push, P9.17): the
        user's link (`manual`, then `builtin`, then `created`, then `pushed`), else the map's
        template for a built-in exercise unless the user has a link for that template, else
        `None`."""
        linked: str | None = await self._session.scalar(
            select(HevyExerciseLink.hevy_template_id)
            .where(self._mine(), HevyExerciseLink.exercise_id == exercise_id)
            .order_by(
                case(_PREFERRED, value=HevyExerciseLink.origin, else_=len(_PREFERRED)),
                HevyExerciseLink.hevy_template_id,
            )
            .limit(1)
        )
        if linked is not None:
            return linked
        slug = await self._session.scalar(
            select(Exercise.slug).where(Exercise.id == exercise_id, Exercise.user_id.is_(None))
        )
        mapped = template_of_slug().get(slug) if slug is not None else None
        if mapped is None:
            return None
        # The user linked the map's template to something else: it does not stand for this one.
        taken = await self._session.scalar(
            select(
                exists().where(
                    self._mine(), HevyExerciseLink.hevy_template_id == mapped.template_id
                )
            )
        )
        return None if taken else mapped.template_id

    async def projection_links(self, template_ids: Collection[str]) -> dict[str, TemplateLink]:
        """The user's links of these templates as the projection reads them (P9.14): the type,
        the exercise, and whether its exercise is still to be made. A template without a link is
        not in the answer."""
        link = HevyExerciseLink
        rows = await self._session.execute(
            select(link.hevy_template_id, link.hevy_type, link.exercise_id, link.origin).where(
                self._mine(), link.hevy_template_id.in_(list(template_ids))
            )
        )
        return {
            template_id: TemplateLink(
                hevy_type=hevy_type,
                exercise_id=exercise_id,
                pending=origin == LinkOrigin.PENDING.value,
            )
            for template_id, hevy_type, exercise_id, origin in rows
        }

    async def resolve(self, template_ids: Collection[str], now: datetime) -> dict[str, int | None]:
        """The exercise of each of these templates that has a link, for the projection (P9.14):
        a `pending` link gets its exercise now, made from Hevy's values as the sync makes one,
        and becomes `created`; any other link answers its exercise or `None`. A template without
        a link is not in the answer. A choice the user makes meanwhile wins."""
        link = HevyExerciseLink
        rows = (
            await self._session.execute(
                select(
                    link.hevy_template_id,
                    link.origin,
                    link.exercise_id,
                    link.hevy_title,
                    link.hevy_primary_muscle,
                    link.hevy_secondary_muscles,
                    link.hevy_equipment,
                )
                .where(self._mine(), link.hevy_template_id.in_(list(template_ids)))
                .order_by(link.hevy_template_id)
            )
        ).all()
        answer: dict[str, int | None] = {}
        for row in rows:
            if row.origin != LinkOrigin.PENDING.value:
                answer[row.hevy_template_id] = row.exercise_id
                continue
            made = await self.make_exercise(
                row.hevy_template_id,
                row.hevy_title,
                row.hevy_primary_muscle,
                row.hevy_secondary_muscles,
                row.hevy_equipment,
            )
            answer[row.hevy_template_id] = await self._take_pending(row.hevy_template_id, made, now)
        return answer

    async def _take_pending(self, template_id: str, made: int | None, now: datetime) -> int | None:
        """Link the made exercise while the link is still `pending`; else the link as it is."""
        mine = self._mine() & (HevyExerciseLink.hevy_template_id == template_id)
        if made is None:  # its muscle group has no counterpart any more: it stays pending
            return None
        taken = await self._session.scalar(
            update(HevyExerciseLink)
            .where(mine, HevyExerciseLink.origin == LinkOrigin.PENDING.value)
            .values(exercise_id=made, origin=LinkOrigin.CREATED.value, updated_at=now)
            .returning(HevyExerciseLink.exercise_id)
        )
        if taken is None:
            current: int | None = await self._session.scalar(
                select(HevyExerciseLink.exercise_id).where(mine)
            )
            return current
        log.info(
            "hevy_exercise_created",
            user_id=self._user_id,
            hevy_template_id=template_id,
            exercise_id=made,
        )
        return made

    async def make_exercise(
        self,
        template_id: str,
        title: str,
        primary_group: str | None,
        secondary_groups: Sequence[str],
        equipment: str | None,
    ) -> int | None:
        """The user's custom exercise for a Hevy template, made once from Hevy's values: the
        title as its name, the muscles and equipment through `mapping`, the slug from the
        template id. `None` when the primary muscle group has no counterpart."""
        primary = mapping.muscle(primary_group)
        if primary is None:
            return None
        return await ExerciseRepository(self._session, self._user_id).ensure_custom(
            mapping.created_slug(template_id),
            name=title,
            primary_muscle=primary,
            secondary_muscles=mapping.secondary(secondary_groups, primary),
            equipment=mapping.equipment(equipment),
        )

    async def existing(self) -> dict[str, tuple[LinkOrigin, int | None]]:
        """The user's links: `origin` and exercise by template id."""
        rows = await self._session.execute(
            select(
                HevyExerciseLink.hevy_template_id,
                HevyExerciseLink.origin,
                HevyExerciseLink.exercise_id,
            ).where(self._mine())
        )
        return {
            template_id: (LinkOrigin(origin), exercise_id)
            for template_id, origin, exercise_id in rows
        }

    async def builtin_exercises(self) -> dict[str, int]:
        """The built-in exercise of each template in the committed map, by template id."""
        by_slug = template_of_slug()
        rows = await self._session.execute(
            select(Exercise.slug, Exercise.id).where(
                Exercise.user_id.is_(None), Exercise.slug.in_(list(by_slug))
            )
        )
        return {by_slug[slug].template_id: exercise_id for slug, exercise_id in rows}

    async def upsert_synced(self, links: Sequence[SyncedLink], now: datetime) -> list[WrittenLink]:
        """Write the link of each template: a new one as proposed, an existing one only with
        Hevy's values and only when they changed, never its `origin` or exercise. One statement in
        template id order, so two runs at once lock rows in one order and the primary key decides
        between them. Answers the links written."""
        if not links:
            return []
        stmt = insert(HevyExerciseLink).values(
            [
                {
                    "user_id": self._user_id,
                    "hevy_template_id": link.template.id,
                    "exercise_id": link.exercise_id,
                    "hevy_title": link.template.title,
                    "hevy_type": link.template.type,
                    "hevy_primary_muscle": link.template.primary_muscle_group,
                    "hevy_secondary_muscles": list(link.template.secondary_muscle_groups),
                    "hevy_equipment": link.template.equipment,
                    "origin": link.origin.value,
                    "updated_at": now,
                }
                for link in sorted(links, key=lambda link: link.template.id)
            ]
        )
        current = HevyExerciseLink.__table__.c
        stmt = stmt.on_conflict_do_update(
            index_elements=[HevyExerciseLink.user_id, HevyExerciseLink.hevy_template_id],
            set_={
                **{column: stmt.excluded[column] for column in HEVY_VALUES},
                "updated_at": stmt.excluded.updated_at,
            },
            where=or_(*(current[c].is_distinct_from(stmt.excluded[c]) for c in HEVY_VALUES)),
        )
        rows = await self._session.execute(
            stmt.returning(
                HevyExerciseLink.hevy_template_id,
                HevyExerciseLink.origin,
                literal_column("xmax = 0", Boolean),
            )
        )
        return [
            WrittenLink(template_id, LinkOrigin(origin), bool(added))
            for template_id, origin, added in rows
        ]

    async def write_pushed(
        self, exercise_id: int, template: ExerciseTemplate, now: datetime
    ) -> None:
        """The link of a template the routine push made, or took from the user's list, for this
        exercise (`pushed`, P9.17). A `created` link the template sync wrote for it in between
        (the sync read the new template first) is taken over; any other link stays."""
        stmt = insert(HevyExerciseLink).values(
            user_id=self._user_id,
            hevy_template_id=template.id,
            exercise_id=exercise_id,
            hevy_title=template.title,
            hevy_type=template.type,
            hevy_primary_muscle=template.primary_muscle_group,
            hevy_secondary_muscles=list(template.secondary_muscle_groups),
            hevy_equipment=template.equipment,
            origin=LinkOrigin.PUSHED.value,
            updated_at=now,
        )
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[HevyExerciseLink.user_id, HevyExerciseLink.hevy_template_id],
                set_={
                    "exercise_id": stmt.excluded.exercise_id,
                    "origin": stmt.excluded.origin,
                    "updated_at": stmt.excluded.updated_at,
                },
                where=HevyExerciseLink.origin == LinkOrigin.CREATED.value,
            )
        )

    def _views(self) -> Select[*_ViewRow]:
        """The user's links with the name of their exercise."""
        link = HevyExerciseLink
        visible = or_(Exercise.user_id.is_(None), Exercise.user_id == self._user_id)
        return (
            select(
                link.hevy_template_id,
                link.hevy_title,
                link.hevy_type,
                link.origin,
                link.exercise_id,
                Exercise.name,
                link.updated_at,
            )
            .outerjoin(Exercise, (Exercise.id == link.exercise_id) & visible)
            .where(self._mine())
        )


def _view(row: Row[*_ViewRow]) -> LinkView:
    template_id, title, hevy_type, origin, exercise_id, name, updated_at = row
    return LinkView(
        hevy_template_id=template_id,
        hevy_title=title,
        hevy_type=hevy_type,
        origin=LinkOrigin(origin),
        exercise_id=exercise_id,
        exercise_name=name if exercise_id is not None else None,
        updated_at=updated_at,
    )
