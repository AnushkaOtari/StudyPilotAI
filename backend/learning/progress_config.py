"""Tunable numbers for progress history and analytics (Phase 2.3).

The mastery formula, weights and minimum-evidence rules stay in
learning/mastery_config.py and are reused, not copied.
"""

# --------------------------------------------------------------- periods
PERIODS = {"7d": 7, "30d": 30, "90d": 90, "all": None}
DEFAULT_PERIOD = "30d"

# Bucket sizes for history / activity timelines. "month" is 30 days.
GRANULARITY_DAYS = {"day": 1, "week": 7, "month": 30}
MAX_HISTORY_POINTS = 60

# ---------------------------------------------------------------- trends
# Mastery points (0-100) a topic must move between the start of the period and
# now to count as improving / declining. Smaller moves are "stagnating".
MASTERY_TREND_DELTA = 5.0
# When mastery cannot be computed at both ends, trends fall back to the
# first-answer accuracy of items answered in the period vs before it. That
# signal is noisier, so the threshold is larger.
ACCURACY_TREND_DELTA = 10.0

# Recent performance: first-answer accuracy of items first answered within this
# many days. Shown next to (never instead of) long-term mastery.
RECENT_WINDOW_DAYS = 14

# --------------------------------------------------------------- overall
# The overall figure is only reported when at least this share of the topics
# with evidence has a mastery score. Otherwise it is "partial", and no overall
# percentage is given (one assessed topic must not stand for the whole course).
MIN_COVERAGE_FOR_OVERALL = 0.5

# ------------------------------------------------------------ lists / limits
ATTENTION_MASTERY_BELOW = 60      # a computed mastery below this needs attention
LIST_LIMIT = 10
