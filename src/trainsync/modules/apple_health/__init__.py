"""Apple Health by an iOS Shortcut (P9.2, ADR 0049): one token per user, which opens
`POST /v1/health/ingest` and no other route, and that route. The samples and the totals of a day
go into the tables of `modules/body`, which does not know how they came in.

`router.py` shows, makes and removes the token (`repository.py`); `ingest_router.py` takes what a
Shortcut sends, up to a limit (`limits.py`), and `lines.py` reads it (`kinds.py` the names and
units, `amounts.py` a value).

The import of the Health app's export file (P9.3, ADR 0050) is being built. Its contract: the
table (`models.py`), the bodies, codes and texts (`import_schemas.py`), the routes of a signed-in
user (`import_router.py`) and the two under the import's own token (`upload_router.py`, with
`import_repository.py`), and how they refuse (`refusals.py`); the import's file on the shared
volume (`upload.py`). The reader of a file (`export_read.py`: the zip in `export_zip.py`, its XML
in `export_xml.py`, the staging file in `staging.py`), which no job calls yet."""
