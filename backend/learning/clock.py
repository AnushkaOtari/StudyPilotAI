"""The one place that knows the current time, so tests can fix it.

The mastery engine itself never reads the clock. Only things that are about
"now" (windows like "last 30 days", revision intervals, cooldowns) call this.
Times are naive UTC, like every created_at column.
"""
from datetime import datetime, timezone


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)
