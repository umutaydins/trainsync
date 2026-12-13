# Connecting Hevy (Phase 9)

Workouts you log in the Hevy app come into trainsync on their own, and trainsync can send your
active program back to Hevy as routines. Each user connects their own Hevy account with their own
API key. The design is [ADR 0040](decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md);
running it on the server is the "Hevy" section of [operations.md](operations.md#hevy), where the
owner checks 39 to 54 record what only the real account can show.

## 1. What you need

- **Hevy Pro.** Hevy gives its API to Pro members only (<https://hevy.com/plans>;
  [research](research/hevy-key-page-and-webhook-form.md)).
- **A trainsync server with Hevy on.** While the server has `HEVY_ENABLED=false`, the default,
  the web app shows no Hevy card and every Hevy route answers 404. Section 7 says how the owner
  turns it on.
- **A trainsync account**, signed in to the web app.

## 2. Getting your API key

The key is made on the Hevy website, not in the app, as a third-party guide describes it
([research](research/hevy-key-page-and-webhook-form.md)):

1. Go to <https://hevy.com> and sign in.
2. Open Settings, then Developer.
3. Choose "Generate API Key" and copy the key it shows.

Two guides give the page as `https://hevy.com/settings?developer`. That URL is not verified yet
(owner check 46), and no source found a way to the key in the mobile app.

Treat the key like a password: it can read and change your Hevy data. Paste it only into the
trainsync card; it is never shown again.

## 3. Connecting

On Me → Connections, the Hevy card: paste the key into "Hevy API key" and choose "Connect Hevy".
The API behind it is `PUT /v1/me/hevy` with `{"api_key": "…"}`, signed in.

- trainsync asks Hevy once whether the key works (`GET /v1/user/info`), then stores it
  encrypted. A key Hevy refuses is not stored ("Hevy did not accept this key"). A Hevy account
  that another trainsync account has connected is refused too: one Hevy account belongs to one
  trainsync account.
- In the background, the worker then:
  - imports your whole Hevy history, 10 workouts a page; the card shows "page N of M", then
    "History imported";
  - links each of your Hevy exercises to a trainsync exercise: Hevy's built-in exercises from a
    fixed map, your own Hevy exercises as new trainsync exercises, and the other built-ins when a
    workout first uses them;
  - reads your body weight, body fat and lean mass from Hevy.
- After the first import, a sync every 15 minutes brings new workouts, edits and deletions.
- Imported workouts carry a "Hevy" badge in Training → History and are read-only here. Change
  them in Hevy; the change comes in with the next sync.
- Sets trainsync cannot store, such as timed or distance sets, are counted by reason on the
  workout and on the card, and are kept as Hevy sent them.
- Review the links on `/me/connections/hevy/exercises` ("Review exercise links"). Changing a link
  rebuilds your Hevy workouts that use it, without a call to Hevy.
- A new key for the same Hevy account ("Enter a new key") keeps your data and your links. If
  Hevy refuses your key later, the card says so, and syncing and the push wait until you enter a
  new one.

## 4. The webhook (optional)

With a webhook, Hevy tells trainsync about a saved workout at once, instead of at the next sync.
Hevy's API has no endpoint for webhooks, so you set it up on Hevy's site yourself:

1. On the Hevy card, under Webhook, choose "Create webhook secret". The card shows two values,
   **once**: the webhook URL (`<server>/webhooks/hevy`) and the authorization header value
   (`Bearer …`). Copy both now.
2. In Hevy's developer settings on hevy.com, add a webhook. Paste the URL, paste the value as its
   authorization header, exactly as shown, and save.

No public source describes Hevy's webhook form or its labels
([research](research/hevy-key-page-and-webhook-form.md)); the owner reads them in check 46. It is
also open whether Hevy sends the value as given or adds `Bearer` itself (check 47). trainsync
takes the value with or without one leading `Bearer`. If the card keeps saying "No delivery from
Hevy yet" after you saved a workout, paste only the part after `Bearer ` at Hevy.

- The webhook fires for new workouts only. Edits and deletions come with the sync.
- "Rotate secret" makes new values; the old secret stops working at once, so paste the new ones at
  Hevy. "Remove webhook" refuses Hevy's next delivery; remove the webhook on Hevy's site too.
- Hevy tries a failed delivery again after 1, 5 and 15 minutes and then removes the webhook
  (ADR 0040). After the server was down or had Hevy off for longer, set the webhook up again.
- Without a webhook, nothing is lost: the sync brings every workout within 15 minutes.

## 5. What trainsync writes to Hevy

Nothing, unless you switch on "Send my program to Hevy" on the card. Then:

- your active program becomes one folder in Hevy, with one routine per program day, each set
  with its rep range and the weight trainsync suggests;
- an exercise of your program that Hevy has no template for gets a custom template in your Hevy
  account;
- a routine is written again only when its day changes in trainsync (a new program version, a new
  suggestion after a workout). An edit you make to such a routine in Hevy is overwritten at the
  next change of that day;
- writes are paced under Hevy's limits for each account (40 routine creates and 20 updates per
  5 minutes); past them, the rest waits for the window.

trainsync never deletes anything in Hevy; Hevy's API cannot. Routines of days that are no longer
in your program, or of a program you replaced, stay in Hevy: the card counts them, and you delete
them in the Hevy app. Switching the push off sends nothing more and leaves what was sent.

A workout you start from such a routine in Hevy comes back as a workout of that program day, so
your rotation moves on.

## 6. Disconnecting

"Disconnect Hevy" on the card, or `DELETE /v1/me/hevy`:

- **Deleted here**: your Hevy key and webhook secret at once; then, in the background, the
  imported workouts and their sets, the exercise links, the routine mapping and the body
  measurements from Hevy.
- **Stays here**: the exercises the sync made for you, now your own, and everything you logged in
  trainsync.
- **Stays at Hevy**: everything in your Hevy account, the routines trainsync sent included.

Connecting again later imports your history again and finds those exercises again by their
slug. Deleting
your trainsync account removes the key at once as well.

## 7. On the server: turning Hevy on and off (the owner)

- **Production**: set `HEVY_ENABLED=true` in `.env.prod` and run `scripts/mac-prod.sh up`, which
  recreates the containers with the new value. `compose.prod.yml` passes `HEVY_ENABLED` to the
  migrate, api, worker and bot containers; the other `HEVY_*` settings are not passed and keep
  the application's defaults (`.env.example`). Hevy's webhook URL is built on
  `PUBLIC_API_BASE_URL`. Do this after the Phase 9 deploy (owner checks 39 and 40).
- **Local stack**: `HEVY_ENABLED=true` in `.env` or the shell, with the fake key
  `fake-hevy-key-1` (README, "Configuration added for Hevy").
- **Off**: `HEVY_ENABLED=false`, then `scripts/mac-prod.sh up`. Every Hevy route and the webhook
  answer 404, no call goes to Hevy, and the web hides the card. Everything stored stays, and
  imported workouts stay visible and read-only. A key stored while Hevy is off cannot be removed
  through the API: operations.md, "Hevy", says what to do then.

## 8. Privacy

- Your key is stored encrypted, is never shown again, and is in no answer, export or log line.
  The webhook secret is stored only as a hash.
- trainsync reads your Hevy user id and username, your workouts, your exercise templates and
  your body measurements. With the push on, it also reads and writes your routines and routine
  folders, and creates the custom templates they need. It reads nothing else.
- Hevy's data is used for your statistics, records, suggestions and digests, like workouts you log
  here. A question you ask the assistant sends training numbers to the AI provider (ADR 0014).
- The web app's privacy page (`/privacy`) has a Hevy section.
