"""Derived client ids (ADR 0017; P9.14, A3): the namespace moved from the bot to `training`, and
no id the bot made before the move may change."""

import uuid

from trainsync.modules.chat import common
from trainsync.modules.training.client_ids import CLIENT_ID_NAMESPACE, client_id


def test_the_namespace_keeps_its_value() -> None:
    assert uuid.UUID("6c1d1f0e-3b5a-4f0e-9a51-7b1f2f3c8e10") == CLIENT_ID_NAMESPACE


def test_a_known_name_keeps_its_id() -> None:
    # The id of the first set of a `/log` command, as the bot stored it before the move.
    assert client_id("tg:100:200:0") == uuid.UUID("1c386c4d-bf29-567c-baaa-d34ae92ea46c")


def test_the_bot_derives_its_ids_here() -> None:
    assert common.client_id is client_id
    assert common.CLIENT_ID_NAMESPACE is CLIENT_ID_NAMESPACE
