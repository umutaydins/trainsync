"""P9.17 (A20): the account export holds no bytes, since JSON has none: every binary column of an
exported table is a secret or an internal column, so a new one fails here before it fails the
export."""

from sqlalchemy import LargeBinary

from trainsync.modules.models import Base
from trainsync.modules.users.export import INTERNAL_COLUMNS, SECRET_COLUMNS, owned_tables


def test_every_binary_column_of_an_exported_table_is_a_secret_or_internal() -> None:
    exported = [Base.metadata.tables["users"], *owned_tables()]
    binary = {
        f"{table.name}.{column.name}"
        for table in exported
        for column in table.c
        if isinstance(column.type, LargeBinary)
    }
    # The walk sees the binary columns it must: a session's token and a routine's payload hash.
    assert {"sessions.token_hash", "hevy_routines.payload_hash"} <= binary
    left = {name for name in binary if name.split(".")[1] not in SECRET_COLUMNS | INTERNAL_COLUMNS}
    assert left == set()
