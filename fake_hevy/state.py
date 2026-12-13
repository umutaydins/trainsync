"""In-memory state of fake_hevy: accounts by API key and their data, the 429 window, stats.

Everything runs on one event loop and no method awaits, so no locking is needed.
"""

import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fake_hevy.config import FakeHevyConfig
from fake_hevy.schemas import BodyMeasurementChange, RoutineFields, WorkoutChange
from fake_hevy.seed import (
    BUILTIN_TEMPLATES,
    FIRST_FOLDER_ID,
    FakeAccount,
    FakeFolder,
    FakeMeasurement,
    FakeRoutine,
    FakeTemplate,
    FakeWorkout,
    make_workout,
    new_uuid,
    seed_accounts,
    showcase,
)
from fake_strava.clock import Clock
from fake_strava.seed import format_ts

RATE_WINDOW = timedelta(minutes=5)
AccountWrite = Literal["folder_create", "routine_create", "routine_update"]
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class UnknownReferenceError(ValueError):
    """A body names a template or folder the account does not have (Hevy answers 400)."""


class FakeHevyState:
    def __init__(self, config: FakeHevyConfig, clock: Clock) -> None:
        self.config = config
        self.clock = clock
        self.reset()

    # ------------------------------------------------------------------ lifecycle
    def reset(self) -> None:
        cfg = self.config
        self.rng = random.Random(f"errors:{cfg.rng_seed}")
        self.id_rng = random.Random(f"ids:{cfg.rng_seed}")
        self.accounts: dict[str, FakeAccount] = {
            account.key: account
            for account in seed_accounts(
                cfg.accounts, cfg.seed_workouts, cfg.rng_seed, self.clock.now()
            )
        }
        self.next_folder_id = FIRST_FOLDER_ID + 10_000
        self.rotations = 0
        self.window_start: datetime | None = None
        self.window_count = 0
        # (account's username, write kind) -> (window start, writes counted in it)
        self.account_windows: dict[tuple[str, str], tuple[datetime, int]] = {}
        self.stats: Counter[tuple[str, int]] = Counter()

    def update_config(self, changes: dict[str, Any]) -> FakeHevyConfig:
        merged = self.config.model_dump() | changes
        self.config = FakeHevyConfig.model_validate(merged)
        return self.config

    def account(self, key: str | None) -> FakeAccount | None:
        return self.accounts.get(key or "")

    def rotate_key(self, number: int) -> str:
        """What a user does on Hevy's site: a new key for the `number`-th account. The old key
        answers 401 from now on; `reset` brings the seeded keys back."""
        account = self.account_number(number)
        self.rotations += 1
        key = f"fake-hevy-rotated-key-{number}-{self.rotations}"
        # Rebuilt in the same order, so `account_number` still finds every account.
        self.accounts = {
            (key if old == account.key else old): each for old, each in self.accounts.items()
        }
        account.key = key
        return key

    def account_number(self, number: int) -> FakeAccount:
        """The `number`-th account (1 is the one seeded with `fake-hevy-key-1`), whatever its
        key is now; `KeyError` if there is none."""
        accounts = list(self.accounts.values())
        if not 1 <= number <= len(accounts):
            raise KeyError("account")
        return accounts[number - 1]

    # ------------------------------------------------------------------ limits
    def consume_rate_limit(self) -> bool:
        """Hevy's fixed window: it starts with the first request and lasts five minutes. A
        refused request is not counted."""
        now = self.clock.now()
        if self.window_start is None or now >= self.window_start + RATE_WINDOW:
            self.window_start, self.window_count = now, 0
        if self.window_count >= self.config.rate_limit_per_5min:
            return False
        self.window_count += 1
        return True

    def account_limit_reached(self, account: FakeAccount, kind: AccountWrite) -> bool:
        """The fake's per-account limit on a routine write (the fake's guess, not Hevy's
        documented behaviour): a window per account and kind that starts with its first counted
        write and lasts five minutes."""
        _, count = self._account_window(account, kind)
        return count >= self._account_limit(kind)

    def count_account_write(self, account: FakeAccount, kind: AccountWrite) -> None:
        """A write the fake stored; a refused one is not counted."""
        start, count = self._account_window(account, kind)
        self.account_windows[account.username, kind] = (start or self.clock.now(), count + 1)

    def _account_window(self, account: FakeAccount, kind: str) -> tuple[datetime | None, int]:
        now = self.clock.now()
        start, count = self.account_windows.get((account.username, kind), (None, 0))
        if start is None or now >= start + RATE_WINDOW:
            return None, 0
        return start, count

    def _account_limit(self, kind: AccountWrite) -> int:
        cfg = self.config
        limits = {
            "folder_create": cfg.folder_creates_per_5min,
            "routine_create": cfg.routine_creates_per_5min,
            "routine_update": cfg.routine_updates_per_5min,
        }
        return limits[kind]

    def lose_answer(self) -> bool:
        """Whether the answer to a write just stored is lost (`lose_create_answers`)."""
        if self.config.lose_create_answers <= 0:
            return False
        self.update_config({"lose_create_answers": self.config.lose_create_answers - 1})
        return True

    def injected_error(self) -> int | None:
        if self.config.error_rate > 0 and self.rng.random() < self.config.error_rate:
            return self.rng.choice([500, 502, 503])
        return None

    # ------------------------------------------------------------------ workouts
    def events(self, account: FakeAccount, since: datetime) -> list[dict[str, Any]]:
        """The latest event of every workout changed at or after `since`, newest first.
        Whether Hevy's `since` is inclusive is not documented (ADR 0040); here it is."""
        found: list[tuple[datetime, str, dict[str, Any]]] = [
            (w.updated_at, w.id, {"type": "updated", "workout": w.to_json()})
            for w in account.workouts.values()
            if w.updated_at >= since
        ]
        found += [
            (at, workout_id, {"type": "deleted", "id": workout_id, "deleted_at": format_ts(at)})
            for workout_id, at in account.deleted.items()
            if at >= since
        ]
        found.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [event for _, _, event in found]

    def change_workout(self, change: WorkoutChange) -> FakeWorkout | None:
        """What the user does in the Hevy app; returns the workout, `None` after a delete."""
        account = self.account_number(change.account)
        now = self.clock.now().replace(microsecond=0)
        if change.action == "add":
            start = change.start_time or now - timedelta(hours=2)
            custom = next(iter(account.templates.values()))
            workout = make_workout(
                change.id or new_uuid(self.id_rng),
                start.astimezone(UTC).replace(microsecond=0),
                showcase(custom),
                change.title or "New Workout",
            )
            if workout.id in account.workouts:
                raise ValueError("workout id already exists")
            workout.created_at = workout.updated_at = now
            workout.description = change.description
            workout.routine_id = change.routine_id
            account.workouts[workout.id] = workout
            account.deleted.pop(workout.id, None)
            return workout
        if change.id is None or change.id not in account.workouts:
            raise KeyError("workout")
        if change.action == "delete":
            del account.workouts[change.id]
            account.deleted[change.id] = now
            return None
        workout = account.workouts[change.id]
        if change.title is not None:
            workout.title = change.title
        if change.description is not None:
            workout.description = change.description
        workout.updated_at = now
        return workout

    # ------------------------------------------------------------------ body measurements
    def body_measurements(self, account: FakeAccount) -> list[FakeMeasurement]:
        """The account's entries by date, in the order `body_order` names. Hevy's own order is
        not known (ADR 0040): nothing reads this order as Hevy's."""
        newest_first = self.config.body_order == "newest_first"
        return sorted(account.measurements.values(), key=lambda m: m.date, reverse=newest_first)

    def change_measurement(self, change: BodyMeasurementChange) -> FakeMeasurement | None:
        """What the user does in the Hevy app; returns the entry after a put. `KeyError` for an
        unknown account or a delete of a date without an entry; `ValueError` for a put or a
        delete without a date."""
        account = self.account_number(change.account)
        if change.action == "clear":
            account.measurements.clear()
            return None
        if change.day is None:
            raise ValueError(f"{change.action} needs a date")
        if change.action == "delete":
            if account.measurements.pop(change.day, None) is None:
                raise KeyError("date")
            return None
        entry = FakeMeasurement(
            change.day,
            weight_kg=change.weight_kg,
            lean_mass_kg=change.lean_mass_kg,
            fat_percent=change.fat_percent,
        )
        account.measurements[change.day] = entry
        return entry

    # ------------------------------------------------------------------ templates
    def templates(self, account: FakeAccount) -> list[FakeTemplate]:
        return [*BUILTIN_TEMPLATES, *account.templates.values()]

    def create_template(
        self,
        account: FakeAccount,
        *,
        title: str,
        exercise_type: str,
        equipment: str,
        muscle: str,
        other_muscles: list[str],
    ) -> str:
        """A custom template; its id is a UUID, as Hevy is reported to give (seeded ones keep
        theirs)."""
        template_id = new_uuid(self.id_rng)
        account.templates[template_id] = FakeTemplate(
            template_id,
            title,
            exercise_type,
            muscle,
            tuple(other_muscles),
            equipment,
            is_custom=True,
        )
        return template_id

    # ------------------------------------------------------------------ routines
    def save_routine(
        self, account: FakeAccount, fields: RoutineFields, routine_id: str | None = None
    ) -> FakeRoutine:
        """Create a routine, or replace the routine `routine_id` (`KeyError` if the account has
        no such routine)."""
        if routine_id is not None and routine_id not in account.routines:
            raise KeyError("routine")
        if fields.folder_id is not None and fields.folder_id not in account.folders:
            raise UnknownReferenceError("folder_id")
        templates = {t.id: t for t in self.templates(account)}
        exercises = []
        for index, exercise in enumerate(fields.exercises):
            chosen = templates.get(exercise.exercise_template_id)
            if chosen is None:
                raise UnknownReferenceError("exercise_template_id")
            exercises.append(
                {
                    "index": index,
                    "title": chosen.title,
                    "rest_seconds": exercise.rest_seconds,
                    "notes": exercise.notes,
                    "exercise_template_id": chosen.id,
                    "superset_id": exercise.superset_id,
                    "sets": [
                        {"index": position, **s.model_dump(mode="json")}
                        for position, s in enumerate(exercise.sets)
                    ],
                }
            )
        now = self.clock.now().replace(microsecond=0)
        if routine_id is None:
            routine = FakeRoutine(
                id=new_uuid(self.id_rng),
                title=fields.title,
                folder_id=fields.folder_id,
                notes=fields.notes,
                exercises=exercises,
                created_at=now,
                updated_at=now,
            )
            account.routines[routine.id] = routine
            return routine
        routine = account.routines[routine_id]
        routine.title = fields.title
        routine.folder_id = fields.folder_id
        routine.notes = fields.notes
        routine.exercises = exercises
        routine.updated_at = now
        return routine

    def create_folder(self, account: FakeAccount, title: str) -> FakeFolder:
        folder = FakeFolder(
            self.next_folder_id,
            len(account.folders),
            title,
            self.clock.now().replace(microsecond=0),
        )
        self.next_folder_id += 1
        account.folders[folder.id] = folder
        return folder

    # ------------------------------------------------------------------ stats
    def record(self, endpoint: str, status: int) -> None:
        self.stats[(endpoint, status)] += 1

    def stats_json(self) -> dict[str, Any]:
        by_endpoint: dict[str, dict[str, int]] = {}
        for (endpoint, status), count in sorted(self.stats.items()):
            by_endpoint.setdefault(endpoint, {})[str(status)] = count
        return {
            "total": sum(self.stats.values()),
            "requests": by_endpoint,
            "rate_limit": {
                "window_start": None if self.window_start is None else format_ts(self.window_start),
                "used": self.window_count,
                "limit": self.config.rate_limit_per_5min,
            },
            "accounts": {
                a.username: {"workouts": len(a.workouts), "routines": len(a.routines)}
                for a in self.accounts.values()
            },
        }
