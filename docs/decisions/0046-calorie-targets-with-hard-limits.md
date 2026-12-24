# 0046 — Calorie and protein targets: an estimate from the log and the weight, hard limits first, the user approves

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Phase 9 checkpoint (P9.10)
- Date: 2026-12-16

## Context
P9.6 estimates what a user burns from what they logged and how their weight moved, and proposes a
calorie and a protein target toward their own weight goal. ADR 0019 says "The API never proposes
targets or deficits"; the Phase 9 plan, which is later, asks for exactly that, with limits. People may
eat by these numbers, so a wrong one can harm. The spec's own formula, simulated over months, breaks
the spec's own limits: an estimate that is too low passes every limit on paper while the person's real
deficit is far larger (27 % with two weights a week and 34 % with one, under a limit of 25 %). The
plan, the simulation and the lead's answers are in `docs/log/P9.6-brief.md`; the health numbers come
from three files in `docs/research/`, named where they are used.

## Decision
- **One sentence of ADR 0019 is replaced**: the API proposes targets, through the proposals of ADR 0045.
  Everything else there stays: the formulas, every gap shown and never guessed, and a target the user
  types below the BMR stored as entered with a neutral warning.
- **The estimate** is `mean logged intake − slope of the weight × 7700 kcal`, over the longest window of
  21 to 14 local days that ends yesterday.
  - The slope is the median of the slopes between every two daily weights, not the change of the trend
    weight: the trend lags by nine weighings, and that lag made the spec's estimate too low.
  - A day counts as logged when its entries reach 80 % of the BMR, and 80 % of the window's days must.
    The window holds six weights or more, the first and the last at least twelve days apart.
  - Four windows a week apart are smoothed, each new one counting one third. The estimate is computed
    from the history at every call and never stored, so it never depends on when it was asked for.
  - Outside 1.2 to 2.5 times the BMR there is no estimate (`energy-expenditure-range.md`). 1.2 marks what
    nobody who is up and about burns; it does not show that a log is complete. Stricter choices (1.27,
    1.35, a logged day at 87 %) were simulated: they protected nobody more and left small and less
    active people without an estimate.
- **Who gets no proposal, and no deficit.**
  - No proposal at all for a user who may be under 18, judged by the birth year
    (`energy-deficit-limits.md`).
  - While the trend weight or the weight goal lies below a BMI of 20, or 22 from the age of 70, the app
    only raises a calorie target the user already has, and never to less than the estimate. It proposes
    no first target and no lower one. These are the lines for a low BMI of the GLIM consensus. They are
    stricter than underweight (18.5) and more permissive than the guidelines on weight loss, which start
    at 25.
  - No calories and no protein without an active weight goal, without an estimate, or with fewer than
    five logged days in the last seven.
- **The limits, in this order.** Safety comes before the goal and before the step.
  1. The floor: the highest of the BMR, 1200 kcal (female) or 1500 kcal (male)
     (`energy-deficit-limits.md`), 75 % of the estimate, and a loss of 0.75 % of the trend weight a week.
     The ceiling: 115 % of the estimate.
  2. The rate the goal asks for, by its date. Without one, 0.5 % of the trend weight a week for a loss
     and 0.25 % for a gain, a gain being at least the 150 kcal a proposal needs: below about 54.5 kg
     0.25 % is less than that, and someone light who wants to gain would never get one
     (`weight-change-rate-and-protein.md`). Toward the estimate once the goal is reached.
  3. One step of at most 150 kcal from the present target. A target outside floor and ceiling is brought
     to them at once: the step gives way, not the limit.
- **The rhythm.** Nothing is proposed for a difference under 150 kcal. After an approved change no lower
  target for two reviews, a higher one at any time. After a no, that question rests for two reviews.
  Nobody who already eats less than a lower target is asked for it.
- **Protein**: 1.6 to 2.2 g per kg of the trend weight, which counts up to the weight of a BMI of 30,
  because the need does not grow with body fat (`weight-change-rate-and-protein.md`). The app proposes only
  to raise: 1.6 g/kg for a target below it or for none. A higher target is the user's and stays.
- **The proposal** is a row of ADR 0045's table with `kind = nutrition`: typed changes of its own
  (calories, protein), each with a reason that holds its numbers, approved apart or together. It is
  stale, and can only be rejected, when the user could get no proposal any more (no profile, no active
  weight goal, or a birth year by which they may be under 18); when a target it replaces is another one;
  for the calories when the goal or the BMR behind them changed, for the protein when a new height moves the
  weight that counts; and from the eighth day after its Sunday on, also where no review ran since. Weights
  and the food log do not make it stale: they move every day, and the next review reads them. A second weekly job
  makes it, for users with a profile and a weight goal, program or not. One may be pending per user.
  It is never applied without the user, and the table refuses it: `auto_apply_minor` is about training.
- **Locks**: the user's row shared, the profile row, then the proposal.
- **The way back** is the approved proposal: it holds the old target and the new one, and the user sets
  the old one again like any target. There is no table of versions.
- **No reason is given for silence.** Why the rule proposed nothing to a user can be their age or their
  weight. It is neither logged nor answered: the job's line says `nothing` for all of them. Only what is
  missing before the rule runs is named there, a profile, a weight goal or an estimate.

## Alternatives considered
- The spec's formula word for word: see the context.
- A least-squares slope: one mistyped weight or five sick days move it by 600 kcal.
- Any entry makes a logged day: someone who half-logs three days in ten reaches a real deficit of 31 %.
- Ending the window today: an open day lowers the intake.
- A stored weekly estimate: one missed run changes every later value.
- No deficit below a BMI of 25, as the NHS app does: fully backed, but it leaves out most lean people who
  train. 18.5: the line of harm itself, with no distance to it.
- The step before the limits: the API would propose targets below the BMR, week after week.
- Under the line for a low BMI, the estimate as the floor and nothing more: it holds on paper only. A woman
  at a BMI of 19 who logs three quarters, then everything, was told to eat 1595 kcal while she burned 2120,
  and one who wanted to gain lost 0.5 % a week. An estimate for them only from 1.4 times the BMR on: the
  real deficit was still 14 %. No calories at all under the line: never less food by the app, but someone at
  a BMI of 19 who keeps to a target of 70 % of what they burn stays at a real deficit of 29 %, where the raise
  brings them to 7 %.
- Protein per kg of the whole weight at any BMI: 224 g for 140 kg, where the sources on obesity say that the
  actual weight overestimates the need. Lowering a target above 2.2 g/kg: lean people in a deficit have
  support for more.
- A version table or a revert route for one number.
- One weekly job for program and nutrition: an error in one half would cost the user the other.

## Consequences
- **Someone who logs about three quarters of what they eat, and everything once a target is approved,
  reaches a real deficit of about 28 % (up to 34 % if they are very active) and loses about 1 % a week
  for some four weeks, until the estimate has caught up.** The log cannot show it, and no bound that was
  tried catches it without shutting out people who log well.
- **The limits hold for the estimate, not for the person.** Of 1500 simulated people who log well, 7 in 100
  had a real deficit above 25 % in their worst four weeks (25.6 % at the 95th percentile, 27.9 % at the
  99th), and three were once given a target below their true BMR, by 85 kcal at most.
- **Someone who becomes much more active during a loss is in a larger deficit until the estimate has caught
  up, which takes about four weeks**: 25 % (29 % at the 95th percentile) for a rise from 1.55 to 1.9 times the
  BMR in the eighth week, 32 % (36 %) to 2.2 times. The same target kept without the app does worse (29 % and
  38 %). The later the rise, the larger: up to 27 % (30 %) and 33 % (36 %) in this simulation, 28 % (31 %) and
  36 % (39 %) in the one QA wrote on its own. The clients say so beside the calories (P9.8).
- **An approved lower target outlives the estimate.** Who stops weighing or logging, or ends the goal, gets no
  further proposal, so the target for a loss stays as it is, also past the goal. Simulated by QA: a woman of
  165 cm on the way from 62 to 55 kg stops weighing after six weeks and goes on eating by the target; after a
  year she is at 52.2 kg, a BMI of 19.2, where she ends at 54.5 kg if she keeps weighing. The clients say so
  (P9.8, P9.9); whether the app should speak up by itself is the owner's question.
- **Someone under the line for a low BMI can end up eating less by a raise**, if three things meet: a target
  of their own below what they burn, a log that leaves out a tenth of their food or more, and a full log once
  the raise is approved. The new target comes from the log, so it can lie below what they really ate: a real
  deficit of up to 17 % (21.6 % at the 95th percentile) where it was 4.5 %. Had they begun to log everything
  with their own target, it would be 31 %. The clients say that a target is worked out from the log and is too
  low when food is missing from it (P9.8, P9.9).
- Someone under the line for a low BMI who has no calorie target gets no calories proposed, also if they log
  everything and want to gain. They can type a target, and the app then only raises it.
- Someone who weighs once a week, or who hardly eats on two days of every week, gets no estimate.
- An endurance athlete in heavy training can truly burn more than 2.5 times the BMR and gets none either.
- The BMR is itself an estimate, off by more than 10 % for one person in five to one in three, and the
  equation was made from people of 19 to 78.
- The app does not know about a pregnancy, breastfeeding, an eating disorder, a kidney disease or another
  illness. The one guard is that nothing is proposed without a weight goal the user set. The clients say who
  should talk to a doctor or a dietitian first (P9.8, P9.9), beside the calories and beside the protein: in
  kidney disease the guidelines give half of what is proposed here.
- No guideline gives a rate for gaining weight; 0.25 % is the low end of what two reviews by one group say.
- 0.75 % a week is more than 1 kg above about 133 kg, over the NHS's pace. The limit of 25 % stops nearly
  everyone earlier.
- A present target less than 150 kcal beyond a limit stays until the next change.
- The limits are those of the proposal's Sunday, and an approval does not work them out again. In the
  simulation 0.07 % of the first or lower targets approved one to six days late lay more than 150 kcal below
  the floor of that day (293 kcal at most), no more than of those approved on the Sunday and looked at as
  many days later (0.09 %). The exception is a weight that falls under the line for a low BMI in the same
  week, because the floor then jumps to the estimate: 7 late answers of 180 and 8 at once, by 821 kcal at
  most. The next review then asks for a raise.
- After a yes only a lower target rests. A raise that the user takes back is therefore asked again on the next
  Sunday.
- ADR 0019's factor of 1.2 for a sedentary day has no support for people who live freely (1.35 to 1.40);
  changing it is a task of its own.
