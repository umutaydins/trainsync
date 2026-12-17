"""Body measurements per user (P9.1, ADR 0042): the `body_measurements` table, one row per sample
of a kind, unique per user by its dedup key, and the `/v1/body` routes (`router.py`). Beside them
`daily_totals`, one value of steps and of active energy per day (P9.2, ADR 0049): `totals.py`
writes and reads it, for `POST /v1/health/ingest` (`modules/apple_health`) and for
`GET /v1/body/daily-totals`."""
