# 0050 — Apple Health export: an upload in pieces straight to the API, read as a stream in the worker

- Status: accepted (by the lead under the Hevy delegation, 2026-12-20; the owner reviews it at the checkpoint of Phase 9)
- Date: 2026-12-20

## Context
The Health app's "Export All Health Data" makes a zip of up to hundreds of MB that holds an XML of up to 2.4 GB that has
been seen. The XML's name changes with the phone's language, its DTD is broken on iOS 16.0 and 16.1, its records repeat,
and neither their order nor the order of their sources is in the file (`docs/research/apple-health-export-file.md`).
Production is reachable only through Tailscale Funnel, whose upload speed nobody has measured
(`docs/research/large-uploads-through-funnel.md`). The web runs on Vercel, whose functions take small bodies. The worker
is one process with one event loop and 512 MB, shared by every user's messages, syncs and cron jobs. P9.3's spec was
written before accounts existed and before anybody had read about the file: one request for the whole file, a fixed
path inside the zip, and `iterparse`.

## Decision
1. **Pieces of up to 8 MiB**, each sent at the byte where the server's count stands. A piece sent again changes nothing;
   any other offset is answered with the count, so the sender goes on from there after a break. The last piece queues
   the read; there is no "finished" step.
2. **A token per import**, as ADR 0011's update (P9.3) says: made through the BFF, shown once, stored as its SHA-256,
   valid for 24 hours, sent in the `Authorization` header, opening the two upload routes of its import and nothing else.
3. **The file in a volume shared by `api` and `worker`**, one directory per import, in no backup. It is removed when the
   import ends however it ends, when it is cancelled or expires, when the account is deleted, and by a sweep of
   anything left.
4. **The main XML is found by its start** (`<!DOCTYPE HealthData` or `<HealthData`), not by its name. Nothing is
   unpacked to disk, and no name from the zip is used as a path, logged or answered.
5. **Every bound is counted on what was read**: the upload, all files together, the zip's members and central
   directory (read from its end record before `zipfile` builds a member list), the XML's bytes, the ratio, the header,
   one token the parser holds (by its own byte index), the depth, a value's length, the sources and the samples
   (`docs/log/P9.3-brief.md`, Plan, "Point 5").
6. **The DTD is cut away before the parser sees it**; `pyexpat` with handlers builds no tree. No new dependency.
7. **The read runs in a thread of the worker.** The records of totals go without their exact repeats into a SQLite file
   beside the upload. Nothing is written to PostgreSQL before the read has ended; then batches of 1,000, each behind
   the user's row, which the Shortcut's ingest now takes too (after its token's row). A killed or stopped worker reads
   the file again from its start, at most three times.
8. **A sample keeps ADR 0042's key** under the source `apple_health_export`.
9. **The day of a record is its local day in the account's time zone**; the offset in the file only places the moment,
   so an export of the same history with another offset changes nothing.
10. **A day's total is the source with the largest sum that day**, written under `apple_health_export`; of two values
    of a day the larger stays, as ADR 0049 has it.
11. **Totals only from a file read to its end**; samples stored before a fault stay, and the answer says how many.

## Alternatives considered
- One request for the whole file: a break at 90 % starts from zero, and nobody has shown a long upload through the
  Funnel holding (research).
- The tus protocol or a library for it: a dependency, for what a few lines do.
- The upload through the BFF: Vercel's body limits.
- A store for objects with signed addresses: none in the stack.
- Unpacking to disk: space for 4 GB, and names from the zip used as paths.
- `iterparse`: as fast (measured), but its parser is hidden, so one endless token cannot be bounded.
- `defusedxml`, or lxml with `recover`: a dependency, and memory.
- Repeats dropped in memory: 172 to 471 MB for 2M records, against 27 MB for the SQLite file (measured).
- The read in the event loop: the loop stands still for the whole read (27.5 s for 1 GB, measured). In a process of its
  own: 10 ms gained for a second entry point, the passing of results and a kill of its own.
- A day's total per hour or by interval: each needs an order of sources the file lacks, or a Watch told by its name, and
  each doubles a day an app writes as one record (measured on made-up days).
- A lock row of its own, or an advisory lock: the user's row serves both writers.
- A setting of its own for the upload's origin: one more value that must equal two others.

## Consequences
- The upload is the first route a browser on another origin calls: CORS for two paths and one origin, without
  credentials (ADR 0011's update). A preview deployment on Vercel cannot upload.
- The most private file this server holds (the whole Health history) lies on the Mac's disk for minutes to a day.
- A day split between two devices without a Shortcut is too low, and an app low in Health's order that counts more is
  too high. The web must not hide it (P9.20).
- Files above 1 GiB, XML above 4 GiB, a ratio above 100 and zips of more than 50,000 members are refused; the first three
  are settings.
- A killed worker costs a second read of the file.
- P9.2's ingest takes the user's row after its token's, so that it and an import take turns.
- How long an upload lasts is decided by the owner's Funnel; owner check 70 measures it.

## Update (as built, 2026-12-20)
Three points of the decision read otherwise in the code as built (P9.3, parts 1 and 3; accepted by the lead as C1 and
C2 in `docs/log/P9.3-brief.md`). Where they differ, this section counts.
- **Point 5, the member list.** It is bounded on the one read `zipfile` makes of it, not on the zip's end record parsed
  by hand: while the list is read, no read may be larger than 8 MiB and what one read brings may hold no more than
  50,000 members (`CountedUpload`, `LIST_BYTES`, `MAX_MEMBERS` in `modules/apple_health/export_zip.py`), whatever the
  end record says. `zipfile`'s reading of zip64 differs between patch releases of Python 3.12; each reads the list in
  one read.
- **Point 7, a killed worker.** A file is read at most three times in all (`MAX_READS`); the claim after the third
  fails the import (`stopped_too_often`).
- **Point 11, what a fault keeps.** Nothing is written to PostgreSQL before the read has ended (point 7). After a fault
  of the XML (`damaged_ios16`, `damaged`, `no_health_data`, `token_too_long`, `too_deep`) the samples read before it are
  written and no total; after `damaged_zip`, `ratio` or `xml_too_large` nothing is written, since a member's CRC-32 is
  known only at its end and what was read before cannot be trusted.

## Update (M8, 2026-12-23)
Accepted by the lead under the Hevy delegation (`docs/log/M8-brief.md`, Gate 1, A1 and A7); the owner reviews it at
the checkpoint of Phase 9.
- **Point 1, a broken piece.** A piece never shortens the file: what a broken one left beyond the count is written
  over by the next pieces. A cut can take bytes of another request for the same piece, which the count holds or is
  about to hold: the page's retry after a break that the server has not noticed is such a second request (P9.20's QA,
  finding 1). Until M8 the file was cut back to a piece's offset before the piece was written and again on a fault.
  Two requests for one place that carry different bytes are still not locked against each other. Where the bytes
  differ in a member that the read does not take (a route), the import ends `done` and nothing is read from there.
  Where they differ in the zip's member list, which is read first, the import can fail (`damaged_zip`) with nothing
  stored (`docs/log/M8-qa.md`, finding 3). Where they lie in the health data, the read fails: by the zip's CRC-32
  (`damaged_zip`), or, when the XML breaks before the member's end is reached, by a fault of the XML, after which the
  samples read before it are kept (point 11 of the update above). A value that neither file holds can be among them:
  QA stored a weight of 81.20 kg from two exports of exactly the same size, with the XML stored unpacked in the zip,
  of which one holds 71.20 and the other 84.90; the import ended `failed`, `damaged`, and the value stayed
  (`docs/log/M8-qa.md`, finding 2). With deflated zips it was not seen in 600 made-up files (M8's log). It needs a
  sender that goes on with another file of exactly the same size while its first request for the piece is still open.
  In one such order (the first request counted while the second is under way, which then breaks off) the cuts spoiled
  the file before M8 (`not_a_zip`, nothing stored), and the value is stored since. Whether point 11 stays, or the
  requests of one import are locked against each other, is the owner's to decide at the checkpoint of Phase 9.
