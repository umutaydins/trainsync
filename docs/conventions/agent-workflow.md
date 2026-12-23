# Agent workflow

How people and AI agents work together in this repository. `CLAUDE.md` holds the rules for code; this file holds the rules for who does what, in which order, and how work is handed over.

The workflow was copied on 2026-12-08, on the owner's instruction, from the owner's be-shop repository and fitted to this one: tasks come from `docs/tasks/`, a task ends with a commit on the working branch instead of a pull request of its own, and the checks are this repository's `make` targets. Tasks finished before that date have no brief and no log; `README.md` ("Status") and the git history record them.

## Roles

| Role | Does | Never does |
| --- | --- | --- |
| Owner | Approves plans, reviews contracts, reads the diff, opens and merges pull requests. | Merges work whose task has no passing QA report. |
| Dev agent | One task, one branch, one task commit. Writes the task log. | Merges, pushes, reviews its own work, changes files outside the task brief. |
| QA agent | Reviews one task's commits in a fresh session and writes the QA report. | Edits the code under review. |
| Lead agent | Talks to the owner, writes task briefs, hands tasks to dev, QA and research agents, carries each task through the gates. | Writes code, fixes a finding itself, pushes, merges, or answers a "Stop and ask" item outside a delegation written under "Owner delegation". |
| Research agent | Investigates one topic and writes one file in `docs/research/`. | Decides anything, changes files outside `docs/research/`. |
| Technical writer | Writes the code tour and the checkpoint guide at every checkpoint, from the code as it stands. | Decides anything, edits code, tests or migrations, describes what is not in the code. |

## Agent definitions

The agent roles are defined as Claude Code agents in `.claude/agents/`: `lead`, `researcher`, `backend` and `frontend` (both dev agents), `qa`, and `technical-writer`.
`backend-deep` and `frontend-deep` are the same dev agents at a higher effort setting; the lead uses them for tasks whose brief says risk level high.
`researcher-quick` and `researcher-deep` are the research agent at a lower and a higher depth; the lead picks the depth by the question.
`.claude/settings.json` makes `lead` the agent of a session started in this repository. The lead starts the others, each with its own context.
A dev or QA session may still be started directly, for example `claude --agent qa`; the rules below apply either way.

## Research

- Research results live in `docs/research/`, one file per topic, listed in `docs/research/INDEX.md`.
- Each file ends with an "Implications" section split by area. That section is what briefs cite.
- Research is input, not a decision. An implication that changes the architecture, the data model or the API becomes a decision record first.
- A task follows research only where its brief cites it under "Design references".

## Gates

1. **Gate 1, before code.** The task brief is filled in and the dev agent's plan is in it. The owner approves.
2. **Contract check, before implementation.** If the task adds or changes a migration, the API (`docs/openapi.json`) or a setting, the owner reviews those first.
3. **Gate 2, before the task is closed.** `make verify` and the other commands under "Verify" of the task spec are green, and the QA report says PASS or PASS WITH NOTES. The owner reads the diff and accepts the task.

A branch is merged into `main` by the owner, through a pull request, when every task on it is closed (`docs/conventions/git-workflow.md`).

Nothing skips a gate. A small task still has a brief; it is just a short one.

## Checkpoints

The owner follows the project by trying it and by reading its code at fixed points. A checkpoint closes every phase, and any part of a phase that the owner names. The last task of every phase is its gate task (`docs/tasks/README.md`); that task is also the checkpoint task.

At a checkpoint three things exist. A phase is not done without them.

1. **Something to use.** What the phase built for a person can be reached in the web app or in the Telegram bot, running against the real API after `make compose-up`. Nothing a person is meant to use can be reached only through an API call or a test. So a phase plan holds the screens and bot commands of its own features, in the same phase as their backend.
2. **A guide to the code as it stands.** The technical writer writes it from the code, not from the briefs: `docs/guide/code-tour.md`, the standing tour of the code base, brought up to date (created at the first checkpoint, the Hevy checkpoint of P9.19), and one checkpoint guide, `docs/guide/checkpoint-<name>.md`, from `docs/templates/checkpoint-guide.md`. Every statement about the code names the file it comes from. It is written so that a developer who joins later finds their way without the chat history.
3. **The owner's review.** The lead reports that the checkpoint is ready and stops. The owner tries the path, reads the guide and looks at the code. No task of the next phase starts before the owner's go, also under a delegation. The go and its date are written into the checkpoint guide. What the owner asks for becomes a task or a decision record; nothing is changed on the side.

How a checkpoint runs:

- The lead writes the brief of the gate task like any other.
- The lead sends the technical writer after the last feature task of the phase is closed. The writer reads the code, runs `make compose-up` and `make verify`, walks the path, and writes its files. It changes nothing else.
- What the writer finds wrong goes into the guide under "Findings": a document that no longer matches the code, a name that misleads, code it could not explain, a screen that is missing. It fixes none of it. The lead turns each finding into a task or takes it to the owner.
- The writer's commit is docs-only. The lead reads it against the code before the owner sees it.
- Between checkpoints the rule of `CLAUDE.md` still holds: a change updates the document and the diagram it touches, in the same commit. The guide does not replace that; it checks it.
- An owner check in `docs/operations.md` is recorded by the owner only. No agent fills in the output of a command it did not run on the production machine.

## Owner delegation

The owner may hand the gates to the lead agent for a stated scope. A delegation is written in this section with its date and scope. It ends when the scope is done or when the owner says so, whichever comes first. Without a delegation in force, only the owner approves and accepts.

**In force: the Hevy tasks of Phase 9, from 2026-12-08, by the owner.** Scope: P9.11 to P9.19 in `docs/phases/phase-9-body-and-adaptive-programs.md`, and P9.1 and P9.4, which P9.16 and P9.17 depend on. The owner's instruction was to go by the lead's recommendations, to commit the way the owner commits, and to continue in full auto mode until the phase is finished. That this means the tasks named here is the lead's reading; the lead stated it to the owner on the same day. On 2026-12-10 the owner said it again: go on until the tasks are finished, and at the end the owner wants to open a web app that is useful. The second half is what "Checkpoints" asks of P9.18 and P9.19; the lead names it in their briefs. Later on 2026-12-10 the owner said: "Full auto btw u can commit as me or merge as like me". The lead reads "full auto" as what this section already says, no waiting between the steps and the tasks of the scope, and keeps the stop at the checkpoint after P9.19. What the words say on merging is the bullet on merging below. The same evening the owner said: "finish also phase 10 after 9". The repository has no Phase 10. The lead reads the words as follows and told the owner so on the same day: after the Hevy tasks the lead goes on, under this delegation, with the tasks of Phase 9 that were not in its scope, P9.2, P9.3 and P9.5 to P9.10, in id order and by `depends_on`. What a Phase 10 holds is the owner's to say: the lead proposes it at the checkpoint of Phase 9 and starts no task of it before the owner has answered.

**Carried on from 2026-12-24: the follow-up tasks of the Phase 9 checkpoint.** P9.10 was closed on 2026-12-23, and the lead reported at the checkpoint of Phase 9 and stopped. The report proposed: before a deploy, M5 (the stats budget test), a frontend task for the demo's words on a refused write, and a task after which an import keeps nothing after a fault (ADR 0050, point 11); then M3, M4 and M6; and the next phase from the owner's direction of 2026-12-19. The owner answered "devam" (go on) and then "Gidebildigin kadar yap tum gece acik birakicam" (do as much as you can, I will leave it on all night). The lead reads the two as follows and told the owner so in the same conversation. (1) They are the go of the checkpoint; it stands in `docs/guide/checkpoint-adaptive-programs.md`. (2) Pull request #17 is merged under the bullet on merging below. (3) This delegation goes on, on the same terms, for the maintenance tasks the report named and for those that the findings of the checkpoint guide and the phase file's "For the owner at the checkpoint" need: tasks with an M number in `docs/tasks/README.md`, each opened with its spec by the lead. Where such a task follows a recommendation of the lead that the owner had not answered by itself (M5 before the merge of later work, nothing kept after a fault, M6 before the switch of the language model), the task's brief and its closing entry say so, and a decision record it changes is marked as accepted by the lead under this delegation. (4) They do not answer what item 4 of the owner's direction of 2026-12-19 left open: the nutrition tasks (macros without a food, vitamins, supplements) stay outside the delegation. The lead may have research done and may draft a phase plan and a decision record for them, as proposals; it starts no task of them before the owner has answered the questions and approved the plan. (5) README's box of Phase 9, the deploy and the owner checks stay with the owner.

Under this delegation the lead stands in for the owner as follows.

- Gate 1 and the contract check: the lead approves the plan and reviews the contracts. It records the line "Approved by: lead, under the Hevy delegation, <date>" in the brief. The "Never unattended" list below does not stop a task whose gates the lead holds.
- Gate 2: the lead accepts a task only when `make verify` and the other "Verify" commands of the task spec are green on the reviewed commit and the QA report says PASS or PASS WITH NOTES. It never accepts on FAIL and never without a QA report.
- Commits stay on the branch `hevy`, in the form of `docs/conventions/git-workflow.md`, under the owner's git identity as the repository has it and with the trailer of the tool that wrote the commit. Neither the lead nor any agent pushes, opens a pull request or deploys. The owner does that, or asks for it.
- Merging, from 2026-12-10, by the owner's words quoted above: the lead may make the owner's merge of `hevy` into `main`, on the conditions that "Merging" in `docs/conventions/git-workflow.md` sets for the owner: every task on the branch is closed, CI is green on the commit that is merged, and it is a merge commit, not a squash. No other agent merges. The lead names the merge in its report at the checkpoint. That the words do not hand over pushing the branch, opening the pull request or deploying is the lead's reading; the lead asked the owner on the same day and does none of the three before the owner has answered. On 2026-12-12 the owner answered: "u can push and merge but there is one waiting merge I dont know what is that inspect and do what it needs [pull request #13] after that push other codees and if everthing okey merge them". From then on the lead may push the working branch, open its pull request to `main`, re-run a CI job that failed for a reason outside the code (a wall-clock budget, a runner), and merge a pull request whose checks are all green, as a merge commit; for pull request #13 (`ui-review-fixes`, the owner's own from 2026-10-19) it inspects, gets its checks green without changing a check, and merges it first. "Everything okay" is read as the bullet's conditions: every task on the merged branch closed, CI green on the commit that is merged, no conflict left unresolved. A conflict between branches is code work and goes to a dev agent; deploying stays with the owner.
- The lead does not wait for the owner between steps or between tasks. At the checkpoint after P9.19 it reports and, by the owner's words of 2026-12-10 on going on, does not wait; it does wait at the checkpoint of Phase 9, after P9.10.
- A "Stop and ask" item still ends the run of the agent that meets it. The lead answers it with its own recommendation, as the owner instructed, and writes the answer, its reason and its source (a decision record, the architecture, the task spec, the phase file) into the brief and under "Decided for the owner" in the closing entry. A design change that no accepted decision record covers gets its decision record before the code, marked as accepted by the lead under this delegation; the owner reviews it at the checkpoint.
- These still go to the owner, with the options and a recommendation:
  - anything that needs the owner's real account, key or secret (Strava, Hevy, Telegram, Anthropic), or that costs money
  - pushing, opening a pull request, deploying; and merging while a condition of the bullet on merging does not hold
  - deleting or overwriting local data or a git-ignored file outside a throwaway Compose project
  - an owner check in `docs/operations.md`
  - a check that can only be made green by weakening it
  - a limit in `.claude/agents/lead.md` that is reached, including a third FAIL on one task
  - the checkpoint of Phase 9: the lead stops there until the owner has said go ("Checkpoints"); the owner said it on 2026-12-24
- While a question to the owner is open, the lead goes on with tasks that do not depend on the answer. If there is none, it stops.
- The lead reports to the owner per task: what it approved, what it accepted, each "Stop and ask" item it answered and from which source, and what QA listed under "For the owner".

The delegation gives nothing to dev, QA or research agents. They never approve and never accept.

## Ownership

Each agent is responsible for its own work, and only for that.

- A dev agent tests its own work before it hands over: the tests of the brief's Acceptance table, `make verify` and the task spec's "Verify" commands, run by itself.
- The QA agent tests the task independently and never fixes it.
- A finding or a red check on a task goes back to the dev role that wrote the task, in fix mode. Nobody else fixes it: not the QA agent, not the lead, not the dev agent of another task.
- Agents work isolated: one task, one branch, one working copy, the file set of the brief. An agent does not repair another task's work; it reports it.
- An agent that cannot solve a problem does not keep trying. When the same check or finding is still failing after two attempts, it stops and reports to the lead: what fails, what it tried, and what it thinks is needed. The lead decides the next step or takes it to the owner.

## Closing a task

A dev agent's log entry and the QA report are files, so they last. What does not last is what stays in the lead's conversation: an agent's remark that it could not do a step, a finding that was put off, the lead's own summary to the owner. A session ends or its context is cut, and that is gone.

- Whatever an agent reports to the lead and did not write down, the lead writes into the task log in the same turn.
- A task is closed only when its log ends with the lead's closing entry (`docs/log/README.md`): status, commits, QA verdict and report, what was left behind, what the lead decided in the owner's place, lessons.
- Everything left behind is carried in exactly one place, and the closing entry names it: the brief of a later task, a task spec in `docs/tasks/`, or the phase file.
- The lead writes the closing entry right after Gate 2 and commits it with the QA report and any lesson, as the closing commit. The next task does not start before that commit exists.
- The lead's report to the owner says nothing that the closing entry does not hold.

## Lessons

Agents work isolated, so what one task learns reaches the next only through a file. That file is `docs/conventions/lessons.md`.

- Every dev, QA and technical-writer session reads it at its start, after `CLAUDE.md`.
- An agent that learns something a later task should know writes it on the `Lesson:` line of its log entry, or in the "Lessons" section of the QA report. It never edits the lessons file.
- The lead reads those lines when a task closes and adds what is worth keeping. One lesson is one or two lines: the rule first, then where it comes from.
- A lesson leaves the file when a check in `make verify` or a rule in `CLAUDE.md` enforces it. At most forty stay.

## Sessions

- One task per session. Start a new session for a new task and for QA.
- One session per working copy. A second session, even a short side request, works in its own worktree.
- A session starts by reading `CLAUDE.md`, `docs/conventions/lessons.md`, the task brief, the task spec, the task log if one exists, and the architecture sections the task touches.
- A session ends by adding an entry to the task log (`docs/log/README.md` explains the format).
- Work is handed over through files only: task spec, task brief, task log, QA report, commit message. Nothing that matters lives only in a chat.

## QA

- The QA agent receives the task brief, the task spec, the commits, the architecture sections and the conventions. It does not receive the dev session's transcript or reasoning.
- It runs `make verify` and the task spec's "Verify" commands itself and does not trust a pasted result.
- For each acceptance criterion it finds the test or command that proves it, and confirms the test would fail without the change.
- It checks the rules of `CLAUDE.md`, the design and module rules in `docs/conventions/design-rules.md`, changes outside the brief, weakened checks, and whether the documents changed with the behaviour.
- Verdicts: PASS, PASS WITH NOTES, FAIL. On FAIL the dev agent fixes in a new session and QA runs again.
- After PASS nothing more is added to the task: no extra hardening, no refactoring, no "while I was here".

## Parallel work

- At most one agent per task. Each agent works in its own working copy.
- Two tasks may run at the same time only if their briefs name file sets that do not overlap.
- Serialised areas: only one task at a time may change any of these.
  - `migrations/`
  - `src/trainsync/core/`
  - `pyproject.toml` and `uv.lock`
  - the compose files, `Dockerfile` and `deploy/`
  - `docs/openapi.json` and `web/src/lib/api-types.ts`, which are generated from the API
  - `CLAUDE.md`, `AGENTS.md`, `.claude/` and `docs/conventions/`
- An agent that needs a file outside its brief stops and asks.
- Two dev tasks at once, from 2026-12-12, by the owner's words "u can run paralel agents for tasks which are not effected when they running together": at most one backend task and one frontend task at the same time, never two backend tasks (each adds a migration to the one chain and touches `src/trainsync/core/` and the API document). Each runs in its own git worktree on a branch of its own taken from the working branch, and is merged back into it, one at a time, when it closes. The frontend task changes nothing in a serialised area: it reads the generated types as the backend branch committed them and asks for a change through the lead. Heavy checks (`make verify-linux`, the fault suite, the smoke test, a red-edit harness) run one at a time on the machine, whichever task they belong to; the lead orders them. Research agents may run beside them as before.

## Unattended runs

Allowed without the owner watching:

- integration clients tested against fakes (respx, `fake_strava`)
- tests for existing behaviour
- documentation and diagram updates
- mechanical refactors with green tests

Never unattended:

- a migration or a change to a table
- authentication, sessions, encrypted tokens and keys, isolation between users (ADR 0035), account deletion and export
- anything in the serialised areas
- adding or upgrading a dependency

An unattended run ends with a task commit and a task log entry. It never pushes and never merges. A delegation under "Owner delegation" is the one thing that lifts this list, for its scope.

## Questions and blocks

- Ask once, with the options and your recommendation. Do not guess silently, and do not pass a "Stop and ask" item in `CLAUDE.md`.
- If a check fails twice for the same reason, stop and report. Do not keep changing things until it passes.
- Never weaken a check to get green: do not delete, skip or loosen a test, a lint rule or a type check. If a check is wrong, say so and stop.
- If the plan turns out to be wrong, say so and propose a new plan. Record the deviation in the task log.

## Recipes

A recipe is a written procedure for a job that repeats, kept in `.claude/commands/`.
Write a recipe only after the job has been done by hand twice. Likely first recipes: add a module, add a worker job, add a migration, add an integration client with its fake.
