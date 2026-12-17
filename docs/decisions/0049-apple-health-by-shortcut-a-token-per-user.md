# 0049 — Apple Health by Shortcut: lines of text under a token of the user's own

- Status: accepted (by the lead under the Hevy delegation, 2026-12-17; the owner reviews it at the checkpoint of Phase 9)
- Date: 2026-12-17

## Context
Apple Health has no server API, and trainsync has no native app. An iOS Shortcut can read Health samples and send them
(`docs/research/ios-shortcuts-health-samples.md`). P9.2's spec was written before accounts existed: it names a list of
tokens in the environment, which knows no user, a run at 08:00, when a locked phone can read nothing, and a JSON array of
dictionaries, which nobody has shown a Shortcut to send. What an iPhone writes for a decimal, a percentage or a Turkish
name is not known until somebody tries.

## Decision
- **A Shortcut that the user builds**, after a guide, run when an app is opened. No native app and no paid one.
- **One token per user**: 32 random bytes, shown once, stored as its SHA-256 and found by it, as Hevy's webhook secret is.
  It opens `POST /v1/health/ingest` and no other route; no session and no API key opens that one. It lives until its user
  replaces or removes it or deletes the account. A password change does not end it, and a login locked after wrong
  passwords does not stop it, since a stranger can cause that. Whoever has it can write samples for that user, and reads
  nothing but the counts of what they sent.
- **The body is lines of text**, one per sample: `kind | value | unit | start date | source`. That is the form somebody
  has shown a Shortcut to send.
- **Every tolerance has evidence; the rest is refused with words that say what to change.** A number with two readings is
  refused and not guessed. A missing unit never means kg. Body fat up to 1 is a share.
- **A line that cannot be used is left out and named**; it never stops the others. Where no line could be used the answer
  is an error, not a success with zeros. Answers and logs name lines, codes and counts, never what stood in a line: a
  source can hold a person's name.
- **Samples are measurements** (ADR 0042): its sample key, the source `apple_health`, the name of the source brought to one
  form first.
- **Steps and active energy are one value per day**, worked out by the phone, in a table of their own (`daily_totals`):
  they belong to a date and not to a moment. The server never adds samples up; a phone and a watch would count twice. The
  day is the one the phone wrote.
- **Of two totals of a day the larger stays.** Today's count grows, and the oldest day of a window can come cut in half:
  in a simulation "the last one wins" left 92 to 100 % of the days too low, and "the larger" none.
- **One user's ingests take turns** on the token's row, taken before any other. Without it two sends of the same samples in
  opposite order ended in a deadlock in every round tried. A change of the token and an account deletion wait for the one
  that is running.
- **A module of its own**, `modules/apple_health`, beside `hevy`: it owns a credential and a public route, and with P9.3 an
  upload. The tables of samples and totals and their writes stay in `modules/body`.

## Alternatives considered
- Tokens in the environment: no user, no change without the owner, and P9.8 makes them in the web.
- An array of dictionaries, alone or beside the lines: waits for a test on a real iPhone; a second form is a second guide.
- Parallel lists: proven, but about ninety actions and seven requests a run, and one missing value spoils a whole list.
- Refusing a request over one bad line: one odd sample would stop a user's data for as long as it is in the window.
- The last total wins: needs a window of whole days built by hand in every Shortcut, and shows no error without it.
- Ending the token with a password change, or a setting for the limit of 60 requests an hour: no need for either yet.

## Consequences
- A total that was too high (two devices added up, a wrong entry deleted in Health later) stays for the days already sent,
  and no route corrects it. The guide has the user choose one source before the first run. P9.3 brings totals under a
  source of its own and may revise the rule.
- Data comes only from an unlocked phone and only for the days of the Shortcut's window; a run that failed leaves no trace
  here. Two times are kept, when a request last came and when one last brought data, so that a user can tell.
- ADR 0042 says that P9.2 adds sources and keys, not tables. That holds for measurements; totals are none.
- Which weight counts when one is typed by hand and a device reports another for the same day is still the owner's to say,
  and has to be answered before this is deployed (`docs/log/P9.2-brief.md`).
- What an iPhone really writes is an owner check in `docs/operations.md`; a form that proves wrong is one entry in a list
  of names, units or number rules.
