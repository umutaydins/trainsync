"""The shape a Hevy API key must have before Hevy is asked (P9.12): what an HTTP header can carry,
and nothing guessed about Hevy's own format."""

import pytest
from pydantic import SecretStr

from trainsync.modules.hevy.router import clean_key


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("abc-123_XYZ", "abc-123_XYZ"),
        ("  abc-123\n", "abc-123"),
        ("\tabc-123  ", "abc-123"),
        ("!~" + "k" * 254, "!~" + "k" * 254),  # 256: the longest, and both ends of the range
        ("", None),
        ("   \n\t", None),
        ("k" * 257, None),
        ("abc 123", None),
        ("abc\n123", None),
        ("anahtar-ş", None),
        ("abc\x7f", None),
    ],
    ids=[
        "plain",
        "spaces around",
        "tab and spaces around",
        "256 visible characters",
        "empty",
        "white space only",
        "257 characters",
        "inner space",
        "inner newline",
        "non-ascii letter",
        "del",
    ],
)
def test_clean_key(sent: str, kept: str | None) -> None:
    cleaned = clean_key(SecretStr(sent))
    assert (cleaned.get_secret_value() if cleaned is not None else None) == kept
