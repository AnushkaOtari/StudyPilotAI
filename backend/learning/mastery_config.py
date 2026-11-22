"""Every tunable number of the mastery calculation lives in this one file.

Nothing else in the code base hardcodes a weight, a threshold or a level.
Change a value here and the service, the API's `requirements` block and the
explanations all follow.
"""

from datetime import timedelta

# ------------------------------------------------------------------ weights
# How much each dimension contributes to the mastery score. Must add up to 1.
WEIGHTS = {"accuracy": 0.50, "consistency": 0.25, "retention": 0.25}

# --------------------------------------------------------------- mastery levels
# (level, lowest score of that level), checked from the top. Scores are 0-100
# and are rounded to one decimal BEFORE the level is chosen, so the level always
# agrees with the number the student sees.
LEVELS = (
    ("mastered", 80),
    ("proficient", 60),
    ("developing", 40),
    ("beginner", 0),
)

# ----------------------------------------------------------------- accuracy
# Evidence types that can be scored, and how much each type counts inside
# accuracy. A quiz answer is checked by the server; a flashcard rating or an
# understanding check is the student's own opinion of themselves, so it counts
# less. Weights are per TYPE (the mean of each type is weighted), not per row,
# so a flood of self-ratings can never outweigh verified quiz answers.
# Types that are not listed here (difficulty signals) never affect mastery.
TYPE_WEIGHTS = {
    "quiz_answer": 0.6,
    "flashcard_recall": 0.2,
    "understanding_check": 0.2,
}

# ------------------------------------------------------- minimum evidence
# A topic gets a mastery score only when ALL of these hold. Below them the
# result is `insufficient_data`.
MIN_ITEMS = 4            # distinct scored questions/cards/checks on the topic
MIN_OCCASIONS = 3        # separate study occasions (consistency)
MIN_DELAYED_ITEMS = 2    # items answered long after first study (retention)

# Observations less than this far apart belong to the same study occasion:
# answering many questions, retrying, or several short sessions in a row is
# ONE occasion, not several independent pieces of evidence.
OCCASION_GAP = timedelta(minutes=30)

# Retention only looks at work done at least this long after the student first
# studied the topic (measured from the end of that first occasion).
MIN_RETENTION_GAP = timedelta(hours=24)

# An occasion "shows understanding" when its score reaches this (0-1).
PASS_SCORE = 0.6

# ------------------------------------------------------------- confidence
# How trustworthy a computed score is. A topic that only just meets the
# minimums is "low"; it needs more evidence to be "medium" or "high".
CONFIDENCE = (
    ("high", {"items": 10, "occasions": 5, "delayed_items": 5}),
    ("medium", {"items": 6, "occasions": 4, "delayed_items": 3}),
)

assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "mastery WEIGHTS must add up to 1"
assert abs(sum(TYPE_WEIGHTS.values()) - 1.0) < 1e-9, "TYPE_WEIGHTS must add up to 1"
