"""The Hevy HTTP client: budget, retries, circuit breaker (the only Hevy caller, ADR 0040).

Nothing calls it before P9.12; `client.build_hevy_client` is what the entrypoints will call.
"""
