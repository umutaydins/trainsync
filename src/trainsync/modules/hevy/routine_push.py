"""The routine push: the active program as one Hevy folder with one routine per day (P9.17 spec,
items 4, 5 and 7; ADR 0040, "Routine push"; plan section 3 of docs/log/P9.17-brief.md).

One run reads, then writes in short transactions, and never holds a session while Hevy answers:

1. Read (one session, no lock): the connection, the user's data version (ADR 0038), the switch,
   the active program's days with their planned exercises, suggestions (ADR 0018) and templates,
   the user's rows, the user's language.
2. Remove the rows of days outside the active program; their routines stay in Hevy and count as
   left unmanaged. Also while the switch is off; then the run ends `off`.
3. A row for every day of the program, before any call; the current version on rows that differ.
4. The folder, made once: its marker (`create_sent_at` on the program's rows) commits before the
   call and its id right after it. A run that finds a marker takes the folder from Hevy's list
   (the program's name, used by no row, made at most `SETTLE_SKEW` before the marker or later)
   before it creates again.
5. A template for each exercise without one, for a day that needs a write: a custom template of
   the user's with the exercise's name that no link names is taken first, else one is made; its
   link is `pushed`. A template Hevy refuses leaves its exercise out of the routine.
6. Each day's routine: made once (a marker as the folder's), or written again only when the day's
   hash changed: its payload, with the template each exercise left out would be made with. A
   routine the user deleted in Hevy is made again; a payload Hevy refused, and a day that met a
   refused template create (with nothing to send, or sent without that exercise), keep their
   hash, so neither is sent again, its template creates included, until the day changes.
7. The back-link of earlier workouts: when the run stored a routine id it did not have, the
   user's Hevy workouts started from it are re-projected (`reproject_these`), so a workout
   imported before its routine's id was stored gets its day (spec item 8).
8. The user's data version read again: when it moved during the run, the job runs again; a run
   whose step 7 changed a workout moved it itself and runs once more, which writes nothing at
   Hevy.

The mapping rows name program days, so the transaction that inserts them holds the user's program
rows `FOR KEY SHARE` after the connection, as every writer of the user's Hevy workouts does (A7).
`queue_push` is how a Hevy run that wrote workouts queues the push by name, only while it is on.

Before each folder create, routine create and routine update, one transaction takes the user's
connection, reads the switch again (off: nothing more is sent) and logs the write in the sliding
log of Hevy's per-account limit (`pacing.py`); over the limit the job waits by arq `Retry`. A
create is never retried by the client; a create whose outcome is not known (no answer, or one the
client cannot read) leaves its marker, and the next try settles it. What Hevy's list shows of a
create made a moment ago is not checked on the real API (ADR 0040).
"""

from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import (
    HevyBadRequest,
    HevyBadResponse,
    HevyNotFound,
    HevyUnavailable,
)
from trainsync.integrations.hevy.models import (
    ExerciseTemplate,
    NewExerciseTemplate,
    Routine,
    RoutineFolder,
    RoutineFoldersPage,
    RoutinesPage,
)
from trainsync.modules.hevy import mapping
from trainsync.modules.hevy.access import HevyAccess, HevyPausedError
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.pacing import WriteKind
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import reproject_these
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository, RoutineRow, Written
from trainsync.modules.hevy.routines import (
    RoutineDay,
    RoutinePayload,
    payload_hash,
    routine_exercise,
    routine_payload,
)
from trainsync.modules.hevy.templates import HOURS_PER_DAY, read_templates
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository
from trainsync.modules.stats.models import UserDataVersion
from trainsync.modules.training.models import Workout
from trainsync.modules.training.progression import Rules
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.schemas import ExerciseOut
from trainsync.modules.training.workout_detail import planned_exercises
from trainsync.modules.users.models import UserSettings

log = get_logger(__name__)

ROUTINES = "routines"  # the `kind` of `hevy_sync_total`
# A folder or routine in Hevy's list made this long before a create's marker, or later, can be
# that create's: the two clocks may differ.
SETTLE_SKEW = timedelta(minutes=5)
# Pages of Hevy's routine or folder list one settling reads (10 a page).
LIST_MAX_PAGES = 100
NO_EXERCISES = "no_exercises"

PUSHED = "pushed"
UNCHANGED = "unchanged"
OFF = "off"
SKIPPED = "skipped"


class PushLimitedError(Exception):
    """The next write would pass Hevy's per-account limit of its kind: nothing was sent."""

    def __init__(self, kind: WriteKind, resume_at: datetime) -> None:
        super().__init__(f"{kind.value} limited until {resume_at.isoformat()}")
        self.kind = kind
        self.resume_at = resume_at


@dataclass(slots=True)
class PushCounts:
    """What one run did; counts only (the log line's fields)."""

    folder: str = "kept"  # kept / created / taken
    created: int = 0
    taken: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    templates_created: int = 0
    templates_taken: int = 0
    left_out: int = 0
    refused: int = 0
    relinked: int = 0  # Hevy workouts that got their day from a routine id this run stored

    @property
    def wrote(self) -> bool:
        return (
            self.folder != "kept"
            or self.created + self.taken + self.updated + self.templates_created > 0
            or self.templates_taken + self.refused > 0
        )


class PushStoppedError(Exception):
    """The run ends early: the connection is gone or being removed (`skipped`), or the switch
    went off before a write (`off`). Nothing more is written or sent; `counts` holds what the run
    did before it stopped (the rows it removed, the folder it made), for the `off` line."""

    def __init__(self, outcome: str, counts: PushCounts | None = None) -> None:
        super().__init__(outcome)
        self.outcome = outcome
        self.counts = counts if counts is not None else PushCounts()


@dataclass(frozen=True, slots=True)
class PushRun:
    outcome: str  # pushed / unchanged / off
    counts: PushCounts
    program_id: int | None = None
    version: int | None = None
    days: int = 0
    # The user's data changed during the run: the job runs again.
    rerun: bool = False


@dataclass(frozen=True, slots=True)
class PlannedDay:
    day: RoutineDay
    exercises: dict[int, ExerciseOut]  # by id: what a template made for one needs


@dataclass(frozen=True, slots=True)
class PushPlan:
    """What step 1 read."""

    push_on: bool
    data_version: int
    program_id: int | None
    program_name: str
    version: int
    day_ids: tuple[int, ...]  # the active program's days by place
    days: tuple[PlannedDay, ...]  # read only while the switch is on
    rows: dict[int, RoutineRow]
    lang: str | None


@dataclass(slots=True)
class _Run:
    """One run's state between its steps."""

    sessionmaker: async_sessionmaker[AsyncSession]
    access: HevyAccess
    clock: Clock
    user_id: int
    plan: PushPlan
    note: str
    rows: dict[int, RoutineRow]
    counts: PushCounts = field(default_factory=PushCounts)
    templates: list[ExerciseTemplate] | None = None  # the user's list, read once per run
    routines: list[Routine] | None = None
    made: dict[int, str] = field(default_factory=dict)  # exercise id -> template id of this run
    failed: set[int] = field(default_factory=set)  # exercises whose template Hevy refused
    stored: list[str] = field(default_factory=list)  # routine ids this run stored, made or taken

    @property
    def folder_id(self) -> int | None:
        return next((r.hevy_folder_id for r in self.rows.values() if r.hevy_folder_id), None)


@dataclass(frozen=True, slots=True)
class PushDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    access: HevyAccess
    clock: Clock
    rules: Rules
    routine_note: Callable[[str | None], str]


async def run_push(deps: PushDeps, user_id: int) -> PushRun:
    """One run of the push (steps above). Raises `PushStoppedError`, `PushLimitedError`,
    `HevyPausedError` and the deferrable Hevy errors for the job to decide on."""
    plan = await read_plan(deps.sessionmaker, user_id, deps.rules)
    if plan is None:
        raise PushStoppedError(SKIPPED)
    counts = PushCounts()
    if any(day_id not in plan.day_ids for day_id in plan.rows):
        counts.removed = await _write(
            deps.sessionmaker, user_id, lambda routines: routines.remove_except(plan.day_ids)
        )
    rows = {k: v for k, v in plan.rows.items() if k in plan.day_ids}
    if not plan.push_on:
        return PushRun(OFF, counts)
    run = _Run(
        deps.sessionmaker,
        deps.access,
        deps.clock,
        user_id,
        plan,
        deps.routine_note(plan.lang),
        rows,
        counts,
    )
    if plan.days:
        await _rows(run)
        folder_id = await _folder(run)
        for planned in plan.days:
            await _day(run, folder_id, planned)
        await _back_link(run)
    rerun = await _data_version(deps.sessionmaker, user_id) != plan.data_version
    outcome = PUSHED if counts.wrote else UNCHANGED
    return PushRun(outcome, counts, plan.program_id, plan.version, len(plan.days), rerun=rerun)


# ------------------------------------------------------------------------------------- step 1


async def read_plan(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, rules: Rules
) -> PushPlan | None:
    """Step 1, in one session without a lock. `None`: no live connection. `HevyPausedError`
    while Hevy refuses the key: nothing is written, so no create's marker is set for a call that
    cannot be sent; a new key queues the push again."""
    async with sessionmaker() as session:
        connection: HevyConnection | None = await HevyConnectionRepository(session, user_id).get()
        if connection is None or connection.status == HevyStatus.DISCONNECTING:
            return None
        if connection.status != HevyStatus.ACTIVE:
            raise HevyPausedError("hevy refused the key")
        data_version = await _version_in(session, user_id)
        rows = await HevyRoutineRepository(session, user_id).rows()
        lang = await session.scalar(
            select(UserSettings.lang).where(UserSettings.user_id == user_id)
        )
        programs = ProgramRepository(session, user_id)
        program = await programs.active()
        tree = await programs.tree(program.id) if program is not None else None
        day_ids: tuple[int, ...] = ()
        days: list[PlannedDay] = []
        if tree is not None:
            day_ids = tuple(day.id for day, _ in tree.days)
            if connection.push_routines:
                links = HevyExerciseLinkRepository(session, user_id)
                for day, _ in tree.days:
                    days.append(
                        await _planned_day(session, links, user_id, day.id, day.name, rules)
                    )
        return PushPlan(
            push_on=connection.push_routines,
            data_version=data_version,
            program_id=tree.program.id if tree is not None else None,
            program_name=tree.program.name if tree is not None else "",
            version=tree.program.current_version if tree is not None else 1,
            day_ids=day_ids,
            days=tuple(days),
            rows=rows,
            lang=lang,
        )


async def _planned_day(
    session: AsyncSession,
    links: HevyExerciseLinkRepository,
    user_id: int,
    day_id: int,
    name: str,
    rules: Rules,
) -> PlannedDay:
    """The day's planned exercises with the suggestions `GET .../active/next-day` shows for it:
    a workout of that day without an id, as that route builds it (plan 2.1)."""
    # Not added to the session: only used to look up the plan and its history.
    planned = await planned_exercises(session, user_id, Workout(program_day_id=day_id), rules)
    exercises = tuple(
        [routine_exercise(p, await links.template_for(p.exercise.id)) for p in planned]
    )
    return PlannedDay(
        RoutineDay(day_id, name, exercises), {p.exercise.id: p.exercise for p in planned}
    )


async def _version_in(session: AsyncSession, user_id: int) -> int:
    found = await session.scalar(
        select(UserDataVersion.version).where(UserDataVersion.user_id == user_id)
    )
    return int(found or 0)


async def _data_version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        return await _version_in(session, user_id)


# ----------------------------------------------------------------------------- transactions


async def _write[T](
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    action: Callable[[HevyRoutineRepository], Awaitable[T]],
    *,
    hold_programs: bool = False,
) -> T:
    """One transaction of the push: the user's connection first (`lock_live`), then with
    `hold_programs` the user's program rows `FOR KEY SHARE` (A7: before a row that names a day),
    then `action`."""
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            raise PushStoppedError(SKIPPED)
        if hold_programs:
            await ProgramRepository(session, user_id).hold_shared()
        return await action(HevyRoutineRepository(session, user_id))


async def _before(run: _Run, kind: WriteKind, marks: Collection[int]) -> None:
    """The transaction before a limited write: the switch read again, the write logged against
    Hevy's limit (or `PushLimitedError`), and a create's marker set. Committed before the call."""
    now = run.clock()

    async def action(routines: HevyRoutineRepository) -> None:
        if not await routines.push_on():
            raise PushStoppedError(OFF, run.counts)
        resume_at = await routines.pace(kind, now)
        if resume_at is not None:
            raise PushLimitedError(kind, resume_at)
        if marks:
            await routines.mark_sent(marks, now)

    await _write(run.sessionmaker, run.user_id, action)
    for day_id in marks:
        run.rows[day_id] = replace(run.rows[day_id], create_sent_at=now)


async def _call[T](run: _Run, request: Callable[[HevyClient, SecretStr], Awaitable[T]]) -> T:
    return await run.access.call(run.user_id, request)


async def _create[T](run: _Run, request: Callable[[HevyClient, SecretStr], Awaitable[T]]) -> T:
    """A create: an answer the client cannot read leaves its outcome unknown, like no answer, so
    the marker stays and the job waits as for an outage; the next try settles it."""
    try:
        return await _call(run, request)
    except HevyBadResponse:
        raise HevyUnavailable("the answer to a create could not be read") from None


# ------------------------------------------------------------------------------------- step 3


async def _rows(run: _Run) -> None:
    plan = run.plan
    missing = [day_id for day_id in plan.day_ids if day_id not in run.rows]
    stale = [d for d, row in run.rows.items() if row.program_version != plan.version]
    if not missing and not stale:
        return
    folder_id = run.folder_id

    async def action(routines: HevyRoutineRepository) -> None:
        await routines.insert_missing(missing, plan.version, folder_id)
        await routines.set_version(stale, plan.version)

    await _write(run.sessionmaker, run.user_id, action, hold_programs=True)
    for day_id in missing:
        run.rows[day_id] = RoutineRow(day_id, None, None, plan.version, None, None, None)
    for day_id in stale:
        run.rows[day_id] = replace(run.rows[day_id], program_version=plan.version)
    if folder_id is not None:
        for day_id in missing:
            run.rows[day_id] = replace(run.rows[day_id], hevy_folder_id=folder_id)


# ------------------------------------------------------------------------------------- step 4


async def _folder(run: _Run) -> int:
    """The program's folder: kept, taken from Hevy's list after a create whose answer was not
    stored, or made."""
    if run.folder_id is not None:
        return run.folder_id
    day_ids = list(run.plan.day_ids)
    marker = _marker(run.rows[d] for d in day_ids)
    if marker is not None:
        taken = await _settle_folder(run, marker)
        if taken is not None:
            await _store_folder(run, day_ids, taken)
            run.counts.folder = "taken"
            return taken
        await _write(run.sessionmaker, run.user_id, lambda r: r.clear_marks(day_ids))
    await _before(run, WriteKind.FOLDER_CREATE, day_ids)
    name = run.plan.program_name

    async def create(hevy: HevyClient, key: SecretStr) -> RoutineFolder:
        return await hevy.create_routine_folder(key, name, priority="low")

    folder = await _create(run, create)
    await _store_folder(run, day_ids, folder.id)
    run.counts.folder = "created"
    return folder.id


async def _store_folder(run: _Run, day_ids: Sequence[int], folder_id: int) -> None:
    await _write(run.sessionmaker, run.user_id, lambda r: r.store_folder(day_ids, folder_id))
    for day_id in day_ids:
        run.rows[day_id] = replace(run.rows[day_id], hevy_folder_id=folder_id, create_sent_at=None)


async def _settle_folder(run: _Run, marker: datetime) -> int | None:
    """The folder a create whose answer was not stored made, from Hevy's list, if it is there."""
    used = {r.hevy_folder_id for r in run.rows.values() if r.hevy_folder_id is not None}
    number, page_count = 0, 1
    while number < min(page_count, LIST_MAX_PAGES):
        number += 1
        page = await _call(run, _folders_page(number))
        page_count = page.page_count
        for folder in page.routine_folders:
            if (
                folder.title == run.plan.program_name
                and folder.id not in used
                and _made_after(folder.created_at, marker)
            ):
                return folder.id
    return None


def _folders_page(
    number: int,
) -> Callable[[HevyClient, SecretStr], Awaitable[RoutineFoldersPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> RoutineFoldersPage:
        return await hevy.routine_folders(key, number, priority="low")

    return request


# ------------------------------------------------------------------------------------- step 5


async def _templates(run: _Run, planned: PlannedDay) -> RoutineDay:
    """The day with a template for each exercise that had none, made or taken once per run."""
    exercises = []
    for exercise in planned.day.exercises:
        found = exercise
        if exercise.template_id is None and exercise.exercise_id not in run.failed:
            template_id = run.made.get(exercise.exercise_id) or await _template(
                run, planned.exercises[exercise.exercise_id]
            )
            found = replace(exercise, template_id=template_id)
        exercises.append(found)
    return replace(planned.day, exercises=tuple(exercises))


async def _template(run: _Run, exercise: ExerciseOut) -> str | None:
    if run.templates is None:
        run.templates = (await read_templates(run.access, run.user_id)).templates
    found = await _unlinked_custom(run, exercise.name)
    if found is not None:
        run.counts.templates_taken += 1
    else:
        found = await _make_template(run, exercise)
        if found is None:
            return None
        run.counts.templates_created += 1
        run.templates.append(found)
    async with run.sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, run.user_id).lock_live():
            raise PushStoppedError(SKIPPED)
        links = HevyExerciseLinkRepository(session, run.user_id)
        await links.write_pushed(exercise.id, found, run.clock())
    run.made[exercise.id] = found.id
    return found.id


async def _unlinked_custom(run: _Run, title: str) -> ExerciseTemplate | None:
    """A custom template of the user's with this title that no link names: one a template create
    of an earlier run made whose link was not written."""
    async with run.sessionmaker() as session:
        linked = await HevyExerciseLinkRepository(session, run.user_id).existing()
    taken = set(run.made.values())
    return next(
        (
            t
            for t in run.templates or []
            if t.is_custom and t.title == title and t.id not in linked and t.id not in taken
        ),
        None,
    )


def _new_template(exercise: ExerciseOut) -> NewExerciseTemplate:
    """The custom template made for an exercise, by the reverse mapping (A3)."""
    return NewExerciseTemplate(
        title=exercise.name,
        exercise_type=mapping.hevy_exercise_type(exercise.equipment),
        equipment_category=mapping.hevy_equipment(exercise.equipment),
        muscle_group=mapping.hevy_muscle(exercise.primary_muscle),
        other_muscles=mapping.hevy_other_muscles(
            exercise.secondary_muscles, exercise.primary_muscle
        ),
    )


async def _make_template(run: _Run, exercise: ExerciseOut) -> ExerciseTemplate | None:
    """A custom template at Hevy; `None` when Hevy refuses it."""
    new = _new_template(exercise)

    async def create(hevy: HevyClient, key: SecretStr) -> str:
        return await hevy.create_exercise_template(key, new, priority="low")

    try:
        template_id = await _create(run, create)
    except HevyBadRequest as exc:
        run.failed.add(exercise.id)
        log.warning(
            "hevy_template_refused",
            user_id=run.user_id,
            exercise_id=exercise.id,
            status=exc.status_code,
        )
        return None
    return ExerciseTemplate(
        id=template_id,
        title=new.title,
        type=new.exercise_type,
        primary_muscle_group=new.muscle_group,
        secondary_muscle_groups=list(new.other_muscles),
        equipment=new.equipment_category,
        is_custom=True,
    )


# ------------------------------------------------------------------------------------- step 6


async def _day(run: _Run, folder_id: int, planned: PlannedDay) -> None:
    day_id = planned.day.program_day_id
    payload = routine_payload(planned.day, folder_id, run.note)
    hashed = _day_hash(planned, payload)
    if _needs_write(run.rows[day_id], hashed):
        payload = routine_payload(await _templates(run, planned), folder_id, run.note)
        hashed = _day_hash(planned, payload)
    run.counts.left_out += len(payload.left_out)
    if not payload.draft.exercises:
        row = run.rows[day_id]
        if (row.last_error, row.payload_hash) != (NO_EXERCISES, hashed):
            await _write(
                run.sessionmaker,
                run.user_id,
                lambda r: r.store_unsent(day_id, hashed, NO_EXERCISES),
            )
        return
    if not _needs_write(run.rows[day_id], hashed):
        run.counts.unchanged += 1
        return
    row = run.rows[day_id]
    if row.hevy_routine_id is None and row.create_sent_at is not None:
        taken = await _settle_routine(run, row, row.create_sent_at, planned.day.title)
        if taken is not None:
            await _write(run.sessionmaker, run.user_id, lambda r: r.store_taken(day_id, taken))
            run.rows[day_id] = replace(
                row, hevy_routine_id=taken, create_sent_at=None, payload_hash=None
            )
            run.stored.append(taken)
            run.counts.taken += 1
        else:
            await _write(run.sessionmaker, run.user_id, lambda r: r.clear_marks([day_id]))
            run.rows[day_id] = replace(row, create_sent_at=None)
    routine_id = run.rows[day_id].hevy_routine_id
    if routine_id is not None and await _update(
        run, day_id, routine_id, folder_id, payload, hashed
    ):
        return
    await _make_routine(run, day_id, folder_id, payload, hashed)


def _day_hash(planned: PlannedDay, payload: RoutinePayload) -> bytes:
    """The day's hash (R6): its routine as sent, with the template each exercise it leaves out
    would be made with (A34)."""
    left_out = [_new_template(planned.exercises[i]) for i in payload.left_out]
    return payload_hash(payload.draft, left_out)


def _needs_write(row: RoutineRow, hashed: bytes) -> bool:
    """A routine not made yet, or a day whose hash changed (R6). A routine taken from Hevy's list
    has no hash; a payload Hevy refused keeps its, and so does a day that met a refused template
    create, so neither is sent again until the day changes (Q19, A34)."""
    return row.payload_hash != hashed


async def _make_routine(
    run: _Run, day_id: int, folder_id: int, payload: RoutinePayload, hashed: bytes
) -> None:
    draft = payload.draft
    await _before(run, WriteKind.ROUTINE_CREATE, [day_id])

    async def create(hevy: HevyClient, key: SecretStr) -> Routine:
        return await hevy.create_routine(key, draft, priority="low")

    try:
        routine = await _create(run, create)
    except HevyBadRequest as exc:
        await _refused(run, day_id, hashed, WriteKind.ROUTINE_CREATE, exc)
        return
    written = _written(run, folder_id, payload, hashed)
    await _write(
        run.sessionmaker, run.user_id, lambda r: r.store_created(day_id, routine.id, written)
    )
    run.rows[day_id] = replace(
        run.rows[day_id],
        hevy_routine_id=routine.id,
        create_sent_at=None,
        payload_hash=written.payload_hash,
    )
    run.stored.append(routine.id)
    run.counts.created += 1


async def _update(
    run: _Run, day_id: int, routine_id: str, folder_id: int, payload: RoutinePayload, hashed: bytes
) -> bool:
    """Write the routine again; `False` when Hevy no longer has it (deleted in the app): the row
    forgets it and the caller makes it again (Q18)."""
    draft = payload.draft
    await _before(run, WriteKind.ROUTINE_UPDATE, [])

    async def update(hevy: HevyClient, key: SecretStr) -> Routine:
        return await hevy.update_routine(key, routine_id, draft, priority="low")

    try:
        await _call(run, update)
    except HevyNotFound:
        await _write(run.sessionmaker, run.user_id, lambda r: r.forget_routine(day_id))
        run.rows[day_id] = replace(run.rows[day_id], hevy_routine_id=None, payload_hash=None)
        return False
    except HevyBadRequest as exc:
        await _refused(run, day_id, hashed, WriteKind.ROUTINE_UPDATE, exc)
        return True
    written = _written(run, folder_id, payload, hashed)
    await _write(run.sessionmaker, run.user_id, lambda r: r.store_updated(day_id, written))
    run.rows[day_id] = replace(run.rows[day_id], payload_hash=written.payload_hash)
    run.counts.updated += 1
    return True


def _written(run: _Run, folder_id: int, payload: RoutinePayload, hashed: bytes) -> Written:
    left_out = ",".join(str(i) for i in payload.left_out)
    return Written(
        payload_hash=hashed,
        program_version=run.plan.version,
        pushed_at=run.clock(),
        last_error=f"template_failed:{left_out}" if left_out else None,
        folder_id=folder_id,
    )


async def _refused(
    run: _Run, day_id: int, hashed: bytes, kind: WriteKind, exc: HevyBadRequest
) -> None:
    """Hevy refused the payload: the day's hash and the status kept, never Hevy's text (Q19)."""
    error = f"hevy_refused:{exc.status_code}"
    await _write(run.sessionmaker, run.user_id, lambda r: r.store_refused(day_id, hashed, error))
    run.rows[day_id] = replace(
        run.rows[day_id], payload_hash=hashed, last_error=error, create_sent_at=None
    )
    run.counts.refused += 1
    log.warning(
        "hevy_routine_refused",
        user_id=run.user_id,
        program_day_id=day_id,
        write=kind.value,
        status=exc.status_code,
    )


async def _settle_routine(run: _Run, row: RoutineRow, marker: datetime, title: str) -> str | None:
    """The routine a create whose answer was not stored made, from Hevy's list (read once per
    run): in the row's folder, with the day's name, mapped by no row, made at most
    `SETTLE_SKEW` before the marker or later."""
    if run.routines is None:
        run.routines = await _all_routines(run)
    mapped = {r.hevy_routine_id for r in run.rows.values() if r.hevy_routine_id is not None}
    return next(
        (
            routine.id
            for routine in run.routines
            if routine.folder_id == row.hevy_folder_id
            and routine.title == title
            and routine.id not in mapped
            and _made_after(routine.created_at, marker)
        ),
        None,
    )


async def _all_routines(run: _Run) -> list[Routine]:
    found: list[Routine] = []
    number, page_count = 0, 1
    while number < min(page_count, LIST_MAX_PAGES):
        number += 1
        page = await _call(run, _routines_page(number))
        page_count = page.page_count
        found.extend(page.routines)
    return found


def _routines_page(number: int) -> Callable[[HevyClient, SecretStr], Awaitable[RoutinesPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> RoutinesPage:
        return await hevy.routines(key, number, priority="low")

    return request


def _marker(rows: Iterable[RoutineRow]) -> datetime | None:
    return next((r.create_sent_at for r in rows if r.create_sent_at is not None), None)


def _made_after(created_at: datetime | None, marker: datetime) -> bool:
    """An answer without `created_at` matches without the bound."""
    return created_at is None or created_at >= marker - SETTLE_SKEW


# ------------------------------------------------------------------------------------- step 7


async def _back_link(run: _Run) -> None:
    """The user's Hevy workouts started from a routine whose id this run stored, re-projected in
    the re-projection's own transactions and locks, so each gets its day (`apply.link_day`). A
    routine just made names no workout yet; one taken from Hevy's list can."""
    if not run.stored:
        return
    async with run.sessionmaker() as session:
        targets = await HevyWorkoutRepository(session, run.user_id).for_routines(run.stored)
    if not targets:
        return
    done = await reproject_these(run.sessionmaker, run.user_id, targets, run.clock())
    if done is None:
        raise PushStoppedError(SKIPPED)
    run.counts.relinked = done.changed


# ------------------------------------------------------------------------------- the triggers


async def queue_push(
    queue: JobQueue, sessionmaker: async_sessionmaker[AsyncSession], user_id: int, path: str
) -> bool:
    """Queue the user's push by name after a Hevy run that wrote workouts (`path`: `sync`,
    `webhook`, `backfill`, `reproject`; Q9 of docs/log/P9.17-brief.md), only while the user's
    push is on: off, nothing is queued and nothing logged. `push_enqueued` is false while a push
    is queued, deferred or running: that one reads the change."""
    async with sessionmaker() as session:
        on = await session.scalar(
            select(HevyConnection.push_routines).where(HevyConnection.user_id == user_id)
        )
    if not on:
        return False
    enqueued = await queue.enqueue_hevy_push_routines(user_id)
    log.info("hevy_push_queued", user_id=user_id, path=path, push_enqueued=enqueued)
    return enqueued


# --------------------------------------------------------------------------------- the cron


async def pushes_due(sessionmaker: async_sessionmaker[AsyncSession], hour: int) -> list[int]:
    """The users of this hour's bucket (`user_id % 24`, UTC) with an `active` connection and the
    push on: each such user's push runs once a day."""
    async with sessionmaker() as session:
        found = await session.scalars(
            select(HevyConnection.user_id)
            .where(
                HevyConnection.status == HevyStatus.ACTIVE.value,
                HevyConnection.push_routines,
                HevyConnection.user_id % HOURS_PER_DAY == hour,
            )
            .order_by(HevyConnection.user_id)
        )
        return list(found)
