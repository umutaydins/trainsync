"""Apple Health by an iOS Shortcut (P9.2, ADR 0049), and the import of the Health app's export
file (P9.3, ADR 0050). The samples and the totals of a day of both go into the tables of
`modules/body`, which does not know how they came in.

The Shortcut: one token per user, which opens `POST /v1/health/ingest` and no other route.
`router.py` shows, makes and removes the token (`repository.py`); `ingest_router.py` takes what a
Shortcut sends, up to a limit (`limits.py`), and `lines.py` reads it (`kinds.py` the names and
units, `amounts.py` a value).

The import: a signed-in user opens one (`import_router.py`, with `import_repository.py`; the table
in `models.py`, the bodies, codes and texts in `import_schemas.py`, how the routes refuse in
`refusals.py`) and sends the file in pieces under the import's own token (`upload_router.py`), each
written at its offset into the import's directory on the volume that the API and the worker share
(`upload.py`). The piece that completes the file queues the worker's read (`tasks.py`,
`import_job.py`), which reads the file in a thread (`export_read.py`, with its stop flag: the zip
in `export_zip.py`, its XML in `export_xml.py`, the export's types and units in `kinds.py`, the
samples and the totals of a day by the source with the largest sum in a staging file,
`staging.py`), and then writes them in batches, each behind the user's row (`hold_user` in
`repository.py`), which the ingest takes too, after its token's. The import's directory goes when
the import ends, however it ends. The sweep (`import_sweep.py`) ends an upload that ran out and a
read whose worker stopped, queues again a read that waited, deletes rows 30 days after their end
and removes stray directories."""
