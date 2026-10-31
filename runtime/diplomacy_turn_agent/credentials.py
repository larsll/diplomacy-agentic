"""Operator-managed provider API keys: Secrets Manager retrieval, bounded caching, and redaction.

Keys live only in this process's memory. They are never written to files, environment variables,
prompts, memory events, or telemetry; error messages carry fixed text and never a key value.
"""

import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from config.catalog import is_external_provider

ENABLED_PROVIDERS_ENV = "DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS"
SECRET_ARNS_ENV = "DIPLOMACY_PROVIDER_SECRET_ARNS"
DEFAULT_TTL_SECONDS = 300
REDACTED = "[REDACTED]"


class ProviderConfigurationError(RuntimeError):
    """The provider is disabled, has no secret binding, or its secret is unusable."""


class ProviderAuthenticationError(RuntimeError):
    """The provider rejected the credential, including after one forced refresh."""


@dataclass
class _CachedKey:
    api_key: str
    fetched_at: float


def _default_client() -> Any:
    return boto3.client("secretsmanager")


class ProviderCredentials:
    """Retrieves each enabled provider's API key and refreshes it after a bounded TTL."""

    def __init__(
        self,
        *,
        client_factory: Callable[[], Any] = _default_client,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._environ = environ
        self._cache: dict[str, _CachedKey] = {}
        self._lock = threading.Lock()

    def api_key(self, provider: str) -> str:
        """Return a non-stale key, fetching a fresh one when the cached value has expired."""
        secret_arn = self._secret_arn(provider)
        with self._lock:
            cached = self._cache.get(provider)
            if cached is not None and self._clock() - cached.fetched_at < self._ttl_seconds:
                return cached.api_key
            # A failed refresh must not fall back to the stale credential.
            self._cache.pop(provider, None)
            key = self._fetch(secret_arn)
            self._cache[provider] = _CachedKey(key, self._clock())
            return key

    def invalidate(self, provider: str) -> None:
        with self._lock:
            self._cache.pop(provider, None)

    def redact(self, text: str) -> str:
        """Remove any currently cached key from text before it is logged or returned."""
        with self._lock:
            keys = [cached.api_key for cached in self._cache.values()]
        for key in keys:
            text = text.replace(key, REDACTED)
        return text

    def _env(self) -> Mapping[str, str]:
        return self._environ if self._environ is not None else os.environ

    def _secret_arn(self, provider: str) -> str:
        if not is_external_provider(provider):
            raise ProviderConfigurationError(f"{provider} is not an external provider")
        enabled = {
            name.strip()
            for name in self._env().get(ENABLED_PROVIDERS_ENV, "").split(",")
            if name.strip()
        }
        if provider not in enabled:
            raise ProviderConfigurationError(f"Provider {provider} is not enabled")
        try:
            bindings = json.loads(self._env().get(SECRET_ARNS_ENV, "{}"))
        except json.JSONDecodeError:
            raise ProviderConfigurationError("Provider secret bindings are malformed") from None
        secret_arn = bindings.get(provider) if isinstance(bindings, dict) else None
        if not isinstance(secret_arn, str) or not secret_arn:
            raise ProviderConfigurationError(f"Provider {provider} has no secret binding")
        return secret_arn

    def _fetch(self, secret_arn: str) -> str:
        try:
            response = self._client_factory().get_secret_value(SecretId=secret_arn)
        except ClientError as error:
            code = str(error.response.get("Error", {}).get("Code", "Unknown"))
            raise ProviderConfigurationError(
                f"Provider secret could not be retrieved ({code})"
            ) from None
        except BotoCoreError:
            raise ProviderConfigurationError("Provider secret could not be retrieved") from None
        return _parse_secret(response.get("SecretString"))


def _parse_secret(secret_string: object) -> str:
    if not isinstance(secret_string, str) or not secret_string.strip():
        raise ProviderConfigurationError("Provider secret is empty")
    try:
        value = json.loads(secret_string)
    except json.JSONDecodeError:
        raise ProviderConfigurationError("Provider secret is not valid JSON") from None
    api_key = value.get("apiKey") if isinstance(value, dict) else None
    if not isinstance(api_key, str) or not api_key.strip():
        raise ProviderConfigurationError("Provider secret must contain a non-empty apiKey")
    return api_key


_credentials = ProviderCredentials()


def credentials() -> ProviderCredentials:
    return _credentials
