"""Execution policies shared by the engine and client adapters."""

import math
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CrawlLimits:
    """Optional per-run limits. Domain names are matched exactly."""

    max_requests: int | None = None
    max_results: int | None = None
    max_duration: float | None = None
    max_pending: int | None = None
    max_response_bytes: int | None = None
    allowed_domains: frozenset[str] | None = None

    def __post_init__(self) -> None:
        for name in ('max_requests', 'max_results', 'max_pending', 'max_response_bytes'):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError(f'{name} must be a positive integer')
        seconds = self.max_duration
        if seconds is not None and (
            type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0
        ):
            raise ValueError('max_duration must be a positive finite number')
        if self.allowed_domains is not None:
            if isinstance(self.allowed_domains, str):
                raise ValueError('allowed_domains requires a collection of host names')
            hosts = frozenset(h.lower().rstrip('.') for h in self.allowed_domains)
            if not hosts or any(not h or '/' in h for h in hosts):
                raise ValueError('allowed_domains requires nonempty host names')
            object.__setattr__(self, 'allowed_domains', hosts)

    def allows(self, url: str) -> bool:
        """Return whether a URL falls within the configured host list."""
        if self.allowed_domains is None:
            return True
        parts = urlsplit(url)
        return parts.scheme in ('http', 'https') and (
            (parts.hostname or '').lower().rstrip('.') in self.allowed_domains
        )


@dataclass
class RunStats:
    """Counters for the current or most recent execution."""

    requests: int = 0
    responses: int = 0
    results: int = 0
    errors: int = 0
    skipped_domains: int = 0
    peak_pending: int = 0
    elapsed: float = 0
    stop_reason: str | None = None


class ResponseTooLarge(ValueError):
    """A response exceeded the configured byte limit."""
