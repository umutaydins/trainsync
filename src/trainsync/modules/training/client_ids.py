"""Client ids derived from a name (ADR 0017): the same name always gives the same id, so a write
that is repeated stores nothing twice. The bot's commands and check-in and the Hevy import
(P9.14) derive theirs here; `training` owns client ids, so every module may call it."""

import uuid

# uuid5 namespace of every derived client id. Never change it: the stored ids were made in it.
CLIENT_ID_NAMESPACE = uuid.UUID("6c1d1f0e-3b5a-4f0e-9a51-7b1f2f3c8e10")


def client_id(name: str) -> uuid.UUID:
    """`tg:{chat}:{update}:{n}` (bot commands), `checkin:{date}:{exercise}:{set}` (check-in),
    `hevy:{workout}` and `hevy:{workout}:{exercise}:{set}` (Hevy import)."""
    return uuid.uuid5(CLIENT_ID_NAMESPACE, name)
