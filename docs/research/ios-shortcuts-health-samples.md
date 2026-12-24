# iOS Shortcuts: what a Shortcut can read from Apple Health and send as JSON

- Read on 2026-12-17. No real iPhone was used; nothing about this project or its owner was sent
  anywhere.
- **Verified** = the source page was opened. The fetch tool returns extracts, so the quotes are the
  tool's, not copied from the page by eye. It proves what the source says, not that an iPhone does
  it. **Excerpt** = only a search result's summary was seen. **Inferred** = concluded here.

## Question

What exactly can an iOS Shortcut read from Apple Health with "Find Health Samples" and send as JSON
with "Get Contents of URL", when it runs as a daily personal automation?

P9.2 (`docs/tasks/P9.2-apple-health-shortcut-ingest.md`) builds an endpoint for that data and a
guide for building the Shortcut by hand. A wrong guess about the form or the conditions shows only
on a real iPhone, after the deploy. One user's phone may be in Turkish, another's in English.

The question named iOS 18 and 26. Apple's guide now lists iOS 27 first
([Apple, Add automations](https://support.apple.com/guide/shortcuts/add-automations-apdfbdbd7123/ios),
verified), and iOS 27 renamed the automation settings, so it is covered too.

| Point | Answer | How sure |
| --- | --- | --- |
| 1. Locked phone | No. Health cannot be read; the run fails or sends nothing. People trigger on an app being opened | High; what exactly happens: medium |
| 2. Form of a value | The eight details are known. A whole number arrives as text without a unit. Decimal comma and body fat scale: nobody shows one | Details high; comma and percentage **open** |
| 3. Names and dates | Fixed text per type works. ISO 8601 with offset works. Turkish output of "Type": nobody shows it | Fixed text and dates high; Turkish **open** |
| 4. Request | JSON by POST with `Authorization` works. No source shows a working array of dictionaries; people send lists or lines of text | Header high; the array **open**; limits low |
| 5. Totals | Grouping by day gives a sum. Whether it removes the iPhone and Watch double count: sources conflict, the one direct statement says no | Sum high; double count medium |
| 6. Sharing | Yes: iCloud link with import questions for the URL and the token | High |

## Findings

### 1. Locked phone

- An Apple engineer (May 2026): "your app is not allowed to read health data while a device is
  locked"; writes go to a temporary file and are merged at the unlock. Verified:
  [Apple Developer Forums 824819](https://developer.apple.com/forums/thread/824819). He speaks of
  apps, not of Shortcuts.
- Apple's security guide is slightly different: access "is relinquished 10 minutes after the device
  locks" and returns at the next unlock. Verified:
  [Apple Platform Security](https://support.apple.com/guide/security/protecting-access-to-users-health-data-sec88be9900f/web).
  So a run shortly after locking may work and one in the morning does not (inferred).
- Four projects say the same of Shortcuts (all verified):
  - Time of Day runs at 07:00 and 23:55 started but could not read Health; nothing was sent and the
    server log stayed empty
    ([dev.to, rudratosh](https://dev.to/rudratosh/apple-wont-give-you-an-api-for-your-health-data-a-free-shortcut-will-heres-the-whole-pipeline-1j9k)).
  - The 9 PM run "read nothing"
    ([fitness-hq PR 8](https://github.com/nickerwin/fitness-hq/pull/8)).
  - "the automation fails then"
    ([apple-health-mcp](https://github.com/ChuEating1005/apple-health-mcp)).
  - "a locked iPhone cannot read Health data, so a timed run often fails"
    ([health-glance](https://raw.githubusercontent.com/AlbertHX86/health-glance/main/README.md)).
- **What happens then:** the reports differ (an error, or nothing). The only error text found is
  "Protected health data is inaccessible", from 2022 and from a third-party action (Toolbox Pro),
  not from Apple's own
  ([Automators 13100](https://talk.automators.fm/t/get-workouts-from-health-not-working-when-iphone-locked/13100),
  verified). No source says the run waits for the unlock. One guide, itself untested on a phone,
  says it "does not retry later"
  ([health-mcp](https://raw.githubusercontent.com/Airbloomer/health-mcp/main/docs/shortcuts.md),
  verified).
- **The trigger people use instead:** App, "Is Opened", "Run Immediately", with an app opened every
  day. rudratosh and health-glance use it instead of a time; apple-health-mcp adds it as a second
  trigger beside Time of Day. No report was found for "alarm stopped" or "charger connected". Both
  can happen on a locked phone (inferred).
- **Setting names.** iOS 26: "Run Immediately", "Run After Confirmation", "Don't Run". iOS 27:
  "Confirm Before Run" on the trigger, and "Allow Running When Locked" under the Shortcut's info
  button, Privacy. Verified, one third-party source:
  [fwrdsms](https://www.fwrdsms.com/blog/shortcuts-automation-not-running-when-locked). Apple
  confirms the iOS 27 one and lists Time of Day, Alarm, App and Charger among the triggers that can
  run without asking
  ([Apple, Add automations](https://support.apple.com/en-om/guide/shortcuts/apdfbdbd7123/ios),
  verified). No iOS 18 wording was found.
- "Allow Running When Locked" does not unlock Health: "Allowing a shortcut to run while locked does
  not allow it to read locked health data" (an export app's documentation, quoted in
  [apple-health-export-mcp PR 23](https://github.com/chienchuanw/apple-health-export-mcp/pull/23),
  verified there only).

### 2. What a sample gives

- "Get Details of Health Sample" gives Type, Value, Unit, Start Date, End Date, Duration, Source
  and Name. Verified, two sources:
  [Cassinelli](https://matthewcassinelli.com/?p=4602),
  [Viticci's HEALTHKIT.md](https://raw.githubusercontent.com/viticci/shortcuts-playground-plugin/main/claude/skills/shortcuts-playground/HEALTHKIT.md).
- **Value** comes without its unit; Unit is a separate detail. Real payloads: `"values": ["74", "72"]`,
  texts ([Heartbridge](https://github.com/mm/heartbridge), verified), and
  `2026-10-08T07:12:00+05:30 | 52` (rudratosh, verified). Both show whole numbers only.
- Value is in the unit the action displays (Viticci, verified, said of distances), so a phone set to
  pounds probably sends pounds (inferred). openGym accepts kg, lb, st, %, cm, m, in, ft, kcal and kJ
  for that reason ([PR 589](https://github.com/DuarteSantos8/openGym/pull/589/files), verified).
- **Duration** is in seconds when used in a calculation (Viticci), but health-glance accepts both
  seconds and "30 min". Verified. P9.2's kinds do not need it.
- **Decimal comma:** no payload with a decimal was found from any comma region. health-mcp accepts
  `"72,5"` and rejects grouped `"1,234"` as ambiguous (verified), as a precaution. An Apple
  Community thread tells comma users to replace the comma before calculating
  ([253827696](https://discussions.apple.com/thread/253827696), excerpt). **Open.**
- **Body fat:** no payload was found. Apple's `export.xml` writes percentages as fractions (0.221
  for 22.1 %)
  ([open-wearables issue 1998](https://github.com/the-momentum/open-wearables/issues/1998), excerpt),
  which is the file P9.3 reads, not Shortcuts. health-mcp's untested guide expects 0 to 100
  (verified). Another project multiplies values below 1 by 100, also untested on a phone
  ([activity-tracker issue 139](https://github.com/eugenlinde/activity-tracker/issues/139), excerpt;
  the page answered 404). **Open.**
- **Source** can be a device name with a person's name in it, such as "Frank's iPhone"
  ([Automators 4089](https://talk.automators.fm/t/problems-reading-from-health-app-returned-data-different-from-the-one-shown-in-the-health-app/4089),
  verified).

### 3. Names and dates

- **English names.** Active energy is called "Active Calories" in Find Health Samples, not "Active
  Energy". Verified, three sources: Viticci,
  [workout PR 3](https://github.com/andrew-justice/workout/pull/3),
  [angel-baez](https://angel-baez.com/blog/health-to-grok/). "Steps" is confirmed (Viticci). For
  weight, Viticci's
  [iOS 26.2 list](https://raw.githubusercontent.com/viticci/shortcuts-playground-plugin/main/claude/skills/shortcuts-playground/data/healthkit-ios26.2-reference.json)
  has "Body Mass", and also "Body Fat Percentage", "Lean Body Mass", "Height" and "Resting Heart
  Rate", but it marks labels not seen in an exported Shortcut as guesses (verified).
- **Other languages.** The action list is translated: a Traditional Chinese guide gives 步數 for
  Steps and 靜止心率 for Resting Heart Rate, with the English names beside them
  ([README.zh-TW](https://raw.githubusercontent.com/ChuEating1005/apple-health-mcp/main/README.zh-TW.md),
  verified). Turkish is probably translated too (inferred). No Turkish source was found, for the
  names or for the action labels.
- Whether the **Type** detail gives a translated text is **open**. One project claimed it and
  withdrew the claim in review for lack of a source (apple-health-export-mcp PR 23, verified).
- **Fixed text works.** apple-health-mcp types a fixed `metric` and `unit` per block of actions;
  Heartbridge's type is a text set in the Shortcut's first step. Verified.
- **Inside the Shortcut file** the type is stored as an internal English name, even where the list
  shows another label; with a wrong one "Health never asks for permission and the action finds
  nothing" (angel-baez; Viticci shows `<string>Steps</string>`; verified). A shared Shortcut should
  therefore find the same type on a Turkish phone (inferred, untested).
- **Dates.** ISO 8601 with time gives `2016-06-01T14:41:36-08:00`
  ([Apple, Technical standards](https://support.apple.com/guide/shortcuts/technical-standards-apdfd459e13d/ios),
  verified). rudratosh and apple-health-mcp send dates with their offset; the latter says to turn on
  the option that includes the time (verified). Without that action a date is a text in the phone's
  own format, such as `Oct 14, 2026 at 9:00 AM` (health-mcp, verified).

### 4. The request

- POST with a request body of type JSON, Form or File:
  [Apple, Request your first API](https://support.apple.com/guide/shortcuts/apd58d46713f/ios)
  (verified; that page does not mention headers).
- `Authorization: Bearer …` as a custom header is used by apple-health-mcp,
  [apple-health](https://github.com/jaiparmani/apple-health) and
  [life-dashboard](https://github.com/joman124/life-dashboard) (verified). Typical mistake: no space
  after "Bearer" (apple-health-mcp).
- **How the body is built.** Nobody was found who shows a working array of dictionaries:
  - Parallel lists without a loop: Heartbridge, because "Repeat with Each" "introduced a lot of
    slowness"; apple-health-mcp sends `values`, `starts` and `ends` as text, one item per line.
    Its known failure: "column lengths differ", when Format Date did not get the whole list.
  - A loop that writes one line of text per sample, joined with "Combine Text": rudratosh,
    health-glance.
  - JSON typed into a Text action: life-dashboard (two numbers only).
  - health-mcp accepts `{"samples":[{"type","value","unit","start","end","source"}]}`, almost the
    shape in P9.2, but its guide is "unverified on a real iPhone".
  - One author advises against JSON: "newlines in values cause failures"
    ([jngiam](https://jngiam.bearblog.dev/syncing-apple-health-data-to-claude-code/)).
  - All verified. Apple documents lists inside dictionaries and "Repeat Results" in general
    (excerpt), so the array of dictionaries is plausible, not shown.
- **Limits.** No documented timeout, body size or sample count was found. Reports, one each, all
  verified: 8,429 heart rate samples in one run (Heartbridge); 7 days of sleep work, "30 days might
  not" (jngiam); summing a month of raw samples took about 10 minutes and under 5 seconds once
  grouped by day
  ([iwader](https://iwader.co.uk/posts/2023/11/improve-performance-when-querying-apple-health-samples-in-shortcuts)).
- iOS blocks large Health exports unless "Allow Sharing Large Amounts of Data" is on, under
  Settings → Apps → Shortcuts → Advanced. Verified, two sources: workout PR 3, angel-baez. The size
  at which it applies is not given.

### 5. Totals per day

- "Group by" offers Minute to Year; "grouping by day gives you only the daily totals"
  ([Cassinelli](https://matthewcassinelli.com/actions/find-health-samples/), verified). iwader,
  health-glance and fitness-hq use it. Without it, fitness-hq got one number per sample.
- **Double count, sources conflict:**
  - Not removed: grouping "does not merge overlapping sources the way the Health app does"
    (angel-baez, verified; the only direct statement about "Group by").
  - Expected to be removed: health-mcp, marked unverified by its author.
  - Without grouping, raw samples of both devices add up (rudratosh and Automators 4089, verified).
- **The usual fix** is a filter on one Source. It has a price: what only the other device recorded
  is missing (angel-baez). One user lost about 15,000 steps in a week by leaving out the iPhone
  ([MacPowerUsers 37000](https://talk.macpowerusers.com/t/shortcut-to-calculate-sum-of-steps-walked-for-the-week/37000),
  verified).
- "Group by Day" sums every type, heart rate included (angel-baez, verified, one source). It must
  not be used for weight, body fat or resting heart rate.
- "Fill Missing" adds zero values
  ([Medium, Energy Balance](https://medium.com/@katie.reagan.patton/ios-shortcut-energy-balance-336fcc61d5eb),
  excerpt).
- The date filter decides whether a day is whole: the MacPowerUsers totals lacked today until the
  end date was moved to tomorrow, and fitness-hq filters from the start of yesterday to the start
  of today (verified). "In the last 3 days" may cut the oldest day in half (inferred).

### 6. Sharing

- A Shortcut can be shared as an iCloud link; the receiver taps "Get Shortcut"
  ([Apple, Share shortcuts](https://support.apple.com/guide/shortcuts/import-questions-apdf01f8c054/ios),
  verified).
- Import questions are added under the Shortcut's "Setup": a parameter, a question text, an optional
  default answer. The field "is cleared when the shortcut is shared"
  ([Apple, Import questions](https://support.apple.com/guide/shortcuts/add-import-questions-to-shared-shortcuts-apdf330fd3a0/ios),
  verified).
- Two projects do it: Heartbridge asks for the URL; openGym's "asks for the address and key on
  install" ([PR 589](https://github.com/DuarteSantos8/openGym/pull/589), verified).
- Anyone with the link can see the Shortcut's contents
  ([Apple, Shortcuts Sharing & Privacy](https://www.apple.com/legal/privacy/data/en/shortcuts-sharing/),
  excerpt). A token left in an action without a question would be public (inferred).
- No source says that an automation travels with the link; openGym and Heartbridge do not mention
  one. Plan for each user to add it by hand (inferred).

> Corrected by the lead on 2026-12-17, from P9.2's plan, which read the page again: health-glance writes its lines to a file in
> iCloud Drive and sends no request. As the form of a request, "one line of text per sample" has one source (rudratosh).

> Added by the lead on 2026-12-17, from P9.2, part 4, which read a cited page again: **a block that finds nothing stops
> everything.** "Find Health Samples stops the whole shortcut when it matches nothing. Fill Missing does not prevent it", with
> the message "No Samples Found" ([angel-baez](https://angel-baez.com/blog/health-to-grok/), built and tested on iOS 27.2;
> verified, the passage read in the page itself; one source). With every kind in one request, one kind without a value in its
> days keeps all the others back. The page's own answer is to take that block out.

## Open questions

Each needs a real iPhone. Tests A to C fit in one Shortcut that ends in "Show Result" and sends
nothing.

- **A. Value, comma and percentage.** Find the latest Weight and the latest Body Fat Percentage;
  show Value, Unit and Type of each as text. Once with the region Türkiye, once with United States.
  Settles the comma, the scale of body fat and the unit text.
- **B. Turkish type.** Test A with the phone in Turkish: is Type "Weight" or a Turkish word? Note
  the Turkish labels of the actions for the guide.
- **C. Double count.** Find Steps for yesterday, grouped by day, without a Source filter; compare
  with the Health app. Only means something for a user with an Apple Watch or a second step source.
- **D. Array of dictionaries.** Two weights, "Repeat with Each" with a Dictionary inside, "Repeat
  Results" as the value of `samples` in the JSON body, sent to a local or test endpoint. Do real
  objects arrive, or texts that contain JSON?
- **E. Locked phone.** A Time of Day automation, the phone locked for more than 10 minutes before
  it. Is there a notification, an empty request, or no request?
- **F. A block that finds nothing** (added by the lead on 2026-12-17). Two blocks, the first one for a kind without a
  value in its days, then "Show Result". Does the Shortcut stop at the first one, and what does the phone show?
- Not found at all: the timeout and size limit of "Get Contents of URL", the size at which "Allow
  Sharing Large Amounts of Data" applies, and iOS 18's wording.
- Not read: an Apple Community thread on bugs of "Get Contents of URL" with JSON and File bodies
  (254598909; it did not load).

## Implications

### Product

1. **The fixed 08:00 run in P9.2 (scope item 4c) is unreliable by design:** a locked phone sends
   nothing. Options for the lead: an app trigger ("Is Opened") only; Time of Day plus an app
   trigger; or Time of Day only, with a warning. An app trigger fires several times a day, which the
   idempotent endpoint and its rate limit (60 an hour) must carry. This changes the task spec.
2. **Tell the user before they rely on it:** data arrives only while the phone is unlocked, a missed
   run is caught up by the next one only within the window the Shortcut asks for, and step totals
   may differ from the Health app for someone with an iPhone and a Watch.

### Backend

3. **Do not depend on the type names of the phone.** Accept a fixed identifier per kind that the
   guide or the shared Shortcut writes. If display names are accepted too, add "Active Calories" and
   "Body Mass" to the spec's list; "Active Energy" alone would count the real English name as
   unknown. Turkish names need test B first.
4. **Accept a value as a number or a text, with a point or a comma,** and reject a grouped number
   such as `"1,234"` or `"1.234,5"` instead of guessing. Keep body fat in both scales (a value up to
   1 is a fraction) until test A. Read the unit (lb, st, m, cm, kJ), or have the guide fix it; a
   missing unit must not silently mean kg.
5. **Settle the body's shape before the contract is fixed (test D).** The spec's array of
   dictionaries has no proven example. Options: keep it as specified; also accept parallel lists or
   one item per line, as two working projects do; or accept text lines only. Each extra shape is
   more code and more tests. Require ISO 8601 with an offset, and name the failing item in the
   error.
6. **A day's total is replaced, not added,** and a later, smaller total can be a day cut in half.
   The options are to take the last value, to keep the larger one, or to rely on a Shortcut filter
   with whole days. The table of P9.2 scope item 3 needs one of them in its plan.
7. **Never log `source` or put it in an error:** it can hold a person's name ("Frank's iPhone").

### Frontend

8. **P9.8's `/settings/health` page:** show when the last data arrived, because a locked run leaves
   no trace on the server. If the lead chooses a shared Shortcut, the page needs the iCloud link
   beside the URL and the token, which the user pastes into the import questions.

### Guide

9. **Share or build by hand:** an iCloud link with import questions for the URL and the token saves
   most steps and should avoid the Turkish picker, but someone has to keep it up to date and its
   contents are public. Building by hand needs both languages' labels. Either way the guide has to
   explain the automation itself, with the iOS 26 names ("Run Immediately") and the iOS 27 names
   ("Confirm Before Run" off; "Allow Running When Locked" does not help with Health).
10. **Steps the guide must contain:** a first run by hand with the phone unlocked, so the permission
    questions appear; "Format Date" as ISO 8601 with the time; "Group by Day" for steps and active
    energy only, with "Fill Missing" off and a filter that starts at the beginning of a day; one
    Source for a user with two devices; the space after "Bearer"; and "Allow Sharing Large Amounts
    of Data" if a run is blocked.
