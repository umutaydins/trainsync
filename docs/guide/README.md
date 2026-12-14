# Guide

What the technical writer leaves at every checkpoint (`docs/conventions/agent-workflow.md`, "Checkpoints"):

- `code-tour.md`: the standing tour of the code base, always describing the code as it is now. It does not exist
  yet; the first checkpoint creates it.
- `checkpoint-<name>.md`: one guide per checkpoint, from `docs/templates/checkpoint-guide.md`.

`docs/architecture.md` and `docs/diagrams.md` stay the description of the design. The guide says where the design
is in the code, and links to them instead of repeating them.

| Checkpoint | File | Commit described | Owner's go |
| --- | --- | --- | --- |
| Hevy: the Hevy part of Phase 9 (P9.11 to P9.19) | [checkpoint-hevy.md](checkpoint-hevy.md) | `3f54acf` | waiting |
