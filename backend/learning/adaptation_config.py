"""Tunable numbers and the style catalogue for adaptive learning (Phase 2.3).

Every threshold of the adaptation, recommendation and evaluation engines lives
here. Mastery thresholds (minimum evidence, pass score, levels) are reused from
learning/mastery_config.py.
"""

from datetime import timedelta

from learning import mastery_config as mcfg

# --------------------------------------------------------------- styles
# group "depth": at most one of them per topic (they contradict each other).
STYLES = {
    "simpler": {
        "label": "Simple language", "group": "depth",
        "prompt": "Use plain, everyday language. Define every technical term the first time "
                  "it appears and keep sentences short.",
    },
    "detailed": {
        "label": "Detailed explanation", "group": "depth",
        "prompt": "Give a thorough, technically complete explanation. Include the underlying "
                  "mechanism, edge cases and precise terminology.",
    },
    "advanced": {
        "label": "Advanced / challenge", "group": "depth",
        "prompt": "Assume the student already knows the basics. Go beyond them: connect ideas, "
                  "discuss trade-offs and finish with one challenging question.",
    },
    "step_by_step": {
        "label": "Step-by-step", "group": None,
        "prompt": "Break the explanation into numbered steps. Each step does one thing and "
                  "builds on the previous step.",
    },
    "examples": {
        "label": "Practical examples", "group": None,
        "prompt": "Teach mainly through concrete, practical examples. Walk through at least "
                  "one worked example.",
    },
    "analogy": {
        "label": "Real-world analogies", "group": None,
        "prompt": "Use a real-world analogy to build intuition, and say where the analogy "
                  "stops being accurate.",
    },
    "structured": {
        "label": "Structured / visual", "group": None,
        "prompt": "Organise the answer with short headings, bullet lists or a small table. "
                  "Where it helps, sketch a simple text diagram (images are not available).",
    },
    "revision": {
        "label": "Revision-oriented", "group": None,
        "prompt": "Write it as a revision aid: a short recap of the key points, the most "
                  "common mistakes, and a quick way to remember each key idea.",
    },
    "practice": {
        "label": "Extra practice questions", "group": None,
        "prompt": "End with 2-3 short practice questions on this topic, without their answers.",
    },
}
MAX_STYLES_PER_TOPIC = 4

# ------------------------------------------------- when to suggest a change
# Repeated difficulty: needs this many distinct scored items, and this many
# separate study occasions that each failed, INCLUDING the most recent one.
# One wrong answer, or one bad sitting, is never enough.
MIN_ITEMS = mcfg.MIN_ITEMS
MIN_FAILING_OCCASIONS = 2
DIFFICULTY_ACCURACY = 0.5          # first-answer accuracy must be below this
# With a computed mastery, it must also be below this (else the engine disagrees).
DIFFICULTY_MASTERY_BELOW = 60
# Easy questions failing too means the fundamentals are shaky (offer simpler
# language); easy fine but harder failing means the reasoning needs support.
MIN_EASY_ITEMS = 2
EASY_FOUNDATION_ACCURACY = 0.5

# Retention decay / inconsistency need a computed mastery (their dimensions).
GOOD_ACCURACY = 60                 # accuracy dimension at or above this = "learned it"
LOW_RETENTION = 50
LOW_CONSISTENCY = 50

# Ready for advanced work.
ADVANCED_MASTERY = 80
ADVANCED_CONFIDENCE = ("medium", "high")

# After the student decides on a topic, do not suggest again for this long.
COOLDOWN = timedelta(days=14)

# ------------------------------------------------------- recommendations
# Days without activity before a topic is due for spaced revision, by level.
SPACED_INTERVAL_DAYS = {"mastered": 14, "proficient": 7}
NEEDS_REVISION_URGENT_BELOW = 40

# ------------------------------------------------------------ evaluation
# Evidence only counts as "after" the change when it comes at least this long
# after the decision (no same-sitting answers) and is about NEW items.
EVAL_MIN_GAP = mcfg.MIN_RETENTION_GAP
EVAL_MIN_POST_ITEMS = 4
EVAL_MIN_POST_OCCASIONS = 2
EVAL_ACCURACY_DELTA = 10.0         # percentage points
# An approach is called "appears helpful" only with this many evaluated cases.
EFFECTIVENESS_MIN_EVALUATED = 3
EFFECTIVENESS_HELPFUL_SHARE = 0.6
EFFECTIVENESS_MAX_DECLINED_SHARE = 0.2

CAUSAL_CAVEAT = (
    "This compares performance before and after the change. Other things (more study "
    "time, easier questions, revision) are not controlled for, so it shows an association, "
    "not proof that the teaching approach caused the change."
)
