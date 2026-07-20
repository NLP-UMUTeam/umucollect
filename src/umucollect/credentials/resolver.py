from __future__ import annotations

import os
from dataclasses import dataclass

from umucollect.config.schema import CredentialConfig


class CredentialError(RuntimeError):
    """Raised when a credential cannot be resolved."""


@dataclass(frozen=True)
class ResolvedCredential:
    """A credential resolved from a project declaration."""

    id: str
    provider: str
    type: str
    value: str
    env: str | None = None


class CredentialResolver:
    """Resolve project credentials from environment variables."""

    def __init__(self, credentials: list[CredentialConfig]):
        self._credentials = {credential.id: credential for credential in credentials}

    def get(self, credential_id: str) -> ResolvedCredential:
        if credential_id not in self._credentials:
            raise CredentialError(f"Unknown credential id: {credential_id!r}")

        credential = self._credentials[credential_id]

        if not credential.env:
            raise CredentialError(
                f"Credential {credential_id!r} does not define an env variable"
            )

        value = os.getenv(credential.env)

        if not value:
            raise CredentialError(
                f"Missing environment variable {credential.env!r} "
                f"for credential {credential_id!r}"
            )

        return ResolvedCredential(
            id=credential.id,
            provider=credential.provider,
            type=credential.type,
            value=value,
            env=credential.env,
        )

    def has(self, credential_id: str) -> bool:
        return credential_id in self._credentials

    def ids(self) -> list[str]:
        return list(self._credentials.keys())