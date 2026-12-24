---
id: M6
title: The words by which the app knows pain and illness
phase: 8
depends_on: P9.7
---
Proposed by the lead on 2026-12-16 from P9.7 (part 3). Not started before the owner says so: it changes what the
bot answers. M5 is kept for the wall-clock statistics test, which is a question to the owner.

## Goal
A message about one's health gets the calm answer, in the bot and for a wish to the language model, and a message
about training does not.

## Why
`mentions_pain` (`src/trainsync/modules/coach/guardrails.py`, ADR 0030) decides whether the bot may roast and, since
P9.7, whether a wish is sent to the AI provider (ADR 0047). Of 20 made-up sentences on one's health it knew 3.

## Scope
1. Words, in Turkish and English, for what it does not know today: a bad or unstable joint, a tear ("tore"), surgery, a
   hernia or a slipped disc, pregnancy, a heart condition, blood pressure, diabetes, asthma, a doctor's advice.
2. No alarm for training words: "pull back on volume", "more pull back work". The same for two words of the guard rails
   in that file (`violations`): "80 kiloluk" (an 80-kilo set) is taken for a word on the body, and "dönmek", "dönmesi",
   "dönmen" (to go back) for a slur. They block an answer of the bot's questions today, and an explanation (P9.7,
   part 4). The slur itself stays blocked.
3. In max profanity `/stats` of a week with sick days gets a swearing opener, although the docstring of
   `modules/chat/progress.py` says it gets none: the dispatcher adds it again (seen in P9.9's plan). None there. And
   a week with sick days and more training than before gets the praise in the savage voice as its verdict, there and
   in the weekly message: calm too, or as it is (P9.9, part 4).
4. A table of sentences in both languages, about health and not, as the test of both directions. It also holds the
   sentences of the bot's check-in and its questions, which the same list reads.
5. ADR 0030 and ADR 0047 say what the list knows and that a list of words never knows all.

## Out of scope
- The list for distress (ADR 0032), unless the table shows a gap.
- A model that judges the message: the text would leave before anybody knew what it is about.

## Acceptance criteria
- [ ] Every sentence of the table gets the answer it should, in both languages.
- [ ] The bot's and the draft's own tests stay green; a changed expectation is named in the log.

## Verify
```
make verify
```
