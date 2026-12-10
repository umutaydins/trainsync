"""The Hevy connection per user (ADR 0040): the encrypted API key, the connection's status and
sync state, and `/v1/me/hevy`; the exercise links of each user's Hevy templates, kept by the
`hevy_sync_templates` job (at connect and daily), with `HevyExerciseLinkRepository.template_for`
(for P9.17) and `.resolve` (for P9.14)."""
