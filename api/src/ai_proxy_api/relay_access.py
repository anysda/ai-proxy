"""Keep the relay's key authenticator registered when no client tokens exist."""

import hmac


def empty_provider_key(management_secret: str) -> str:
    """Derive a stable, unissued client key without reusing a management credential."""
    return hmac.digest(management_secret.strip().encode(), b"ai-proxy/empty-provider/v1", "sha256").hex()
