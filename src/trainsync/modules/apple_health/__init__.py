"""Apple Health by an iOS Shortcut (P9.2, ADR 0049): one token per user, which opens
`POST /v1/health/ingest` and no other route, and that route. The samples and the totals of a day
go into the tables of `modules/body`, which does not know how they came in.

As it stands, the four routes are contracts: they refuse a caller without a credential and answer
`501` to everybody else. `lines.py` reads what a Shortcut sends (`kinds.py` the names and units,
`amounts.py` a value); no route calls it yet."""
