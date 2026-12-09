"""Outbound clients only (Strava, Hevy, Telegram, Anthropic, Open Food Facts) and the retry and
circuit breaker they share (`resilience`): no business logic, never imports `trainsync.modules` or
`trainsync.entrypoints`."""
