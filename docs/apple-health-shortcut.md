# Sending Apple Health data with an iOS Shortcut (Phase 9)

<!-- For whoever edits this page: scripts/compose_smoke.sh cuts the blocks between the `cut` marks out of it and runs
them, and tests/unit/modules/apple_health/test_guide.py compares its lines, tables and numbers with the code. -->

Apple Health has no server that trainsync could ask, so your iPhone has to send the data itself. The
Shortcuts app can do that. With this guide you build such a Shortcut by hand. It sends your weight, body
fat, steps and so on to your trainsync account whenever you open an app you choose.

The design is [ADR 0049](decisions/0049-apple-health-by-shortcut-a-token-per-user.md). What a Shortcut can
read and send comes from [this research](research/ios-shortcuts-health-samples.md).

The Shortcut sends your last days. For the years before, import the file that the Health app exports: see
[Importing your Apple Health history](apple-health-import.md).

**How sure each step is.** We have not walked through this guide on a real iPhone yet. So each step says
where it stands:

- no mark: somebody else has shown it to work, or Apple describes it (the research names the sources);
- **(untried)**: we found nobody who shows it;
- **(one source)**: a single source reports it.

The blocks of commands for the computer are run by our own tests, in `bash` on Linux.

The names of actions and settings are the English ones of iOS 26. Where we know that iOS 27 differs, its
name is there too. The names can differ a little on your iPhone. We have not found the Turkish ones.

## 1. What it does, and what it does not

- **It needs an unlocked iPhone.** A phone that has been locked for a while cannot read Health. A run at
  that moment brings no data. Whether the iPhone tells you is not known **(untried)**, see section 13.
- **It catches up.** Every run sends the last days again, and trainsync keeps each sample once. A day that
  was missed comes with a later run, as long as the whole day is still within the days the Shortcut looks at.
- **Steps and active energy are one total per day.** Of two totals of a day the larger one stays, because
  today's count still grows. The price: a total that was too high stays for the days already sent, and
  nothing in trainsync corrects it. That is why you choose one source before the first run (section 5).
- **The totals can differ from the Health app** if more than one device counts for you.
- **Seven kinds are taken**: the ones in the table of section 6. Everything else is left out, for example a
  BMI or the "body fat index" of Xiaomi Home, blood pressure, sleep, workouts and every heart rate but the
  resting one.
- **A weight you typed into trainsync and one from your phone are both kept.**
- **Deleting.** A measurement you delete in trainsync comes back with the next run while it is within the
  Shortcut's days. Delete it in the Health app first. One you delete only in the Health app stays in
  trainsync.

## 2. What you need

- An iPhone with Apple's Shortcuts app, and data in the Health app.
- A trainsync account.
- The address of your trainsync server, such as `https://trainsync.example.ts.net`. Its owner knows it.
- For the token, one of two ways (section 3): the trainsync web app, or a computer with a terminal for a few
  minutes (the Terminal app on a Mac, any terminal on Linux, Git Bash on Windows).

## 3. Make your health token

The Shortcut needs a health token. It can send samples to your account and do nothing else; it reads
nothing. You have one at a time.

**In the web app**: open Me, then Apple Health (`/me/health`), and tap Make a token. The page shows two values,
the address and the Authorization header value, each with a copy button. They are shown once: copy both into
the Shortcut (section 6) before you tap Done, or bring them to your iPhone as step 6 below says. The page also
shows when a request of your Shortcut last came and when one last brought data.

**With a terminal**, if you prefer it or have no web app:

None of these commands puts your password, an API key or the token into the history of your shell. Each is
typed without being shown and handed to `curl` on its standard input. The new token is printed on your
screen once, because you have to copy it.

1. Open the terminal and type this line, with the address of your server and no slash at its end:

   ```sh
   TS_URL=https://trainsync.example.ts.net
   ```

2. Type `read -r TS_EMAIL` and press Enter. Type the e-mail address of your account and press Enter.
3. Type `read -rs TS_PASSWORD; echo` and press Enter. Type your password, which is not shown, and press
   Enter.
4. Paste this and press Enter. It signs you in, makes the token and signs you out:

   <!-- cut: login-token -->
   ```sh
   TS_SESSION=$(printf '{"email":"%s","password":"%s"}' "$TS_EMAIL" \
       "$(printf '%s' "$TS_PASSWORD" | sed 's/[\\"]/\\&/g')" \
     | curl -sS -H 'Content-Type: application/json' --data-binary @- "$TS_URL/v1/auth/login" \
     | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')
   printf 'header = "Authorization: Bearer %s"\n' "$TS_SESSION" \
     | curl -sS -K - -X POST "$TS_URL/v1/me/apple-health/token"; echo
   printf 'header = "Authorization: Bearer %s"\n' "$TS_SESSION" \
     | curl -sS -K - -o /dev/null -X POST "$TS_URL/v1/auth/logout"
   ```
   <!-- /cut -->

   The answer is one line like the one below. If it holds `detail` instead, or a path that begins with
   `/login`, no token was made:

   - `Not Found`: the address of step 1 is wrong, for example because it has a slash at its end. Go back to
     step 1.
   - `/login?next=%2Fv1%2Fme%2Fapple-health%2Ftoken`: the address of step 1 is the web app's, which sends
     whoever is not signed in to its sign-in page. Go back to step 1 with the address of the server (section 2).
   - `sign in or send a valid API key`: the e-mail address or the password was wrong. Go back to step 2. After
     five wrong passwords you get this answer for the right one too, for up to 15 minutes.

   This is a good answer:

   ```json
   {"url":"https://trainsync.example.ts.net/v1/health/ingest","authorization":"Bearer EXAMPLE-not-a-real-health-token-00000000000"}
   ```

5. Check the token. Type `read -rs TS_HEALTH; echo` and press Enter. Paste the value of `authorization`
   without its quotation marks, so from the word `Bearer` to the last character, and press Enter. Then paste
   this and press Enter:

   <!-- cut: check-token -->
   ```sh
   printf 'header = "Authorization: %s"\n' "$TS_HEALTH" \
     | curl -sS -K - -w '\n%{http_code}\n' -H 'Content-Type: application/json' \
       -d '{"samples": ""}' "$TS_URL/v1/health/ingest"
   ```
   <!-- /cut -->

   The last line is `200` and the answer says `no_samples`: the token works. This check stores no sample. A
   `401` means that the value was not copied whole, or without the word `Bearer`.

6. Bring the two values, `url` and `authorization`, to your iPhone in a way that only you can read. With the
   same Apple Account on a Mac and the iPhone you can copy on the one and paste on the other
   **(untried)**. If you put them into a note, delete the note when you are done.
7. Type `unset TS_PASSWORD TS_KEY TS_SESSION TS_HEALTH` and press Enter. Close the window: its text still
   shows the token.

**The owner of the server** can use an API key in place of the login. In place of steps 2 to 4, type
`read -rs TS_KEY; echo`, press Enter, paste a key of `API_KEYS` and press Enter. Then paste this and press
Enter. It makes the token of the owner's account:

<!-- cut: owner-token -->
```sh
printf 'header = "X-API-Key: %s"\n' "$TS_KEY" \
  | curl -sS -K - -X POST "$TS_URL/v1/me/apple-health/token"; echo
```
<!-- /cut -->

## 4. Let your scale's app write to Health

Skip this if your weight already shows in the Health app. The steps are for Xiaomi Home **(untried)**:

1. On the iPhone, open Settings.
2. Tap Health, then Data Access & Devices.
3. Tap Xiaomi Home.
4. Turn on weight and body fat, and height if it is there.
5. Weigh yourself and let Xiaomi Home read the scale.
6. Open the Health app and look for the new weight.

> Screenshot to add: Xiaomi Home under Data Access & Devices.

## 5. Choose one source for steps and active energy

This is for you if more than one device counts your steps, such as an iPhone and an Apple Watch. Do it
**before the first run**: a total that was too high stays.

The Health app merges what two devices count for the same walk. The sources disagree on whether a Shortcut
does, and the only one that says so plainly says that it adds the two up.

1. Choose the device that you wear or carry most.
2. Remember its name. You need it in step 5 of "A block for a day's total" below.

What only the other device has counted is then missing. If you replace the device one day, change the name in
the Shortcut too: the old one finds nothing, and that can stop the whole Shortcut (section 6).

One iPhone is enough for the Shortcut. If you use it on a second one, put the same token into both: a new
token stops the old one.

## 6. Build the Shortcut

The Shortcut has one block of three actions for each kind, and three actions at the end that send
everything in one request.

| Type in the Shortcut | Word at the start of the line | Days | Units that are taken |
| --- | --- | --- | --- |
| Weight | `weight` | 14 | kg, lb, st |
| Body Fat Percentage | `body fat percentage` | 14 | any: it is not read |
| Lean Body Mass | `lean body mass` | 14 | kg, lb, st |
| Height | `height` | 14 | cm, m, in, ft |
| Resting Heart Rate | `resting heart rate` | 14 | any: it is not read |
| Steps | `steps` | 3 | any: it is not read |
| Active Calories | `active energy` | 3 | kcal, kJ |

**Build a block only for what you have.** On iOS 27.2 a block that finds nothing
[stopped the whole Shortcut](https://angel-baez.com/blog/health-to-grok/) with "No Samples Found"
**(one source)**. Then nothing is sent, not even what the other blocks have found. So:

- leave out every kind that your Health app has no values for. A resting heart rate needs an Apple Watch or
  another device that measures it. Height belongs here only if your scale writes it with every weighing;
- keep the number of days so large that something always lies within them. If you can go without weighing
  yourself for more than two weeks, put a larger number than 14.

The words at the start of a line stay English, whatever language your iPhone speaks.

### Start

1. Open the Shortcuts app.
2. Tap + to make a new Shortcut.
3. Name it `trainsync`.

### A block for a sample: weight, body fat, lean body mass, height, resting heart rate

1. Add the action **Find Health Samples**.
2. Set its Type to the first column of the table, for example Weight. One list has Body Mass in place of
   Weight **(one source)**.
3. Set the filter to: Start Date, is in the last, 14 days.
4. Sort by Start Date, and leave Limit off **(untried)**.
5. Leave Group By off. For these kinds it would add the values of a day up, a heart rate included
   **(one source)**.
6. Add the action **Repeat with Each**. It goes through the samples that were found.
7. Inside the loop, add the action **Text**.
8. Write one line into it. What stands in brackets is not typed: insert the variable Repeat Item there, tap
   it and choose that detail **(untried)**.

   ```text
   weight | [Value] | [Unit] | [Start Date] | [Source]
   ```

   For another kind, change the first word to the one in the table. A date and a value in such a line are
   shown by others, a unit and a source are not **(untried)**. The vertical bar is on the second page of the
   keyboard's symbols, behind `123` and `#+=` **(untried)**.
9. Tap the Start Date in the line. Set its date format to ISO 8601 and turn on the option that includes the
   time **(untried)**.

> Screenshot to add: the finished block for weight, with the date format open.

### A block for a day's total: steps, active energy

1. Add the action **Find Health Samples**.
2. Set its Type to Steps, or to Active Calories.
3. Set the filter to: Start Date, is in the last, 3 days.
4. Set Group By to Day, and turn Fill Missing off.
5. If you chose a device in section 5, add a second filter: Source, is, the name of that device.
6. Add the action **Repeat with Each**, and inside the loop the action **Text**.
7. Write one of these lines into it, with the variable Repeat Item as before:

   ```text
   steps | [Value] | [Unit] | [Start Date]
   active energy | [Value] | [Unit] | [Start Date]
   ```

   Whether a grouped day has a unit is not known **(untried)**.
8. Set the date format of the Start Date to ISO 8601 as in the other blocks **(untried)**. The format
   `yyyy-MM-dd` works here too.

> Screenshot to add: the finished block for steps, with Group By set to Day.

### The end: send everything

1. Below the last loop, add the action **Text**. Insert the Repeat Results of every block into it, each on a
   line of its own. To tell them apart, insert them with Select Variable and tap the one below each loop
   **(untried)**.
2. Add the action **Get Contents of URL**. Put the value of `url` into it.
3. Tap Show More **(untried)**, and set Method to POST.
4. Under Headers, add a header. Its key is `Authorization`. Its text is the value of `authorization`: the word
   `Bearer`, one space and the token.
5. Set Request Body to JSON.
6. Add one field of the type Text. Its key is `samples`. Its text is the Text of step 1.
7. Add the action **Show Result**, so that you see the answer.

> Screenshot to add: the three actions at the end.

### Optional: the whole of the oldest day

"In the last 3 days" counts back from this moment, so the oldest day of a run can come cut in half. The larger
total stays, so this does no harm to a day that is also sent whole. Only a day that never was can stay too low: the
oldest one of your first run, and a day after which the Shortcut did not run for two days. If that matters to you,
put these before the block for the total. We know none of the names for sure **(untried)**:

1. Add the action **Adjust Date**, and subtract 3 days from the Current Date.
2. Add **Adjust Date** again, and choose Get Start of Day for the date of step 1.
3. Change the filter of the block to: Start Date, is after, the date of step 2.

## 7. The first run, by hand

1. Unlock the iPhone, open the Shortcuts app and tap your Shortcut. Do this run by hand: an automation may
   not be able to show the questions that come now **(untried)**.
2. iOS asks which kinds of Health data Shortcuts may read. Allow all that your blocks use.
3. iOS may ask whether the Shortcut may send data to your server. Allow it always **(untried)**.
4. Read the answer. This one is good:

   ```json
   {"inserted":9,"updated":0,"duplicate":0,"ignored":0,"refused":0,"by_kind":{"weight":3,"steps":3,"active_kcal":3},"problems":[]}
   ```

5. Run it once more. Now `inserted` is 0, and nearly everything counts as `duplicate`.
6. When both runs were good, delete the action Show Result. Otherwise every run shows you its answer.

| In the answer | What it says |
| --- | --- |
| `inserted` | Samples, and totals of a day, that trainsync did not have |
| `updated` | Totals of a day that have grown |
| `duplicate` | Lines that brought nothing new: a sample trainsync has, or a day's total that is not above the stored one |
| `ignored` | Lines left out: a kind that is not taken here, or a day's total of 0 |
| `refused` | Lines that could not be used for a reason other than those of `ignored`; `problems` says why |
| `by_kind` | How many lines of each kind could be used. A block of your Shortcut that sent nothing is missing here |
| `problems` | What was wrong, one entry for each kind of problem, the first one first. Of a line with several faults only the first is named |

In `by_kind` the kinds have trainsync's own names, such as `body_fat_pct` and `active_kcal`.

### If something is wrong

A line that cannot be used is left out, and the others are stored. Each problem in the answer has a `code`, a
`text`, the first `line` that has it, counted without blank ones, and how many `lines` were left out for it:

| `code` | `text` |
| --- | --- |
| `parts` | A line needs at least four parts with a vertical bar between them: kind \| value \| unit \| start date \| source |
| `unknown_kind` | This kind is not known here. Write it in English, as one of these: weight, body fat percentage, lean body mass, height, resting heart rate, steps, active energy. No other kind is taken. |
| `value` | The value is not a plain number such as 78.4 or 78,4. |
| `value_two_readings` | The value can be read in two ways, as thousands or as decimals, so it was left out. Send it without a thousands separator. If it has none, round the value to a whole number. |
| `value_range` | The value is 0 after rounding, or too high for this kind. Check the value and its unit. |
| `unit_missing` | The unit is missing. Add the Unit of the sample to the line. |
| `unit` | This unit is not known for this kind. Known are kg, lb and st for a weight and a lean body mass; cm, m, in and ft for a height; kcal and kJ for energy. |
| `start_date` | The start date needs a time and an offset, such as 2026-10-18T07:42:10+03:00. Set the date format of Start Date to ISO 8601 and include the time. |
| `day` | A day's total needs its day, such as 2026-10-18. Set the date format of Start Date to ISO 8601. |
| `date_range` | The start date lies before 1900 or more than a day ahead. |
| `several_totals` | There are several values for one day. Turn on Group By Day for steps and active energy, and choose one source. |
| `no_samples` | No sample came with this request. The phone may have been locked, the Shortcut may not be allowed to read Health, or there was nothing in these days. |

In your Shortcut:

- `unit_missing`: if the detail Unit stays empty, type the unit that your Health app shows in its place, `kcal` for
  example.
- `day`: if ISO 8601 does not help, set the format to `yyyy-MM-dd`.
- `several_totals`: no total of that kind and day is stored until this is put right. Section 5 is about the source.
- `no_samples`: open the Health app and see whether it has values for the days of your blocks.

Sometimes the whole request is refused. Then nothing of it is stored, and the answer has one text, `detail`.
Whether the Shortcut shows you that text is not known **(untried)**. The check in step 5 of section 3 shows it for
a token that is wrong.

| Status | `detail` |
| --- | --- |
| `400` | The request body is not JSON. In Get Contents of URL, set Request Body to JSON and add one Text field named samples. |
| `400` | The field samples is missing or holds something that is not text. In Get Contents of URL, add one Text field named samples that holds the lines. |
| `400` | The field samples holds dictionaries. trainsync reads lines of text, one per sample: kind \| value \| unit \| start date \| source |
| `401` | This is not a valid trainsync health token. The Authorization header must hold the word Bearer, one space and the token. If the token was replaced or removed, put in a new one. |
| `413` | This is more than one request can hold: at most 5,000 lines and 900 KB. Let the Find Health Samples blocks look for fewer days. |
| `422` | No line could be used (21 sent). Line 1: This kind is not known here. Write it in English, as one of these: weight, body fat percentage, lean body mass, height, resting heart rate, steps, active energy. No other kind is taken. |
| `429` | The limit is 60 requests an hour. A later run sends these samples again, as long as they are still within its days. |
| `503` | trainsync could not store the samples just now. A later run sends them again, as long as they are still within its days. |

| On the iPhone | What to do |
| --- | --- |
| "No Samples Found" **(one source)** | One block found nothing. Give it more days, or take it out |
| You did not allow a kind | Open Settings, Health, Data Access & Devices, Shortcuts, and turn it on **(untried)** |
| iOS does not let the Shortcut share so much | Open Settings, Apps, Shortcuts, Advanced, and turn on Allow Sharing Large Amounts of Data |

## 8. Let it run every day

The Shortcut runs when you open an app, not at a time of day: at a fixed time the phone is often locked, and a
locked phone cannot read Health. Choose an app that you open every day, but not all day long. Every opening
sends one request, and trainsync takes 60 in an hour.

On iOS 26:

1. In the Shortcuts app, tap Automation, then +.
2. Choose App, and then the app.
3. Choose Is Opened.
4. Choose Run Immediately.
5. Choose the Shortcut `trainsync`.

On iOS 27 the automation belongs to the Shortcut
([Apple](https://support.apple.com/guide/shortcuts/add-automations-apdfbdbd7123/ios)):

1. Open the Shortcut `trainsync`, tap Edit, then Automation.
2. Choose the trigger App, the app, and Is Opened **(untried)**.
3. See that Confirm Before Run is off; you find it at the trigger **(one source)**.

iOS 27 also has Allow Running When Locked. It does not help here: a locked phone still cannot read Health.

To see whether it works, weigh yourself and wait until the new weight shows in the Health app. Open the app you
chose, and then run the Shortcut by hand with Show Result at its end. If `inserted` is 0, the automation had sent the
new weight already. Without the look into the Health app a 0 says nothing: your scale's app may not have written the
weight yet. trainsync also keeps when a request of yours last came and when one last brought data: the web app's
Apple Health page (`/me/health`) shows both, and `GET /v1/me/apple-health` answers them.

## 9. Change or remove the token

- **Make a new one** if you lost the old one, lost your phone or are in doubt: Make a new token on the web app's
  Apple Health page, or section 3 again. The old token ends at once, so put the new value into the header. A new
  password does not end the token.
- **Remove it** if you want to stop: Remove token on that page, or section 3 again, with `-X DELETE` in place of
  `-X POST` in the line that ends in `/v1/me/apple-health/token`. Only an empty line is printed. What was sent
  stays in trainsync.
- **Deleting your trainsync account** ends the token at once.

## 10. Limits

- One request holds at most 5,000 lines and 900 KB. A normal run sends some dozens of lines.
- One account sends at most 60 requests in an hour.

## 11. What is sent

One line of text per sample, with a vertical bar between the parts. The source may be missing:

```text
kind | value | unit | start date | source
```

The lines of one run can look like this. All values on this page are made up:

<!-- cut: lines -->
```text
weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home
body fat percentage | 0.221 | % | 2026-10-18T07:42:10+03:00 | Xiaomi Home
lean body mass | 134.64 | lb | 2026-10-18T07:42:10+03:00 | Xiaomi Home
height | 1.78 | m | 2026-10-18T07:42:10+03:00 | Xiaomi Home
resting heart rate | 52 | count/min | 2026-10-18T00:00:00+03:00 | Example Watch
steps | 8214 | count | 2026-10-18T00:00:00+03:00
active energy | 412,5 | kcal | 2026-10-18
```
<!-- /cut -->

- A value has a point or a comma before its decimals, and nothing between its thousands. A body fat up to 1 is
  read as a share: 0.221 is 22.1 %.
- A sample needs its date with the time and the offset. A day's total can have the day alone.
- The day of a total is the one your phone writes.

Three such lines as JSON, the way the Shortcut sends them:

<!-- cut: json -->
```json
{
  "samples": "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home\nbody fat percentage | 22.1 | % | 2026-10-18T07:42:10+03:00 | Xiaomi Home\nsteps | 8214 | count | 2026-10-18"
}
```
<!-- /cut -->

From a computer, with `TS_URL` and `TS_HEALTH` set as in section 3. **This stores two samples as yours.** Put your
own values and dates in first, or delete the two afterwards (`GET` and `DELETE /v1/body/measurements`). What you
type here stays in the history of your shell; the token does not.

<!-- cut: send -->
```sh
printf 'header = "Authorization: %s"\n' "$TS_HEALTH" \
  | curl -sS -K - -w '\n%{http_code}\n' -H 'Content-Type: application/json' \
    -d '{"samples": "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home\nbody fat percentage | 22.1 | % | 2026-10-18T07:42:10+03:00 | Xiaomi Home"}' \
    "$TS_URL/v1/health/ingest"
```
<!-- /cut -->

Send it twice and nothing is stored a second time.

## 12. One Shortcut for several people

A finished Shortcut can be shared as an iCloud link that asks for the address and the token when it is added. That
would save most of section 6. There is no such link for trainsync yet. Never share a Shortcut that has your token
in it: whoever has the link can read it. The automation of section 8 would still be made by hand **(untried)**.

## 13. What we do not know yet

Only a real iPhone can show these. If one of them goes wrong for you, tell the owner of your server what the
answer said. The number in brackets is the check in [operations.md](operations.md#owner-checks) that is to
settle it; the first run itself is check 63.

- whether a decimal comes with a comma or a point, and a body fat as 22.1 or 0.221 (57; trainsync takes all four);
- whether a number comes with a thousands separator (57; trainsync refuses one that can be read in two ways);
- what unit an iPhone in Turkish writes, and the Turkish names of the actions (58);
- which date and unit a day has after Group By Day, and whether it counts two devices twice (59, 67);
- what a locked phone does: an error, an empty request, or nothing (61);
- whether a block that finds nothing stops the whole Shortcut (62);
- what the Shortcut shows when trainsync refuses a request (65).
