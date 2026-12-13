# Task <ID>: <title>

Status: draft | approved | in progress | in review | done

## Goal

One or two sentences: what exists when this task is done.

## Task spec

The file in `docs/tasks/` that holds the scope, the acceptance criteria and the "Verify" commands of this task. The brief names it and does not copy it. Where the brief and the spec disagree, stop and ask.

## Shown in

The screen of the web app or the bot command that shows this work, or the task that adds it. Write "nothing to show" only for
plumbing, and name the checkpoint at which it becomes visible (`docs/conventions/agent-workflow.md`, "Checkpoints").

## Design references

Sections of `docs/architecture.md`, diagrams in `docs/diagrams.md`, decision records and research sections this task must follow. Write "none" if nothing applies.

## In scope

Files and folders this task may add or change.

## Out of scope

What this task must not touch, even if it looks related.

## Contracts

Migrations, API changes (`docs/openapi.json`) and settings this task adds or changes. Write "none" if there are none.
These are reviewed by the owner before the rest of the code is written.

## Acceptance

One row per acceptance criterion of the task spec.

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
|  |  |

## Parallel safety

Does this task touch a serialised area (`docs/conventions/agent-workflow.md`, "Parallel work")? yes or no.
If yes, no other open task may touch the same area.

## Risks and open questions

Risk level: low | medium | high. High means the task touches anything on the "Never unattended" list in `docs/conventions/agent-workflow.md`.

## Plan

Filled in by the dev agent: steps, files, tests, order.

Approved by: <owner>, <date>
