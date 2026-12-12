"""P9.16, ADR 0042: a day's value ranks its samples by source before time; `hevy` ranks lowest,
so a Hevy value counts only on a day without a sample of that kind from another source."""

from trainsync.modules.body.daily import SOURCE_RANK
from trainsync.modules.body.models import MeasurementSource


def test_every_source_has_a_rank_and_hevy_s_is_the_lowest() -> None:
    # A source left out would rank NULL in the query's CASE and sort last by accident.
    assert set(SOURCE_RANK) == set(MeasurementSource)
    others = [rank for source, rank in SOURCE_RANK.items() if source != MeasurementSource.HEVY]
    # A lower rank wins: Hevy's number is the largest.
    assert SOURCE_RANK[MeasurementSource.HEVY] > max(others)
