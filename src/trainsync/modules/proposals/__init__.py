"""Proposals to change a user's program (P9.5, ADR 0045) or their calorie and protein targets
(P9.6, ADR 0046), with the reasons for each change: the `proposals` table, the typed changes and
reasons it holds (`changes.py`), the weekly review of the program (`review.py`, its rules in
`rules/`) and the one of the targets (`nutrition/`), their jobs and the cron (`tasks.py`), and the
`/v1/proposals` routes (`router.py`). In `llm/` the drafts a user asks a language model for, judged
by the rules, and the explanation of a proposal (P9.7, ADR 0047)."""
