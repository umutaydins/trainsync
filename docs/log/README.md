# Task log

Every AI session starts with no memory of the last one. The task log is how a session tells the next one where things stand.

The log starts on 2026-12-08, with the Hevy tasks of Phase 9. Tasks finished before that date have no file here; `README.md` ("Status") and the git history record them.

## What goes where

| Question | Where the answer lives |
| --- | --- |
| What changed in the code? | Git history and pull requests |
| Why was a design decision made? | `docs/decisions/` |
| What must the system do? | `docs/phases/` and `docs/tasks/` |
| Where does a task stand, and what should the next session know? | This folder |

Do not repeat in the log what one of the other three already records.

## Format

One file per task: `docs/log/<task-id>.md`, for example `docs/log/P9.11.md`.
Each session appends one entry at the bottom. Entries are never edited afterwards.

```
## 2026-12-08 · dev
Did: what this session finished, in two or three lines.
Verify: green, or red with the failing check. Name each command that was run.
Deviations: where the work left the approved plan, and why. "none" if none.
Open questions: what the owner must answer. "none" if none.
Lesson: what a later task should know and no rule file says yet. "none" if none.
Next: the first thing the next session should do.
```

For a QA session write `· qa` and give the verdict and the path of the QA report.

When a task ends, the lead appends the closing entry. It is the last entry of the file:

```
## 2026-12-09 · lead · closed
Status: done, dropped or blocked. Give the reason when it is not done.
Commits: the task commit, each fix commit, and the branch.
QA: the verdict, the path of the report, the number of fix rounds.
Left behind: every finding, note or piece of work that was not done, each with the task or file that carries it. "none" if none.
Decided for the owner: what the lead approved or answered under a delegation, each with its source. "none" if none.
Lessons: what went into `docs/conventions/lessons.md`. "none" if none.
```

## Rules

- Keep an entry under about fifteen lines. It is a handover note, not a diary.
- A task is closed only when its log ends with the lead's closing entry. What an agent told the lead and did not write down, the lead writes into the log in the same turn: a conversation is not a record.
- A `Lesson:` line is a proposal. The lead decides what goes into `docs/conventions/lessons.md`; no other agent edits that file.
- Write the entry before the session ends, also when the session failed or was stopped.
- A dev entry is committed in the task commit it describes. A QA entry and the closing entry are committed in the closing commit (`docs/conventions/git-workflow.md`).
- A log entry never holds a secret, a key or a person's data, and neither does a brief or a QA report: this folder is public with the repository.
- QA reports live next to the log: `docs/log/<task-id>-qa.md`, from `docs/templates/qa-report.md`.
- Task briefs live next to the log: `docs/log/<task-id>-brief.md`, from `docs/templates/task-brief.md`. The task spec itself stays in `docs/tasks/`.
