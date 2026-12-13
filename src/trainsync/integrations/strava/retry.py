"""Retry policy of the Strava client: the shared one (`integrations/resilience/retry.py`)."""

from trainsync.integrations.resilience.retry import RetryPolicy, is_retryable

__all__ = ["RetryPolicy", "is_retryable"]
