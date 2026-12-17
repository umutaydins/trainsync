# 0048 — Proposals in the chat: one message each, decided by a press; the week stays Monday's message

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Phase 9 checkpoint (P9.10)
- Date: 2026-12-16
- Amends: [ADR 0032](0032-food-roast-profanity-level-and-distress.md) (which messages get no opener), [ADR 0038](0038-progress-stats-aggregation.md) (what the weekly digest holds)

## Context
The weekly reviews write proposals for a user's program (ADR 0045) and targets (ADR 0046), and nothing shows them.
P9.9 brings them into the Telegram chat with buttons, and asks for a summary on Sunday. The bot has a digest of the
last week on Monday morning (P8.11), handles one update at a time for all users, and remembers for a minute whom a
chat belongs to. The plan, a simulation of ten weeks of evenings and nights, and the lead's answers are in
`docs/log/P9.9-brief.md`.

## Decision
- **One message per proposal, sent by a tick.** Every five minutes the worker looks for proposals of the weekly
  reviews that were not announced, claims each (ADR 0012) and sends it with its reasons, its changes and the buttons.
  Quiet hours hold it, and it is sent until the end of the day after the review, never later. What was decided,
  expired or became stale before that is not sent. Minor changes that were applied by themselves are told, without
  buttons to decide. A draft (ADR 0047) is not: its user asked for it a moment ago.
- **The bot decides nothing.** A press calls `/v1/proposals` as the user the chat is linked to at that moment, which
  the bot asks anew for each press. Approve takes the whole proposal; a part is chosen on the web. Every refusal of
  the API has its sentence, and a second press says what is true by now.
- **One weekly message, on Monday.** The digest also says the running distance, the planned workouts done, the trend
  weight with its change and up to five goals. There is no Sunday summary. `/progress` shows the same for this week
  so far, and `/stats` stays without a word on the body (ADR 0030).
- **The order keeps the coach's voice clear of the body.** Training and the verdict in the coach's voice first, then
  a heading and the block on scale, food and goals, the same in every tone.
- **Reasons and changes are in the neutral layer.** The tone has the title, the last line and the answer to a press
  on a program's proposal.
- **No swearing opener** before a proposal of targets, before one that follows a low adherence or a volume cut, and
  before a week with sick days. Two weeks of few sessions can be two weeks of illness, and a sentence for people with
  an eating disorder has no swear word above it. The answer to a press has none either, unless it is a decision that
  went through on a program's proposal that is not one of these.
- **A volume cut names the goal for the scale and not its weights.** The user learns why, and a training message
  holds no number of the body.
- **The texts on who should talk to a doctor or a dietitian, on gaps in the log, and on a target that stays** stand in
  the message of a target, before its buttons (ADR 0046).
- **An explanation runs beside the bot's loop**, as a task that answers later, so that one press holds nobody up. One
  request per user and proposal while a text is under way or was shown. The message says before the press what goes
  to Anthropic: the reasons and the numbers, with the exercises and the loads lifted where there are any, and that the
  scale's readings and the goal for it do not. Before a text is sent the bot asks anew whose chat it is. Targets have
  no such button: their message holds the fixed text.
- **The digests' switch covers all of it** (`stats_digest_enabled`, `STATS_DIGEST_ENABLED`): who turned the digests off
  gets nothing new.

## Alternatives considered
- A summary on Sunday evening beside the digest: the same week twice within a night, while the week is not over and
  up to four timed messages stand in that evening already.
- The digest moved to Sunday: a workout of Sunday night would be in no weekly message.
- A job queued after a review's commit: a lost job is a lost message, and it would wait through the quiet hours.
- One message for a program's proposal and the targets of one evening: two decisions behind two sets of buttons.
- The user's id in a button's data: a second truth beside the link of the chat.
- A switch of its own for proposals: a column, three models and a control for a choice nobody asked for yet.
- Updates of different chats handled side by side: order, offset and shutdown of the whole bot would change for one
  button.

## Consequences
- At most three messages more a week, typically one or two, on Sunday evening or Monday morning.
- The trend weight and the goals go through Telegram, whose servers can read a bot's messages. The privacy page says
  so before the first deploy (P9.8). Who does not want it turns the digests off, and then gets no proposals in the
  chat either.
- Monday's message counts the last week against the program and the calorie target as they are on Monday, as the
  dashboard does. An approval on Sunday evening changes both, so the two lines say "as it is now" and "target now".
- A worker that dies between the claim and the send loses that message. The proposal waits on the web.
- In a group chat everybody who can press can decide, as everybody can log a set there today.
- A chat that blocked the bot is tried about 220 times for each proposal, as the check-in and the digest already do.
- No test shows how a message looks on a phone, nor how its Turkish reads. The owner reads both (P9.10).
