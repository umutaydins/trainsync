"""The Hevy HTTP client: budget, retries, circuit breaker (the only Hevy caller, ADR 0040).

The API and the worker build it with `client.build_hevy_client` (P9.12).
"""
