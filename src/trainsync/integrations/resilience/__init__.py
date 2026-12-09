"""The retry policy and the circuit breaker shared by the outbound clients (ADR 0005, ADR 0040).

Each provider keeps its own errors, its own breaker instance and its own Redis key prefix: the
Strava side is in `integrations/strava/`, the Hevy side in `integrations/hevy/`.
"""
