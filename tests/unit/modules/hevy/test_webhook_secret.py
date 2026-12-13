"""P9.15, ADR 0040 "Webhook": the Hevy webhook secret's pure parts. A new secret is 32 random
bytes (43 URL-safe characters), handed out as `Bearer <secret>`, stored as its SHA-256 only, and
read back from a presented `Authorization` value with or without the `Bearer ` scheme."""

import hashlib
import string

import pytest

from trainsync.modules.hevy.webhook_secret import (
    header_value,
    new_secret,
    presented_secret,
    secret_hash,
)

# Plainly not a secret of any user: a stand-in with the shape of one.
TOKEN = "fake-webhook-secret-for-tests-0000000000000"
URL_SAFE = set(string.ascii_letters + string.digits + "-_")


def test_a_new_secret_is_43_url_safe_characters_and_never_the_same() -> None:
    secrets = {new_secret() for _ in range(50)}
    assert len(secrets) == 50
    for secret in secrets:
        assert len(secret) == 43
        assert set(secret) <= URL_SAFE


def test_the_header_value_is_bearer_and_the_secret() -> None:
    assert header_value(TOKEN) == f"Bearer {TOKEN}"


def test_only_the_sha256_is_kept() -> None:
    assert secret_hash(TOKEN) == hashlib.sha256(TOKEN.encode()).digest()
    assert len(secret_hash(TOKEN)) == 32


@pytest.mark.parametrize(
    "header",
    [
        f"Bearer {TOKEN}",  # what the answer says to paste
        f"bearer {TOKEN}",  # any case of the scheme
        f"BEARER   {TOKEN}",  # more than one space after it
        f"  {TOKEN}  ",  # the secret alone, white space around it
        TOKEN,  # the secret alone
        f" Bearer {TOKEN}\t",  # white space around the whole value
    ],
)
def test_the_secret_is_read_with_or_without_the_scheme(header: str) -> None:
    assert presented_secret(header) == TOKEN


@pytest.mark.parametrize(
    "header",
    [
        None,  # no header
        "",  # empty
        "   ",  # white space only
        "Bearer",  # the scheme alone
        "Bearer   ",  # the scheme and white space
        f"Basic {TOKEN}",  # another scheme
        f"Bearer Bearer {TOKEN}",  # the scheme twice
        f"Bearer {TOKEN[:20]} {TOKEN[20:]}",  # white space inside
        f"Bearer {TOKEN}\x00",  # a control character
        f"Bearer {TOKEN}é",  # not ASCII
        "x" * 257,  # longer than 256 characters
    ],
    ids=[
        "no_header",
        "empty",
        "white_space",
        "scheme_alone",
        "scheme_and_white_space",
        "basic_scheme",
        "scheme_twice",
        "space_inside",
        "control_character",
        "not_ascii",
        "too_long",
    ],
)
def test_a_value_that_holds_no_secret_is_none(header: str | None) -> None:
    assert presented_secret(header) is None


def test_256_characters_are_taken() -> None:
    assert presented_secret("x" * 256) == "x" * 256
