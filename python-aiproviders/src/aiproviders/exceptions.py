"""Errors raised by AI providers."""

from __future__ import annotations

from typing import Any

_TOKEN_STATUS_CODES = {401, 402, 403, 429}
_TOKEN_ERROR_NAMES = {
    "authenticationerror",
    "permissiondeniederror",
    "ratelimiterror",
}
_TOKEN_ERROR_CODES = {
    "accessdeniedexception",
    "expiredtokenexception",
    "insufficient_quota",
    "invalid_api_key",
    "throttlingexception",
    "unrecognizedclientexception",
}
_TOKEN_MARKERS = (
    "insufficient_quota",
    "insufficient quota",
    "exceeded your current quota",
    "rate_limit",
    "rate limit",
    "too many requests",
    "quota exceeded",
    "billing",
    "credit balance",
    "invalid api key",
    "incorrect api key",
    "invalid_api_key",
    "authentication",
    "unauthorized",
    "no token",
    "missing api_key",
    "missing api_secret_key",
    "http 401",
    "http 402",
    "http 403",
    "http 429",
)
_RESPONSE_META_KEYS = {"usage", "format", "confidence"}


class InvalidRequestError(ValueError):
    """The caller sent an invalid instruction, format, or parameter."""


class NoTokenError(RuntimeError):
    """The provider cannot answer: missing credentials, exhausted quota, or empty completion."""


class AuthenticationError(NoTokenError):
    """The provider rejected the credentials."""


class QuotaError(NoTokenError):
    """The provider quota is exhausted."""


class RateLimitError(NoTokenError):
    """The provider asked the caller to slow down."""


class ProviderUnavailableError(NoTokenError):
    """The provider is temporarily unreachable."""


class ProviderTimeoutError(TimeoutError):
    """The provider did not answer before the deadline."""


class StructuredOutputError(ValueError):
    """The model output cannot be accepted as a structured response."""

    def __init__(self, message: str, *, usage: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.usage = usage


class StructuredParseError(StructuredOutputError):
    """The model output is not valid JSON."""


class InvalidStructuredResponseError(StructuredOutputError):
    """The JSON output does not match the expected schema."""


class PolicyDeniedError(ValueError):
    """The active policy refused this provider, model, tool, or action."""


class UnsupportedCapabilityError(ValueError):
    """No allowed model can satisfy the required capabilities."""


class BudgetExceededError(RuntimeError):
    """The run cannot continue without exceeding a configured budget."""


class AllCandidatesFailedError(NoTokenError):
    """Every allowed provider failed for this call."""


_NON_RECOVERABLE_ERRORS = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    AssertionError,
    NameError,
)


def is_recoverable_fallback_error(exc: BaseException) -> bool:
    """Return whether fallback may try another provider after *exc*."""
    if isinstance(
        exc, (BudgetExceededError, UnsupportedCapabilityError, PolicyDeniedError)
    ):
        return False
    if isinstance(
        exc, (NoTokenError, StructuredOutputError, TimeoutError, ConnectionError)
    ):
        return True
    if isinstance(exc, _NON_RECOVERABLE_ERRORS):
        return False
    name = type(exc).__name__.lower()
    if "timeout" in name or "connection" in name:
        return True
    return no_token_error_from(exc) is not None


def no_token_error_from(
    exc: BaseException, *, provider: str = ""
) -> NoTokenError | None:
    """Return a NoTokenError when *exc* means this provider has no usable token."""
    if isinstance(exc, NoTokenError):
        return exc
    if not _looks_like_no_token(exc):
        return None
    label = provider or "provider"
    return NoTokenError(f"{label}: {exc}")


def has_usable_llm_response(response: Any, *, intent: str = "") -> bool:
    """Return whether an LLM payload contains an actual answer."""
    if not isinstance(response, dict):
        return bool(response)
    if response.get("error"):
        return False
    if intent == "skill_selector":
        return _usable_skill_selector_response(response)
    for key, value in response.items():
        if key in _RESPONSE_META_KEYS:
            continue
        if value not in (None, "", [], {}):
            return True
    return False


def _usable_skill_selector_response(response: dict[str, Any]) -> bool:
    if "skill_slug" not in response or "confidence" not in response:
        return False
    slug = response.get("skill_slug")
    version = response.get("skill_version")
    if slug in (None, "") and version in (None, ""):
        return True
    return bool(slug) and version not in (None, "")


def _looks_like_no_token(exc: BaseException) -> bool:
    status = _status_code(exc)
    if status in _TOKEN_STATUS_CODES:
        return True
    name = type(exc).__name__.replace("_", "").lower()
    if name in _TOKEN_ERROR_NAMES:
        return True
    code = _error_code(exc)
    if code in _TOKEN_ERROR_CODES:
        return True
    text = str(exc).lower()
    return any(marker in text for marker in _TOKEN_MARKERS)


def _status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "status", "code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


def _error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error") or response.get("error") or {}
        if isinstance(error, dict):
            return str(error.get("Code") or error.get("code") or "").lower()
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error") if isinstance(body.get("error"), dict) else body
        if isinstance(error, dict):
            return str(error.get("code") or error.get("type") or "").lower()
    return str(getattr(exc, "code", "") or "").lower()
