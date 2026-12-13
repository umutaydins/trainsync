"""The Hevy webhook's secret (P9.15, ADR 0040, "Webhook"): made by trainsync, shown once as the
`Authorization` value to paste at Hevy, and found again by its SHA-256 only.

The secret is 32 random bytes, URL-safe (`new_token`, as a session token's). Only its SHA-256 is
stored, in `hevy_api_keys.webhook_secret_hash`, and a delivery finds its user by that unique hash:
the secret itself is never compared, so no comparison can give it away by its timing.
"""

from trainsync.core.security import new_token, token_hash

# The path Hevy is told to call; the public base comes from `PUBLIC_API_BASE_URL`.
WEBHOOK_PATH = "/webhooks/hevy"
# Hevy is told to send `Authorization: Bearer <secret>`.
SCHEME = "Bearer"
# Longer than any value handed out here (`Bearer ` and 43 characters); a longer one is no secret.
PRESENTED_MAX_LENGTH = 256


def new_secret() -> str:
    return new_token()


def header_value(secret: str) -> str:
    """What to paste into Hevy's webhook form as the `Authorization` header."""
    return f"{SCHEME} {secret}"


def secret_hash(secret: str) -> bytes:
    """The SHA-256 that is stored and looked up; never the secret."""
    return token_hash(secret)


def presented_secret(header: str | None) -> str | None:
    """The secret in a presented `Authorization` value: white space around it and one leading
    `Bearer` scheme (any case) taken off, so a pasted `Bearer <secret>`, a bare secret and a value
    that Hevy prefixes itself all work. `None` when nothing is left, or when what is left is not
    1 to 256 visible ASCII characters (another scheme, such as `Basic …`, among them)."""
    if header is None:
        return None
    parts = header.split(maxsplit=1)
    if parts and parts[0].lower() == SCHEME.lower():
        value = parts[1].strip() if len(parts) > 1 else ""
    else:
        value = header.strip()
    if not 0 < len(value) <= PRESENTED_MAX_LENGTH or not all("!" <= c <= "~" for c in value):
        return None
    return value
