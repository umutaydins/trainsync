"""P9.3: the texts of an import's refusals and faults say what the code does: a number in a text is
the constant or the setting it names, a size is never said above its bound, and every code has its
text."""

import pytest

from tests.conftest import make_settings
from trainsync.core.settings import GIB, MIB
from trainsync.modules.apple_health.import_schemas import (
    CREDENTIAL_REFUSED,
    FAULT_TEXTS,
    PIECE_BYTES,
    PIECE_TOO_LARGE,
    TOO_MANY_IMPORTS,
    fault_text,
    file_too_large,
    size_text,
    wrong_offset,
)
from trainsync.modules.apple_health.models import ImportFault


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (1 * MIB, "1 MB"),
        (1 * GIB - 1, "1023.9 MB"),
        (1 * GIB, "1 GB"),
        (1 * GIB + 1, "1 GB"),
        (3 * GIB // 2, "1.5 GB"),
        (int(1.46 * GIB), "1.4 GB"),  # down, never up: a bound said above itself is untrue
        (4 * GIB, "4 GB"),
        (16 * GIB, "16 GB"),
        (1_000_000_000, "953.6 MB"),
    ],
)
def test_a_size_is_said_rounded_down(size: int, text: str) -> None:
    assert size_text(size) == text


def test_the_texts_of_the_default_bounds_are_the_planned_ones() -> None:
    settings = make_settings()
    assert file_too_large(settings.health_import_max_bytes) == (
        "trainsync takes an export of up to 1 GB (1,073,741,824 bytes). This file is larger."
    )
    assert fault_text(ImportFault.XML_TOO_LARGE, settings) == (
        "This export is larger than 4 GB when unpacked, which trainsync does not read."
    )
    lower = make_settings(health_import_max_bytes=3 * GIB // 2, health_import_max_xml_bytes=MIB)
    assert "up to 1.5 GB (1,610,612,736 bytes)" in file_too_large(lower.health_import_max_bytes)
    assert "larger than 1 MB when" in fault_text(ImportFault.XML_TOO_LARGE, lower)


def test_the_numbers_in_the_texts_are_the_constants() -> None:
    assert PIECE_BYTES == 8_388_608
    assert "at most 8,388,608 bytes" in PIECE_TOO_LARGE
    assert TOO_MANY_IMPORTS.startswith("At most three imports can be started in 24 hours.")
    assert "it ran out 24 hours after the import was opened" in CREDENTIAL_REFUSED
    assert "stopped three times" in FAULT_TEXTS[ImportFault.STOPPED_TOO_OFTEN]
    # As the piece's address takes it: digits alone.
    assert wrong_offset(25_165_824).endswith("starts at byte 25165824.")


def test_every_fault_has_its_text() -> None:
    settings = make_settings()
    assert set(FAULT_TEXTS) == set(ImportFault) - {ImportFault.XML_TOO_LARGE}
    assert all(fault_text(fault, settings) for fault in ImportFault)
