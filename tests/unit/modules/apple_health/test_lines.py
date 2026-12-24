"""P9.2, ADR 0049: the lines of text a Shortcut sends, to samples, totals of a day and problems.

`kind | value | unit | start date | source`. A line that cannot be used is left out and named by
its number and the first thing that is wrong with it; the others are read. Invented values.
"""

# The characters a phone can put into a name are meant.
# ruff: noqa: RUF001

import random
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trainsync.modules.apple_health.lines import (
    LinesRead,
    lines_of,
    read_lines,
    source_name,
)
from trainsync.modules.apple_health.schemas import (
    INGEST_BODY_EXAMPLE,
    PROBLEM_TEXTS,
    IngestProblem,
    ProblemCode,
)
from trainsync.modules.body.models import MeasurementKind, TotalKind
from trainsync.modules.body.repository import SampleValue
from trainsync.modules.body.totals import DayTotal

NOW = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
ISTANBUL = timezone(timedelta(hours=3))
WEIGHED_AT = datetime(2026, 10, 18, 7, 42, 10, tzinfo=ISTANBUL)
WEIGHT = "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home"
THE_WEIGHT = SampleValue(MeasurementKind.WEIGHT, WEIGHED_AT, Decimal("78.40"), "Xiaomi Home")
DAY = date(2026, 10, 18)


def read(*lines: str, now: datetime = NOW) -> LinesRead:
    return read_lines(list(lines), now)


def problems(result: LinesRead) -> list[tuple[ProblemCode, int | None, int]]:
    """Each problem: its code, its first line, how many lines it left out."""
    assert [p.text for p in result.problems] == [PROBLEM_TEXTS[p.code] for p in result.problems]
    return [(p.code, p.line, p.lines) for p in result.problems]


def steps(value: str, day: str) -> str:
    return f"steps | {value} | count | {day}"


# ---------------------------------------------------------------- the text


def test_the_lines_of_a_text_and_of_a_list_of_texts() -> None:
    """Blank lines go, so none of them has a number; a list holds texts of any number of lines."""
    text = f"\n{WEIGHT}\r\n\n   \n{steps('8214', '2026-10-18')}\n"
    both = [WEIGHT, steps("8214", "2026-10-18")]
    assert [line.strip() for line in lines_of(text)] == both
    assert [line.strip() for line in lines_of([text, "", WEIGHT])] == [*both, WEIGHT]
    assert lines_of(" \n\n") == lines_of([]) == lines_of(["", "\n"]) == []


def test_the_example_of_the_api_document_is_read_without_a_problem() -> None:
    result = read_lines(lines_of(INGEST_BODY_EXAMPLE["samples"]), NOW)
    assert result == LinesRead(
        samples=[
            THE_WEIGHT,
            SampleValue(MeasurementKind.BODY_FAT_PCT, WEIGHED_AT, Decimal("22.10"), "Xiaomi Home"),
        ],
        totals=[DayTotal(TotalKind.STEPS, DAY, Decimal("8214.00"))],
        by_kind={"weight": 1, "body_fat_pct": 1, "steps": 1},
        ignored=0,
        refused=0,
        problems=[],
    )


# ---------------------------------------------------------------- the parts of a line


@pytest.mark.parametrize(
    ("line", "source"),
    [
        (WEIGHT, "Xiaomi Home"),
        ("Weight|78.4|kg|2026-10-18T07:42:10+03:00|Xiaomi Home", "Xiaomi Home"),
        ("body mass | 78.4 | kg | 2026-10-18T07:42:10+03:00", None),
        ("weight | 78.4 | kg | 2026-10-18T07:42:10+03:00 | ", None),
        ("weight | 78.4 | kg | 2026-10-18T07:42:10+03:00 | Scale | hall", "Scale | hall"),
        ("weight | 78.4 | kg | 2026-10-18T07:42:10+03:00 | Scale\r", "Scale"),
    ],
    ids=["five", "without spaces", "four", "an empty source", "a bar in the name", "a CR"],
)
def test_a_line_of_four_or_five_parts(line: str, source: str | None) -> None:
    result = read(line)
    assert result.samples == [
        SampleValue(MeasurementKind.WEIGHT, WEIGHED_AT, Decimal("78.40"), source)
    ]
    assert (result.by_kind, problems(result)) == ({"weight": 1}, [])


def test_a_line_of_three_parts_is_refused() -> None:
    result = read("78,4 | kg | 2026-10-18T07:42:10+03:00", "a name of somebody", WEIGHT)
    assert (result.samples, result.refused) == ([THE_WEIGHT], 2)
    assert problems(result) == [(ProblemCode.PARTS, 1, 2)]


def test_each_kind_of_sample_and_of_total() -> None:
    at = "2026-10-18T07:42:10+03:00"
    result = read(
        f"weight | 172.842 | lb | {at} | A",
        f"body fat percentage | 0,221 | % | {at} | A",
        f"lean body mass | 61.2 | kg | {at} | A",
        f"height | 1.78 | m | {at} | A",
        f"resting heart rate | 52 | count/min | {at} | B",
        f"steps | 8214 | count | {at} | A",
        f"active calories | 1725.222 | kJ | {at} | A",
    )
    assert [(s.kind.value, s.value, s.source_name) for s in result.samples] == [
        ("weight", Decimal("78.40"), "A"),
        ("body_fat_pct", Decimal("22.10"), "A"),
        ("lean_mass_kg", Decimal("61.20"), "A"),
        ("height_cm", Decimal("178.00"), "A"),
        ("resting_hr", Decimal("52.00"), "B"),
    ]
    assert result.totals == [
        DayTotal(TotalKind.STEPS, DAY, Decimal("8214.00")),
        DayTotal(TotalKind.ACTIVE_KCAL, DAY, Decimal("412.34")),
    ]
    assert list(result.by_kind.values()) == [1] * 7
    assert (result.ignored, result.refused, result.problems) == (0, 0, [])


def test_a_kind_that_is_not_taken_is_ignored_and_named() -> None:
    result = read("Kilo | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home", WEIGHT)
    assert (result.samples, result.ignored, result.refused) == ([THE_WEIGHT], 1, 0)
    assert problems(result) == [(ProblemCode.UNKNOWN_KIND, 1, 1)]


# ---------------------------------------------------------------- the first fault of a line


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("kilo | 78.4", ProblemCode.PARTS),
        ("kilo | 78.4 kg | | Oct 18", ProblemCode.UNKNOWN_KIND),
        ("weight | 78.4 kg | | Oct 18", ProblemCode.VALUE),
        ("weight | 0 | | Oct 18", ProblemCode.UNIT_MISSING),
        ("weight | 0 | g | Oct 18", ProblemCode.UNIT),
        ("active energy | 1,234 | | Oct 18", ProblemCode.UNIT_MISSING),
        ("active energy | 1,234 | cal | Oct 18", ProblemCode.UNIT),
        ("active energy | 1,234 | kcal | Oct 18", ProblemCode.VALUE_TWO_READINGS),
        ("weight | 0 | kg | Oct 18", ProblemCode.VALUE_RANGE),
        ("weight | 900 | kg | 1899-12-31T00:00:00Z", ProblemCode.VALUE_RANGE),
        ("weight | 78.4 | kg | Oct 18", ProblemCode.START_DATE),
        ("steps | 1000000 | | Oct 18", ProblemCode.VALUE_RANGE),
        ("steps | 0 | | Oct 18", ProblemCode.DAY),  # C4: ignored only without a fault
        ("steps | 0 | | 1899-12-31", ProblemCode.DATE_RANGE),
    ],
)
def test_of_several_faults_the_first_is_named(line: str, code: ProblemCode) -> None:
    """C2: parts, kind, value not a plain number, unit, two readings, range, date."""
    assert problems(read(WEIGHT, line)) == [(code, 2, 1)]


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("text", "at"),
    [
        ("2026-10-18T07:42:10+03:00", datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)),
        ("2026-10-18T04:42:10Z", datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)),
        ("2026-10-17T21:42:10-07:00", datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)),
        ("2026-10-19T09:00:00Z", NOW + timedelta(days=1)),
        ("1900-01-01T00:00:00+03:00", datetime(1899, 12, 31, 21, 0, tzinfo=UTC)),
    ],
)
def test_the_start_of_a_sample(text: str, at: datetime) -> None:
    [sample] = read(f"weight | 78.4 | kg | {text}").samples
    assert sample.measured_at == at


@pytest.mark.parametrize(
    "text",
    [
        "",
        "2026-10-18",
        "2026-10-18T07:42:10",
        "2026-02-30T07:42:10+03:00",
        "Oct 18, 2026 at 7:42 AM",
        "18.10.2026 07:42",
        "1792297330",
    ],
)
def test_a_sample_needs_a_time_and_an_offset(text: str) -> None:
    result = read(f"weight | 78.4 | kg | {text} | Scale")
    assert (result.samples, result.refused) == ([], 1)
    assert problems(result) == [(ProblemCode.START_DATE, 1, 1)]


@pytest.mark.parametrize(
    ("line", "day"),
    [
        (steps("8214", "2026-10-18"), DAY),
        # The day as the phone wrote it. Both are the day before in UTC.
        (steps("8214", "2026-10-18T00:00:00+03:00"), DAY),
        (steps("8214", "2026-10-18T23:30:00+14:00"), DAY),
        (steps("8214", "2026-10-17T23:30:00-07:00"), date(2026, 10, 17)),  # the 18th in UTC
        (steps("8214", "1900-01-01"), date(1900, 1, 1)),
    ],
)
def test_the_day_of_a_total_is_the_one_the_phone_wrote(line: str, day: date) -> None:
    result = read(line)
    assert result.totals == [DayTotal(TotalKind.STEPS, day, Decimal("8214.00"))]
    assert (result.by_kind, result.problems) == ({"steps": 1}, [])


@pytest.mark.parametrize("text", ["", "2026-02-30", "18.10.2026", "2026-10-18T00:00:00", "count"])
def test_a_total_needs_its_day(text: str) -> None:
    result = read(steps("8214", text))
    assert (result.totals, result.refused) == ([], 1)
    assert problems(result) == [(ProblemCode.DAY, 1, 1)]


@pytest.mark.parametrize("day", ["2026-W42", "2026-W42-7", "2026W42", "2026W427", "20261018"])
@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("steps | 8214 | count | {day}", ProblemCode.DAY),
        ("steps | 8214 | count | {day}T07:42:10+03:00", ProblemCode.DAY),
        ("weight | 78.4 | kg | {day}T07:42:10+03:00", ProblemCode.START_DATE),
    ],
    ids=["a total's day", "a total's day with a time", "a sample"],
)
def test_a_date_is_year_month_and_day_with_hyphens(line: str, code: ProblemCode, day: str) -> None:
    """H3: no other form of ISO 8601. A week alone would be its Monday, the 12th, and no phone is
    known to write the exact ones."""
    result = read(line.format(day=day))
    assert (result.samples, result.totals, result.refused) == ([], [], 1)
    assert problems(result) == [(code, 1, 1)]


@pytest.mark.parametrize(
    "line",
    [
        "weight | 78.4 | kg | 1899-12-31T23:59:59+03:00",
        "weight | 78.4 | kg | 0001-01-01T00:00:00+03:00",  # no such moment in UTC
        "weight | 78.4 | kg | 2026-10-19T09:00:01Z",
        "weight | 78.4 | kg | 9999-12-31T23:59:59-03:00",
        steps("8214", "1899-12-31"),
        steps("8214", "0001-01-01"),
        steps("8214", "2026-10-19T12:00:01+03:00"),
        steps("8214", "2026-10-20"),
        steps("8214", "9999-12-31"),
    ],
)
def test_a_date_before_1900_or_more_than_a_day_ahead_is_refused(line: str) -> None:
    result = read(line)
    assert (result.samples, result.totals, result.refused) == ([], [], 1)
    assert problems(result) == [(ProblemCode.DATE_RANGE, 1, 1)]


def test_a_plain_day_is_more_than_a_day_ahead_when_it_is_so_everywhere() -> None:
    """It names no zone. At 23:00 UTC it is the 19th in Istanbul, where the 20th begins in 22
    hours; the 21st begins more than a day from now in every zone there is."""
    late = datetime(2026, 10, 18, 23, 0, tzinfo=UTC)
    assert problems(read(steps("5", "2026-10-20"), now=late)) == []
    assert problems(read(steps("5", "2026-10-21"), now=late)) == [(ProblemCode.DATE_RANGE, 1, 1)]


# ---------------------------------------------------------------- the totals of a day


def test_a_total_of_0_is_left_out_without_a_problem() -> None:
    """Judged as it would be stored, and before the totals of a day are compared (C4)."""
    result = read(
        steps("0", "2026-10-16"),
        steps("0.004", "2026-10-17"),
        steps("0", "2026-10-18"),
        steps("8214", "2026-10-18"),
    )
    assert result.totals == [DayTotal(TotalKind.STEPS, DAY, Decimal("8214.00"))]
    assert (result.ignored, result.refused, result.problems) == (3, 0, [])
    assert result.by_kind == {"steps": 1}


def test_different_totals_of_one_day_are_all_refused() -> None:
    """Of one kind and day alone: the energy of that day and the steps of the next are read."""
    result = read(
        steps("1200", "2026-10-17"),
        "active energy | 412 | kcal | 2026-10-17",
        steps("9800", "2026-10-17T00:00:00+03:00"),
        steps("8214", "2026-10-18"),
        steps("1200", "2026-10-17"),
    )
    assert result.totals == [
        DayTotal(TotalKind.ACTIVE_KCAL, date(2026, 10, 17), Decimal("412.00")),
        DayTotal(TotalKind.STEPS, DAY, Decimal("8214.00")),
    ]
    assert (result.by_kind, result.refused) == ({"active_kcal": 1, "steps": 1}, 3)
    assert problems(result) == [(ProblemCode.SEVERAL_TOTALS, 1, 3)]


def test_equal_totals_of_one_day_are_one() -> None:
    """Equal as they would be stored. Each line counts as used."""
    result = read(
        steps("8214", "2026-10-18"),
        steps("8214.0", "2026-10-18T00:00:00+03:00"),
        steps("8213,999999", "2026-10-18"),
    )
    assert result.totals == [DayTotal(TotalKind.STEPS, DAY, Decimal("8214.00"))]
    assert (result.by_kind, result.refused, result.problems) == ({"steps": 3}, 0, [])


# ---------------------------------------------------------------- the source's name


@pytest.mark.parametrize(
    ("sent", "name"),
    [
        ("  Xiaomi Home ", "Xiaomi Home"),
        ("Example’s iPhone", "Example’s iPhone"),
        ("Saat \t  2", "Saat 2"),
        ("Yağız", "Yağız"),  # g and a breve become one letter
        ("a" * 120, "a" * 100),
        ("a" * 99 + " b", "a" * 99),
        ("😀" * 101, "😀" * 100),
        ("a\x00b", "ab"),  # PostgreSQL stores neither of these two
        ("a\ud800b", "ab"),
        ("", None),
        ("  ", None),
        ("\x00", None),
    ],
)
def test_a_source_s_name_has_one_form(sent: str, name: str | None) -> None:
    assert source_name(sent) == name
    if name is not None:
        assert source_name(name) == name


@pytest.mark.parametrize(
    ("sent", "name"),
    [
        ("a" + " " * 398 + "b", "a b"),  # b is the 400th
        ("a" + " " * 399 + "b", "a"),
        ("a" + " " * 399 + "b" * 1_000, "a"),
        # Counted as they were sent: this letter came as four characters.
        ("\u03b1\u0313\u0300\u0345" + " " * 395 + "bc", "\u1f82 b"),
        ("\u03b1\u0313\u0300\u0345" * 100, "\u1f82" * 100),
        # What goes out of a name, and the white space before it, do not use the 400 up.
        (" \t\u00a0" * 400 + "Scale", "Scale"),
        ("\x00" * 400 + " " * 400 + "Scale", "Scale"),
        ("a" + "\x00\ud800" * 400 + "b", "ab"),
    ],
    ids=[
        "400",
        "401",
        "1,400",
        "a letter of four",
        "100 letters of four",
        "white space first",
        "NUL and white space first",
        "what is not stored",
    ],
)
def test_of_a_long_name_the_first_400_characters_are_read(sent: str, name: str) -> None:
    """E1. A name is cut before it is normalized, which takes time with the square of its length."""
    assert source_name(sent) == name


def test_a_sample_has_its_source_s_name_in_that_form() -> None:
    [sample] = read(f"{WEIGHT.rsplit('|', 1)[0]}| Example’s  iPhone").samples
    assert sample.source_name == "Example’s iPhone"


# ---------------------------------------------------------------- counts and problems


def test_no_line_at_all_is_a_problem_of_its_own() -> None:
    assert read() == LinesRead(
        samples=[],
        totals=[],
        by_kind={},
        ignored=0,
        refused=0,
        problems=[
            IngestProblem(
                code=ProblemCode.NO_SAMPLES,
                line=None,
                lines=0,
                text=PROBLEM_TEXTS[ProblemCode.NO_SAMPLES],
            )
        ],
    )
    # A total of 0 is a line that came.
    assert read(steps("0", "2026-10-18")).problems == []


def test_one_bad_line_among_200_leaves_the_others() -> None:
    lines = [
        f"weight | 78.{n:03d}9 | kg | {(NOW - timedelta(hours=n)).isoformat()} | Scale"
        for n in range(200)
    ]
    lines[41] = "weight | 78.4 | kg | Oct 14, 2026 at 9:00 AM | Scale"
    result = read(*lines)
    assert (len(result.samples), result.by_kind, result.refused) == (199, {"weight": 199}, 1)
    assert problems(result) == [(ProblemCode.START_DATE, 42, 1)]


def test_a_problem_has_its_first_line_and_the_number_of_its_lines_in_that_order() -> None:
    """The two totals of the 17th are known to differ only after the last line, and their problem
    still stands where its first line does. The blank line has no number."""
    text = "\n".join(
        [
            WEIGHT,
            "",
            steps("1200", "2026-10-17"),  # 2
            "weight | 78.4 | kg | Oct 18",  # 3
            "bmi | 24 | | 2026-10-18T07:42:10+03:00",  # 4
            "weight | 78.5 | kg | 18.10.2026",  # 5
            steps("9800", "2026-10-17"),  # 6
        ]
    )
    result = read_lines(lines_of(text), NOW)
    assert problems(result) == [
        (ProblemCode.SEVERAL_TOTALS, 2, 2),
        (ProblemCode.START_DATE, 3, 2),
        (ProblemCode.UNKNOWN_KIND, 4, 1),
    ]
    assert (result.ignored, result.refused) == (1, 4)


def test_no_problem_holds_a_word_of_the_lines() -> None:
    """A line with its parts in another order has a person's name where the number belongs."""
    canary = "Canary’s iPhone"
    at = "2026-10-18T07:42:10+03:00"
    result = read(
        canary,
        f"{canary} | 78.4 | kg | {at}",
        f"weight | {canary} | kg | {at}",
        f"weight | 78.4 | {canary} | {at}",
        f"weight | 78.4 | kg | {canary}",
        f"steps | 8214 | {canary} | {canary}",
    )
    assert [p.lines for p in result.problems] == [1] * 6
    assert "Canary" not in repr(result)


USABLE = [
    "weight | {n}.5 | kg | 2026-10-{d:02d}T07:42:10+03:00 | Scale",
    "body fat percentage | 0.{n} | % | 2026-10-{d:02d}T07:42:10+03:00 | Scale",
    "resting heart rate | {n} | | 2026-10-{d:02d}T00:00:00+03:00",
]
A_TOTAL = [
    "steps | {n} | count | 2026-10-{d:02d}",
    "active calories | {n} | kcal | 2026-10-{d:02d}T00:00:00+03:00",
]
UNUSABLE = {
    "nothing at all": ProblemCode.PARTS,
    "blood glucose | {n} | mg/dL | 2026-10-{d:02d}T07:42:10+03:00": ProblemCode.UNKNOWN_KIND,
    "weight | {n} kg | kg | 2026-10-{d:02d}T07:42:10+03:00": ProblemCode.VALUE,
    "weight | {n} | | 2026-10-{d:02d}T07:42:10+03:00": ProblemCode.UNIT_MISSING,
    "steps | {n},200 | | 2026-10-{d:02d}": ProblemCode.VALUE_TWO_READINGS,
    "weight | {n}000 | kg | 2026-10-{d:02d}T07:42:10+03:00": ProblemCode.VALUE_RANGE,
    "weight | {n} | kg | 2026-10-{d:02d}": ProblemCode.START_DATE,
    "steps | {n} | | {d}.10.2026": ProblemCode.DAY,
    "weight | {n} | kg | 1826-10-{d:02d}T07:42:10+03:00": ProblemCode.DATE_RANGE,
}


def test_the_counts_add_up_to_the_lines_over_made_up_mixtures() -> None:
    """Every line that is not blank is in one count alone: used, ignored or refused."""
    rng = random.Random(92)
    seen: Counter[ProblemCode | None] = Counter()
    for _ in range(300):
        lines: list[str] = []
        codes: list[ProblemCode | None] = []
        of_day: defaultdict[tuple[int, int], dict[int, int]] = defaultdict(dict)
        zeros = 0
        for _ in range(rng.randint(1, 40)):
            n, d = rng.randint(10, 60), rng.randint(1, 18)
            draw = rng.random()
            if draw < 0.4:
                lines.append(rng.choice(USABLE).format(n=n, d=d))
                codes.append(None)
            elif draw < 0.65:
                which = rng.randrange(2)
                value = rng.choice([0, 20, 30])
                zeros += value == 0
                if value:
                    of_day[which, d][len(lines)] = value
                lines.append(A_TOTAL[which].format(n=value, d=d))
                codes.append(None)
            else:
                line, code = rng.choice(list(UNUSABLE.items()))
                lines.append(line.format(n=n, d=d))
                codes.append(code)
        for values in of_day.values():
            if len(set(values.values())) > 1:
                for index in values:
                    codes[index] = ProblemCode.SEVERAL_TOTALS
        expected = Counter(code for code in codes if code is not None)

        result = read(*lines)

        used = sum(result.by_kind.values())
        assert used + result.ignored + result.refused == len(lines)
        assert result.ignored == zeros + expected[ProblemCode.UNKNOWN_KIND]
        assert Counter({p.code: p.lines for p in result.problems}) == expected
        assert [p.line for p in result.problems] == sorted(
            codes.index(code) + 1 for code in expected
        )
        assert (
            len(result.samples)
            + sum(len(values) for values in of_day.values() if len(set(values.values())) == 1)
            == used
        )
        seen.update(codes)
    assert {code for code in seen if code is not None} == {
        *UNUSABLE.values(),
        ProblemCode.SEVERAL_TOTALS,
    }
