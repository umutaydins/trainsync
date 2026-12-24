# Importing your Apple Health history (Phase 9)

<!-- For whoever edits this page: scripts/compose_smoke.sh cuts the blocks between the `cut` marks out of it and runs
them, tests/unit/modules/apple_health/test_import_guide.py compares its lines, tables and numbers with the code, and
web/tests/health-import-words.test.ts reads two of its tables and the heading of section 3, which the web app's page
links to: keep that heading, or change the link in web/src/features/health/types.ts with it. -->

The Shortcut of [the other guide](apple-health-shortcut.md) sends your last days. For the years before, the Health
app can write everything it holds into one file, and trainsync can read that file once. This guide makes the file
on your iPhone and sends it from trainsync's web app, on the iPhone itself or on a computer: Me → Apple Health,
`/me/health`. Whoever prefers a terminal sends it with `curl` from a computer instead. Section 5 has both ways.

The design is [ADR 0050](decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md). What is in the
file comes from [this research](research/apple-health-export-file.md).

**How sure each step is.** Nobody has done this with a real iPhone or against the real server yet. The web app's
page is run by our own end-to-end test in Chromium on Linux, against a trainsync on the same computer: with a
made-up export of three pieces, a piece broken off and one stored whose answer was lost, a reload in the middle, a
second tab and a cancel; and with a file that is no zip. Nobody has used the page in another browser, Safari on an
iPhone among them **(untried, owner check 75)**. The blocks of commands are run by our own tests, in `bash` on Linux,
against a trainsync on the same computer, with a made-up export whose upload breaks off in the middle. They were
also tried by hand in `zsh` and in Git Bash on Windows, but not on a Mac **(untried, owner check 70)**. Every step
that nobody has tried says **(untried)** with the number of the owner check that is to try it, and section 11 lists
them.

## 1. What it does, and what it does not

- **Seven kinds are taken.** Weight, body fat percentage, lean body mass, height and resting heart rate are stored
  as samples; steps and active energy as one total per day. Everything else in the file is not read: workouts,
  sleep, the heart rate over the day, routes, ECGs and clinical records.
- **Each sample once.** Send the same file again, or a newer export of the same history, and nothing is stored
  twice. Whether a weighing that came by the Shortcut and by the file is one sample or two is not known yet
  **(untried, owner check 74)**: both are kept if they differ in anything.
- **A day's total is one source's.** Of the sources that counted your steps on a day, the one with the largest sum
  that day is taken; nothing is added up across sources. So the totals can differ from the Health app: too low on
  a day split between two devices, such as the phone in the morning and the watch in the afternoon, and too high
  where an app that the Health app ranks low counted more.
- **The larger total stays.** Of two totals of a day from two imports the larger one is kept; between a total of the
  Shortcut and one of an import the larger one is read.
- **The day of a record is its day in your account's time zone**, not in the one your phone had when you made the
  file.
- **A file that cannot be read to its end.** When the fault is in the Health data itself (the answer's `error` is
  `damaged_ios16`, `damaged`, `no_health_data`, `token_too_long` or `too_deep`), the samples read before the fault
  are stored and no total of a day is. Of any other fault of the file nothing is stored: a damaged zip or one that
  did not arrive whole (`damaged_zip`), a file that unpacks to far more than an export (`ratio`) or one that is too
  large unpacked (`xml_too_large`), and a file that is no export at all. When the server stopped reading
  (`stopped_too_often`, `worker_stopped`), what it had stored by then stays. In each case `counts` says what the last
  read stored.
- **The file is deleted from the server as soon as the import ends**, however it ends: read, failed or cancelled; an
  upload that did not end within 24 hours of its start; and at once when you delete your account. It is in none of
  trainsync's backups. What stays is what was stored, and the import's counts for 30 days.
- **Limits.** A file of up to 1 GB (1,073,741,824 bytes). One import at a time, and at most three started in 24
  hours. The server also has a bound for the files of all its users together; when they fill it, an open is refused
  for an hour.

## 2. What you need

- An iPhone with data in the Health app.
- A trainsync account.
- For the web app: a current Safari, Chrome, Firefox or Edge, on the iPhone itself or on a computer, with the web
  app open at its main address. A preview of the web app cannot send the file.
- For the terminal: a computer with a terminal: the Terminal app on a Mac, any terminal on Linux, Git Bash on
  Windows. It needs `curl`, which all three have, and room for the file. And the address of your trainsync server,
  such as `https://trainsync.example.ts.net`, which its owner knows. As the owner of the server you can use a key of
  `API_KEYS` in place of an account.

## 3. Make the file on the iPhone (untried, owner check 69)

1. Open the Health app.
2. Tap your picture or your initials at the top right.
3. Tap Export All Health Data, then Export. With years of data this can take minutes.
4. iOS asks where the file goes. Choose Save to Files, or AirDrop to your Mac.

On a phone in English the file is called `export.zip`. In another language it can have another name, and so can the
files in it; trainsync finds the Health data by what it holds, not by its name. Do not unpack the file or change it:
send it as the Health app made it.

## 4. Bring it to the computer (untried, owner check 69)

For the web app on the iPhone itself there is nothing to bring: save the file to Files in step 4 of section 3, and
choose it there in the web app **(untried, owner check 75)**. For a computer:

- With AirDrop to a Mac, it lands in Downloads.
- Saved to iCloud Drive in Files, it comes to the computer through iCloud Drive (Finder on a Mac, iCloud for Windows,
  or icloud.com).
- By e-mail it is too large.

The file holds your whole Health history. Put it nowhere that others can read, and delete every copy once the import
has ended.

## 5. Send it

### From the web app

- Open the web app at its main address, sign in, and open Me, then Apple Health. The card "Your Health history" is
  below the Shortcut's and the token's.
- Choose the file under "Health export (zip)"; the page shows its size. On the iPhone it is in Files, where step 4 of
  section 3 saved it **(untried, owner check 75)**. Press "Send to trainsync".
- The page opens an import and sends the file in pieces of up to 8 MiB, one after another, from the browser straight
  to the server and not through the web app's own server. A bar shows how much is sent. Keep the page open while it
  sends. Whether an upload from a phone goes on after its screen locked and woke again is not known yet
  **(untried, owner check 75)**.
- **If the connection breaks off**, the page tries again by itself, up to five times, after 2, 4, 8, 16 and 30
  seconds, each time from what the server has: a piece that broke off counts for nothing, and one that arrived twice
  changes nothing. Then it stops and says so; press "Go on" once the connection is back.
- **If the page was closed or reloaded**, open it again before the upload's 24 hours have passed. It shows how much
  has arrived and until when the upload can go on. Choose the same file and press "Go on": the page asks the server
  for a new token, which stops the one before, and goes on from what the server has. A file of another size is
  refused before anything is sent.
- **One sender at a time.** Another tab or window of the same browser shows that the upload is sent from another tab,
  and sends nothing. A browser that cannot keep its tabs apart sends nothing and says so. If another browser or
  device goes on with the same import, it takes the upload over: at this page's next piece the server refuses its
  token and the page says so. While the upload still takes pieces, "Go on here" takes it back; otherwise the page
  shows the import's state.
- The import's token stays in the page's memory while it sends, never in the address, the browser's storage or a
  cookie, and is gone once the upload has ended.
- With the last piece the whole file is there, and the page follows the read until it ends. Then it shows what came
  in per kind, what was not stored and why, and beside the totals what a day's total can get wrong (section 1). For
  a file that could not be read to its end it says why and what was stored before the fault (section 6, "Why an
  import failed").
- "Cancel the import" ends an import while it is sent or read (section 9 says what stays). Once an import has ended,
  "Import another file" brings the field back.
- Delete the file and every copy of it, on the iPhone and on the computer, unless you want to keep it.

### From a terminal

None of these commands puts your password, an API key or a token into the history of your shell, or prints a token.
Paste each block whole, and press Enter after it.

1. Open the terminal and type this line, with the address of your server and no slash at its end:

   ```sh
   TS_URL=https://trainsync.example.ts.net
   ```

2. Type `TS_FILE=` and the path of the file, without a space after the `=`, and press Enter. For example:

   ```sh
   TS_FILE=~/Downloads/export.zip
   ```

   If the path has a space in it, put it in quotation marks and write `$HOME` for the `~`:
   `TS_FILE="$HOME/Downloads/export 2.zip"`.
3. Type `read -r TS_EMAIL` and press Enter. Type the e-mail address of your account and press Enter.
4. Type `read -rs TS_PASSWORD; echo` and press Enter. Type your password, which is not shown, and press Enter.
5. Paste this. It signs you in and shows the imports you have:

   <!-- cut: sign-in -->
   ```sh
   TS_SESSION=$(printf '{"email":"%s","password":"%s"}' "$TS_EMAIL" \
       "$(printf '%s' "$TS_PASSWORD" | sed 's/[\\"]/\\&/g')" \
     | curl -sS -H 'Content-Type: application/json' --data-binary @- "$TS_URL/v1/auth/login" \
     | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')
   TS_HEADER="Authorization: Bearer $TS_SESSION"
   printf 'header = "%s"\n' "$TS_HEADER" | curl -sS -K - "$TS_URL/v1/me/apple-health/imports"; echo
   ```
   <!-- /cut -->

   The first time the answer is `{"imports":[]}`. If it holds `detail` instead, or a path that begins with `/login`:

   - `Not Found`: the address of step 1 is wrong, for example because it has a slash at its end. Go back to step 1.
   - `/login?next=%2Fv1%2Fme%2Fapple-health%2Fimports`: the address of step 1 is the web app's. Go back to step 1
     with the address of the server.
   - `sign in or send a valid API key`: the e-mail address or the password was wrong. Go back to step 3. After five
     wrong passwords you get this answer for the right one too, for up to 15 minutes.
   - lines of `curl`, such as `Could not resolve host` or `URL rejected`: the address of step 1 is wrong, or was not
     typed in this window.

   **The owner of the server** can use a key in place of steps 3 to 5: type `read -rs TS_KEY; echo`, press Enter,
   paste a key of `API_KEYS` and press Enter. Then paste this, which answers as the block above does:

   <!-- cut: owner -->
   ```sh
   TS_HEADER="X-API-Key: $TS_KEY"
   printf 'header = "%s"\n' "$TS_HEADER" | curl -sS -K - "$TS_URL/v1/me/apple-health/imports"; echo
   ```
   <!-- /cut -->

6. Paste this. It opens the import with the size of your file:

   <!-- cut: open -->
   ```sh
   TS_OPENED=$(printf 'header = "%s"\n' "$TS_HEADER" \
     | curl -sS -K - -H 'Content-Type: application/json' \
       -d "{\"size\":$(wc -c < "$TS_FILE" | tr -d ' ')}" "$TS_URL/v1/me/apple-health/imports")
   TS_ID=$(printf '%s' "$TS_OPENED" | sed -n 's/^{"id":\([0-9]*\),.*/\1/p')
   TS_UPLOAD=$(printf '%s' "$TS_OPENED" | sed -n 's/.*"authorization":"\([^"]*\)".*/\1/p')
   printf '%s\n' "$TS_OPENED" | sed 's/"authorization":"[^"]*",//'
   ```
   <!-- /cut -->

   A good answer, without its token, which the terminal keeps for the next step:

   ```json
   {"id":12,"state":"uploading","size":104857600,"received":0,"piece_bytes":8388608,"upload_url":"https://trainsync.example.ts.net/v1/health/imports/12","expires_at":"2026-12-21T09:00:00Z"}
   ```

   Otherwise no import was opened:

   - a `code` and a `detail`: section 7 says what they mean. With `import_open` you have an import that has not ended,
     and its `id` is in the answer. Type `TS_ID=` and that number, press Enter, and then go on with it (section 8) or
     cancel it (section 9).
   - `{"detail":[` with `JSON decode error`, and before it a line with `No such file or directory` or
     `Is a directory`: the path of step 2 is wrong.
   - `{"detail":[` with `Input should be greater than 0`: the file is empty.
   - `sign in or send a valid API key`: step 5 was not done in this window, or did not work.
7. Paste this. It sends the file in pieces of 8 MiB, each from the byte where the server stands, and shows the
   server's answer before the first piece and after each one:

   <!-- cut: send -->
   ```sh
   TS_SIZE=$(wc -c < "$TS_FILE" | tr -d ' ')
   printf 'Your file has %s bytes.\n' "$TS_SIZE"
   TS_ANSWER=$(printf 'header = "Authorization: %s"\n' "$TS_UPLOAD" \
     | curl -sS -K - "$TS_URL/v1/health/imports/$TS_ID")
   while :; do
     printf '%s\n' "$TS_ANSWER"
     TS_RECEIVED=$(printf '%s' "$TS_ANSWER" \
       | sed -n "s/.*\"size\":$TS_SIZE,\"received\":\([0-9]*\),.*/\1/p")
     if [ -z "$TS_RECEIVED" ] || [ "$TS_RECEIVED" -ge "$TS_SIZE" ]; then break; fi
     tail -c +"$((TS_RECEIVED + 1))" "$TS_FILE" | head -c 8388608 > "$TS_FILE.piece"
     TS_ANSWER=$(printf 'header = "Authorization: %s"\n' "$TS_UPLOAD" \
       | curl -sS -K - -X PUT -H 'Content-Type: application/octet-stream' \
         --data-binary @"$TS_FILE.piece" "$TS_URL/v1/health/imports/$TS_ID/pieces/$TS_RECEIVED")
   done
   rm -f "$TS_FILE.piece"
   ```
   <!-- /cut -->

   Each answer is one line like this. `received` is how many bytes the server has:

   ```json
   {"id":12,"state":"uploading","size":104857600,"received":25165824,"piece_bytes":8388608,"expires_at":"2026-12-21T09:00:00Z"}
   ```

   It ends by itself. With the last piece the answer says `"state":"queued"`: the whole file is there, and the server
   reads it. A piece takes seconds or minutes, as fast as your connection to the server goes; how fast that is
   through the internet nobody has measured yet **(untried, owner check 70)**. Each piece is written next to your
   file, as `export.zip.piece`, and deleted at the end. If it is still there after you pressed Control-C, delete it;
   the next piece is written anew anyway.

   **If it breaks off**, because the connection went or you pressed Control-C, paste the same block again. It asks the
   server how much it has and goes on from there. A piece that broke off counts for nothing, and one that comes twice
   changes nothing. It also ends without `queued` in these cases:

   - an empty line or a line of `curl`: the connection went. Paste the block again.
   - `credential_refused` (section 7): the token is wrong, was replaced, ran out 24 hours after the open, or the
     import has ended. Look at the import (step 8); if it still says `uploading`, get a new token (section 8).
   - `wrong_offset`: something else sent a piece of this import at the same time. Paste the block again.
   - a `size` that is not the number of bytes of your file in the first line: `TS_FILE` names another file than the
     one you opened the import with. Set it back to that file, or cancel the import (section 9) and open a new one.
     A line with `No such file or directory` before it: the path in `TS_FILE` is wrong.
   - `Not Found`: `TS_ID` is empty or wrong, or the address of step 1 is.

8. Paste this to see the import. Paste it again until `state` is `done` or `failed`. Reading a large export
   takes some minutes **(untried, owner check 70)**:

   <!-- cut: state -->
   ```sh
   printf 'header = "%s"\n' "$TS_HEADER" \
     | curl -sS -K - "$TS_URL/v1/me/apple-health/imports/$TS_ID"; echo
   ```
   <!-- /cut -->

   Section 6 explains the answer. `import not found`: `TS_ID` is wrong; an empty line: `TS_ID` is empty.
9. Paste this. It signs you out, and the terminal forgets the values:

   <!-- cut: sign-out -->
   ```sh
   printf 'header = "%s"\n' "$TS_HEADER" | curl -sS -K - -o /dev/null -X POST "$TS_URL/v1/auth/logout"
   unset TS_PASSWORD TS_KEY TS_SESSION TS_HEADER TS_OPENED TS_UPLOAD TS_ANSWER
   ```
   <!-- /cut -->

10. Delete the file and every copy of it, on the computer and on the iPhone, unless you want to keep it.

## 6. The answer

The web app's page says an import's state in words, in English or Turkish, with the counts per kind, what was left
out and why, and the words of a fault with what it kept. In the terminal the answer of step 8 of section 5 is the
import itself, as this section shows it.

A good answer, of a file of 100 MiB read to its end. All values on this page are made up:

```json
{"id":12,"state":"done","size":104857600,"received":104857600,"read":104857600,"attempts":1,"created_at":"2026-12-20T09:00:00Z","expires_at":"2026-12-21T09:00:00Z","uploaded_at":"2026-12-20T09:06:41Z","started_at":"2026-12-20T09:06:42Z","finished_at":"2026-12-20T09:07:19Z","counts":{"samples":{"weight":{"inserted":1460,"known":12},"body_fat_pct":{"inserted":1452,"known":12},"lean_mass_kg":{"inserted":1452,"known":0},"height_cm":{"inserted":3,"known":1},"resting_hr":{"inserted":2810,"known":0}},"totals":{"steps":{"days":3650,"inserted":3610,"updated":6},"active_kcal":{"days":3020,"inserted":2990,"updated":4}},"repeats":41230,"left_out":{"unit":2,"date_range":1}},"error":null,"error_text":null}
```

| In the answer | What it says |
| --- | --- |
| `size` | The bytes of the file, as opened |
| `received` | The bytes the server has received, from the start |
| `read` | The bytes of the file the read has gone through |
| `attempts` | How often the server took up the read: again when one stopped before its end, at most three times; the next time fails the import (`stopped_too_often`) |
| `created_at` | When the import was opened |
| `expires_at` | The end of the upload: 24 hours after the open, unless its last piece came before |
| `uploaded_at` | When the last piece came |
| `started_at` | When the last read started |
| `finished_at` | When the import ended |
| `error` | Why it failed; null unless `state` is `failed` |
| `error_text` | What `error` means, in English |

| `state` | What it means |
| --- | --- |
| `uploading` | The server waits for pieces |
| `queued` | The whole file is there and waits to be read |
| `reading` | The server reads the file. If the server stops in between, it reads the file again from its start |
| `done` | Read to its end; `counts` says what was stored |
| `failed` | Not read to its end; `error` says why, and `counts` what the last read stored before |
| `cancelled` | You cancelled it, or deleted your account |
| `expired` | The upload did not end within 24 hours of the open |

`counts` never holds a name, a value or a date from your file:

| In `counts` | What it says |
| --- | --- |
| `samples` | Per kind of sample: weight, body fat, lean body mass, height and resting heart rate |
| `totals` | Per kind of a day's total: steps and active energy |
| `repeats` | Records of steps and active energy that repeated another one exactly, apart from the device, and were counted once |
| `left_out` | Records that were not stored, by why |

The kinds have trainsync's own names: `weight`, `body_fat_pct`, `lean_mass_kg`, `height_cm` and `resting_hr`, and
`steps` and `active_kcal`.

| Per kind | What it says |
| --- | --- |
| `inserted` (sample) | Samples trainsync did not have |
| `known` | Samples trainsync had already |
| `days` | Days the file gave a total for |
| `inserted` (total) | Days trainsync had no total of this kind from an export for |
| `updated` | Days whose total from an earlier export the file's was above |

| `left_out` | Why records were not stored |
| --- | --- |
| `no_value` | The record has no value |
| `value_form` | The value is not a plain number with a point before its decimals, or is longer than 40 characters |
| `unit` | The unit is not one trainsync takes for the kind: kg, lb and st for a weight and a lean body mass; cm, m, in and ft for a height; % for body fat; count/min for a resting heart rate; count for steps; Cal, kcal and kJ for active energy |
| `value_range` | The value is 0 after rounding to two decimals, or too high for the kind |
| `date_form` | A date is not written as the Health app writes it |
| `date_range` | The day lies before 1900, or after tomorrow, in your account's time zone |
| `total_range` | The records of a day whose largest sum is 0, or too high for the kind |
| `too_many_sources` | Steps or active energy of more than 1,000 sources: the records of the sources after the first 1,000 |
| `too_many_samples` | The samples after the first 500,000 of a file |

A record of a kind that is not taken counts nowhere, and neither does a copy of a record that the file holds a second
time inside another one.

### Why an import failed

| `error` | `error_text` |
| --- | --- |
| `not_a_zip` | This file is not a zip. Send the file that Export All Health Data made, as it is. |
| `encrypted` | This zip is protected by a password. Send the file as the Health app made it. |
| `too_many_members` | This zip holds far more than an export of the Health app does: too many files, or too long a list of them. |
| `no_health_file` | This zip holds no Health export. Send the file that Export All Health Data made. |
| `several_health_files` | This zip holds more than one Health export. Send one export as the Health app made it. |
| `xml_too_large` | This export is larger than 4 GB when unpacked, which trainsync does not read. |
| `ratio` | This zip unpacks to far more than an export of the Health app, so it is not read. |
| `damaged_zip` | The file did not arrive whole, or the zip is damaged or not packed as the Health app packs it. Send the file the Health app made, as it is. |
| `damaged_ios16` | This export cannot be read to its end: iOS 16.0 and 16.1 write a damaged file. Update iOS and export again. The samples read before the fault are stored; the totals of days are not. |
| `damaged` | This export cannot be read to its end: it is damaged. Export again from the Health app. The samples read before the fault are stored; the totals of days are not. |
| `no_health_data` | This export cannot be read to its end: it is damaged. Export again from the Health app. The samples read before the fault are stored; the totals of days are not. |
| `token_too_long` | This export cannot be read to its end: it is damaged. Export again from the Health app. The samples read before the fault are stored; the totals of days are not. |
| `too_deep` | This export cannot be read to its end: it is damaged. Export again from the Health app. The samples read before the fault are stored; the totals of days are not. |
| `stopped_too_often` | Reading this file stopped three times, so it is not tried again. Export again; if the same happens, this file cannot be imported yet. |
| `worker_stopped` | Reading this file stopped on the server and did not go on. Start the import again. |

To try again after `failed`, open a new import and send the file again: "Import another file" on the web app, or
step 6 of section 5 in the terminal.

## 7. When a request is refused

Then nothing of it is stored. The web app's page tries again by itself after `wrong_offset` and `not_stored`, and
says every other one, and those two when its tries run out, in words that say what to do. In the terminal the answer
has a `code` and a `detail`:

| `code` | Status | `detail` |
| --- | --- | --- |
| `too_large` | `413` | trainsync takes an export of up to 1 GB (1,073,741,824 bytes). This file is larger. |
| `import_open` | `409` | You have an import that has not ended. Go on with its upload, or wait until it has been read, or cancel it first. |
| `too_many_imports` | `429` | At most three imports can be started in 24 hours. Try again later. |
| `no_room` | `503` | The server has no room for this file just now. Try again in an hour. |
| `credential_refused` | `401` | This is not a valid token for this upload: none was sent, it is wrong or was replaced by a new one, it ran out 24 hours after the import was opened, or the import has ended. Ask for a new token, or open a new import. |
| `wrong_offset` | `409` | This piece does not start where the upload stands. Send the piece that starts at byte 25165824. |
| `too_large` | `413` | A piece holds at most 8,388,608 bytes and ends at the size the import was opened with. |
| `not_stored` | `503` | trainsync could not store this piece just now. Send it again. |
| `import_ended` | `409` | This import has ended; there is nothing to cancel. |
| `not_uploading` | `409` | This import takes no more pieces, so it needs no new token. |

The two `too_large` are of the open and of a piece. `no_room` also comes for a piece when the server's disk is nearly
full; the block of step 7 then ends, and you paste it again an hour later.

## 8. Going on in a new window

On the web app, open the page again, choose the same file and press "Go on" (section 5). In the terminal, the token
of the upload lives in the window that opened the import. If you closed that window, or the token ran out, the
import goes on with a new one, as long as it is `uploading` and the 24 hours since its open have not passed:

1. Do steps 1 to 5 of section 5 again. The answer lists your import with its `id`.
2. Type `TS_ID=` and that number, and press Enter.
3. Paste this. The token before it stops at once:

   <!-- cut: new-token -->
   ```sh
   TS_ANSWER=$(printf 'header = "%s"\n' "$TS_HEADER" \
     | curl -sS -K - -X POST "$TS_URL/v1/me/apple-health/imports/$TS_ID/token")
   TS_UPLOAD=$(printf '%s' "$TS_ANSWER" | sed -n 's/.*"authorization":"\([^"]*\)".*/\1/p')
   printf '%s\n' "$TS_ANSWER" | sed 's/"authorization":"[^"]*",//'
   ```
   <!-- /cut -->

   The answer says until when the upload can go on and how many bytes the server has:

   ```json
   {"expires_at":"2026-12-21T09:00:00Z","received":25165824}
   ```

4. Go on with step 7 of section 5.

## 9. Cancel

On the web app, press "Cancel the import" and confirm it. In the terminal, paste this, with `TS_ID` set as in
section 8:

<!-- cut: cancel -->
```sh
printf 'header = "%s"\n' "$TS_HEADER" \
  | curl -sS -K - -w '\n%{http_code}\n' -X DELETE "$TS_URL/v1/me/apple-health/imports/$TS_ID"
```
<!-- /cut -->

The last line is `204`: the import is cancelled, its token stops, a read in progress stops, and its file is deleted.
What was stored before stays. `409` with `import_ended` means that it had ended already, `404` with `import not
found` that `TS_ID` is wrong, and `307` after an empty line that `TS_ID` is empty.

## 10. What stays and what goes

- **The file** goes from the server when the import ends, however it ends, and is in none of trainsync's backups.
- **The samples and the totals** stay in your account, as if they had come in any other way. A sample can be deleted
  in trainsync (`DELETE /v1/body/measurements`); a total of a day cannot.
- **The import itself**, with its sizes, its times and its counts, stays for 30 days after it ended, and then goes.
  The export of your data holds it for as long; it never holds the token.
- **Deleting your trainsync account** cancels an import that has not ended, deletes its file at once, and deletes
  everything the imports stored.

## 11. What we do not know yet

Only a real iPhone, a real export and the real server can show these. The number in brackets is the check in
[operations.md](operations.md#owner-checks) that is to settle it.

- what the steps of sections 3 and 4 are called, and the name of the file on a phone in Turkish (69);
- how large a real export is, and whether one passes the bounds on its files, its size unpacked and its ratio (69);
- whether the blocks of section 5 run in the Terminal of a Mac as they do elsewhere, how long an upload of some
  hundred MB takes through the internet, whether a break in the middle goes on as here, and how long the server
  then reads the file (70);
- whether the backup of the server's computer leaves the file out, as trainsync's own backups do (71);
- the units and the form of the values in a real export (73);
- whether a weighing that came by the Shortcut and by the file is stored once or twice (74);
- how far the totals of a day are from the Health app's own numbers (75);
- whether the web app's page sends from Safari on an iPhone as it does from Chromium in our tests: the file chosen
  from Files, the bar moving within a piece, the upload going on after the screen locked and woke, a second tab
  showing that the upload is sent from another tab, and the pieces going to the server's address and not to the web
  app's (75).
