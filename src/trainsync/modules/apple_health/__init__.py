"""Apple Health by an iOS Shortcut (P9.2, ADR 0049): one token per user, which opens
`POST /v1/health/ingest` and no other route, and that route. The samples and the totals of a day
go into the tables of `modules/body`, which does not know how they came in.

`router.py` shows, makes and removes the token (`repository.py`); `ingest_router.py` takes what a
Shortcut sends, up to a limit (`limits.py`), and `lines.py` reads it (`kinds.py` the names and
units, `amounts.py` a value)."""
