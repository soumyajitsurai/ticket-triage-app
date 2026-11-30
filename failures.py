"""Decide when a service blip may be tried once more.

These rules do not call a model. A summary names the ticket and the kind of
failure. It never includes the ticket text or the exception message.
"""

import config


_SAFE_LABELS = {
    "rate_limit": "rate limit",
    "timeout": "timed out",
    "connection": "connection failed",
    "unavailable": "service unavailable",
}

# Status codes that mean "try once more," not "the request was rejected."
_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def failure_kind(error):
    """Return a short failure kind, or None when the error should not be retried."""
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(error, "status", None)
    name = type(error).__name__.lower()
    if status == 429 or "ratelimit" in name:
        return "rate_limit"
    if status in {408, 504} or "timeout" in name:
        return "timeout"
    if "connection" in name:
        return "connection"
    if status in _TRANSIENT_STATUS or "unavailable" in name:
        return "unavailable"
    return None


def extra_attempts(sdk_retries):
    """How many extra tries this app may add.

    When the SDK already retries, adding another try would stack. Zero SDK
    retries leaves room for one extra attempt.
    """
    if isinstance(sdk_retries, bool) or not isinstance(sdk_retries, int) or sdk_retries < 0:
        return 0
    if sdk_retries > 0:
        return 0
    return config.MAX_TRANSIENT_RETRIES


def wait_seconds(error):
    """Honor a rate-limit delay, and never wait longer than the configured cap."""
    delay_ms = getattr(error, "retry_after_ms", None)
    if isinstance(delay_ms, bool) or not isinstance(delay_ms, (int, float)):
        return 0
    if delay_ms <= 0:
        return 0
    return min(delay_ms / 1000, config.RATE_LIMIT_WAIT_SECONDS)


def safe_summary(ticket_id, kind):
    """A line that is safe to print."""
    label = _SAFE_LABELS.get(kind, _SAFE_LABELS["unavailable"])
    return f"{ticket_id}: {label}"


def call_with_retry(operation, sdk_retries, sleep):
    """Run operation. A transient error may be tried once more.

    The returned kind is a safe label. The exception object is not returned.
    """
    attempts = 1 + extra_attempts(sdk_retries)
    kind = "unavailable"
    for attempt in range(attempts):
        try:
            return operation(), None
        except Exception as error:
            kind = failure_kind(error) or "unavailable"
            if failure_kind(error) is None or attempt + 1 >= attempts:
                return None, kind
            sleep(wait_seconds(error))
    return None, kind


def trace_records(ticket_id, route, stages, tool_names, status):
    """Allowlisted trace rows. Ticket text and model payloads are not accepted."""
    rows = []
    for stage in stages:
        name = stage.get("stage")
        if name not in {"mask", "route", "agent", "check"}:
            continue
        rows.append(
            {
                "ticket_id": ticket_id,
                "route": route,
                "stage": name,
                "duration_ms": stage.get("duration_ms"),
                "status": status,
            }
        )
    for name in tool_names or []:
        rows.append(
            {
                "ticket_id": ticket_id,
                "route": route,
                "stage": "tool",
                "role": name,
                "status": status,
            }
        )
    return rows
