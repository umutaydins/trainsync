# 0047 — LLM drafts: one request, four kinds of change, judged by the rules; body and food data never leave

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Phase 9 checkpoint (P9.10)
- Date: 2026-12-16

## Context
P9.7 lets a user ask a language model for changes to their program, and for an explanation of a proposal.
The task spec was written before accounts, ADR 0045 and ADR 0046: it gives the model tools to read training,
body and nutrition, and the whole typed change list as its input. ADR 0014 uses a model only to choose reads
and to phrase an answer. Here its output can become something a person trains by, and personal data can leave
for a third party. The plan, a simulation of drafts beside the weekly rules, and the lead's answers are in
`docs/log/P9.7-brief.md`.

## Decision
- **A switch of its own.** `PROPOSALS_LLM_ENABLED`, off by default, beside `ANTHROPIC_API_KEY`. A key that was
  set for the bot's questions turns nothing on. Switching it on is the owner's: it costs money and sends data.
- **Only when the user asks.** No cron and no weekly review calls the model.
- **One request without tools.** The API sends the program's plan and the user's wish and gets an answer bound by
  a schema, within the request, 25 seconds in all, with no transaction or lock held meanwhile.
- **What leaves for a draft:** the goal, the weekly sets per muscle, each day's weekday and its name where that is one
  of the generator's own, each place's exercise with its muscle, equipment and role, sets, range and rest, the
  exercises offered for a swap, and the wish, the one free text (at most 300 characters). **What never
  leaves:** body weight, anything about food, the weights lifted (in a draft), names the user chose, custom
  exercise names, dates, notes, ids of the user. An explanation of a program proposal sends its reasons, a strength goal
  among them, the numbers of its reasons and changes, the weights lifted among them, and the exercises they name (one of the user's own as "custom
  exercise"), without the trend weight and the goal behind a volume cut.
- **A wish that mentions pain, illness or distress is not sent**, as far as the word lists of ADR 0030 and ADR 0032
  know the words. The client shows the calm text.
- **Four kinds of change:** sets, rep range, rest, another exercise; each names a place and the new value. The code
  makes the entries of ADR 0043 from them, so what is stored, shown and approved is ADR 0045's list. The model
  never names a weight: the code adds one, by the stall rule's formula, only when a rep range goes up.
- **The rules judge each change**, together with those already kept. Beside the bounds the generator and the
  rules have today (1 to 5 sets, 6 to 24 weekly sets per muscle, rep ranges of their height and 3 to 5 wide, their
  rests and holds), two are new: at most 2 sets more per muscle than was planned seven days before, and at most 8 places in a draft. Raises
  and cuts are counted apart, so a part that the user approves keeps the bounds too. What does not stand is left
  out with a code, in the answer and as a count in the log line; it is not stored.
- **Calories and protein are never the model's** (ADR 0046). A nutrition proposal is explained by a fixed text
  from its typed reason, and nothing leaves for it.
- **A proposal like any other.** Pending, `source = llm`, one reason per place (`llm_draft`, without a sentence of
  the model), approved whole or in part, its version with `change_source = llm`. Never applied without the user.
- **Beside the weekly review the rules go first.** A proposal that waits blocks a draft; a review that writes
  expires a draft that waits. Drafts are no part of the rules' memory: to the rules an approved draft is what a
  hand edit is. `review_date` is the day it was asked for.
- **An explanation's numbers are checked**: each must be one of the request's, and the text passes the guard rails
  of ADR 0030, else it is not shown. Neither kind of text is stored.
- **A limit of its own**, 10 calls per user and local day for drafts and explanations together, the owner exempt, as
  for the bot's questions. Every other bound holds for everybody.

## Alternatives considered
- The spec's read tools: body and food data would leave because a model chose to look, and forced tool use is
  refused by the default model.
- All sixteen kinds of ADR 0043's diff as the model's input: it would have to repeat every old value and count
  places on the changed side. Days, names, goals and the order of exercises have the editor and the generator.
- Fixed choices in place of a free wish: code alone could serve them.
- A worker job: the key would stay further from the internet, but it needs a store for the answer and a third route
  to save a wait of seconds. The `api` service already holds the token key and the database.
- A draft that replaces a waiting rule proposal: the weekly review would lose its week.
- A column for what was left out: a draft of which nothing stands has no row, so it would miss the case that matters.
- No bound on the pace: in the simulation a model that always asks for the most adds 49 sets within a week to a
  program of 79; with the bound about 20.
- A rest of three weeks per place: it would empty 18 % of plausible weekly drafts.
- The model's words on a calorie target: the reason already holds every number, and a wrong word can do harm.

## Consequences
- No test shows whether a real model's drafts are sensible, how often its text passes the number check, or how its
  Turkish reads. The owner tries some with the real key before the switch stays on.
- The bounds on the pace and on the size of a draft come from a simulation, not from a source.
- A user who changes rep ranges and exercises every day takes the load rules' evidence away (2.4 deloads in 13
  weeks for 21.4), as daily hand edits do.
- "Swap the bench, it hurts my shoulder" gets no draft.
- The word lists were made for roasting a chat message and not for this. Of 20 sentences on one's health that the lead
  made up, they knew 3. Among the 17 that would be sent, and a draft made: "I am pregnant", "I have a heart
  condition", "Bel fıtığım var" (a slipped disc). Of 28 plain wishes they refused 2, both with "pull back". Better lists are M6
  (`docs/tasks/M6-words-for-pain-and-illness.md`), which the lead recommends before the switch goes on; until then
  the sentence beside the field asks to write nothing about one's health (P9.8).
- A stall can later propose an exercise that a draft swapped out.
- **The bounds hold as of the day the draft is asked for**, as a weekly proposal's do as of its Sunday. An approval
  asks for the same program version and does not judge the pace again: a draft waits for a week at most, and a
  muscle that was cut by six sets six days before the draft was asked for can go back up by eight in one step when it
  is approved (seen by QA). Judging it again would need an answer of its own at the approval; the user sees the
  numbers and decides.
- The second look under the lock compares the program's version and what waits. A rule proposal that comes and is
  rejected within the 25 seconds of a call is not seen, so a raise can be stored that a moment later would be
  `held_back`.
- A higher rep range without a session of the last 28 days is left out only where the program has a start weight.
  Without one the range goes up and no weight comes with it: on a new program that is right, after a long pause the
  next suggestion is the old weight until the progression lowers it.
- "Make it 5 x 5" gets no draft: with one number for a range the double progression missed a quarter of the sets.
  An exercise of the user's own is neither offered nor swapped out. The editor does both.
- The weight that comes with a higher range can lie above the one last Sunday's deload set (by 5.9 % at most in the
  simulation), never above the weight last lifted.
- The number check does not see a right number in a wrong sentence, nor "half" or "twice". Clients show the typed
  reason beside the text.
- How loose that is: with every number of 71 made-up good texts moved by a plausible step, the check let 9 % of the
  wrong weights pass and 52 % of the wrong small counts (sets, reps, sessions off by 1 or 2), because a small number
  nearly always stands somewhere in the request. It refused 3 of the 71 as they were; each costs the user a call.
- The weight "before" a change that an explanation names is the one last lifted, not the program's stored start
  weight, which can be months old.
- The key is in the environment of the `api` service, the process the internet reaches.
- Anthropic keeps inputs and outputs for up to 30 days, longer when they are flagged under its usage policy (its
  privacy page, read on the date above). The privacy page of the web says what is sent before the switch goes on
  (P9.8).
