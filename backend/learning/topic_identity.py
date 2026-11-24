"""What counts as "the same topic". Pure functions, no database.

A topic label is turned into a normalized key by formatting rules ONLY. There is
no fuzzy matching, no stemming, no stop-word removal and no AI: two labels get
the same key only if they differ in nothing but the things listed here.

    1. Unicode NFKC        full-width letters, ligatures (ﬁ), non-breaking
                           spaces and "e + combining accent" vs "é" all agree
    2. invisible characters  zero-width spaces/joiners, soft hyphens and other
                           "format" characters are dropped; control characters
                           become spaces
    3. dashes and quotes   en/em/minus dashes -> "-", curly quotes -> straight
    4. case                casefold
    5. whitespace          runs collapse to one space, ends are trimmed
    6. " & "               -> " and "
    7. ends                surrounding quotes and trailing . , ; : ! ? are
                           dropped ("Cell Biology." == "Cell Biology")

Everything else is kept, so meaningful punctuation survives (C++, C#, .NET,
TCP/IP, Node.js, "Python (programming)") and no word is ever removed:
"Cell Biology", "Cell Structure", "Introduction to Cell Biology" and
"Advanced Cell Biology" are four different topics.
"""

import re
import unicodedata
from typing import NamedTuple, Optional

MAX_KEY_LENGTH = 512

_DASHES = {ord(c): "-" for c in "‐‑‒–—―−"}
_QUOTES = {
    **{ord(c): "'" for c in "‘’‚‛′´"},
    **{ord(c): '"' for c in "“”„‟"},
}


def normalize_topic_key(label) -> Optional[str]:
    """The key two safely-equivalent labels share, or None when the label has
    nothing usable in it (empty, or no letters or digits at all)."""
    if not isinstance(label, str):
        return None

    s = unicodedata.normalize("NFKC", label)
    s = "".join(
        " " if unicodedata.category(ch) == "Cc" else ch
        for ch in s
        if unicodedata.category(ch) != "Cf"
    )
    s = s.translate(_DASHES).translate(_QUOTES).casefold()
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r" & ", " and ", s)

    previous = None
    while previous != s:                 # ends: quotes first, then sentence punctuation
        previous = s
        s = s.strip(" \"'").rstrip(".,;:!? ")

    if not any(ch.isalnum() for ch in s):
        return None
    return s[:MAX_KEY_LENGTH]


class TopicRef(NamedTuple):
    """A resolved topic. `id` and `label` are None for a topic that has no
    stored identity (yet): it is still grouped correctly, by key."""

    id: Optional[str]
    key: str
    label: Optional[str]


class PlainResolver:
    """Resolution without any stored identity: the normalized key alone.
    What the mastery engine uses when it is given no database."""

    def resolve(self, label) -> Optional[TopicRef]:
        key = normalize_topic_key(label)
        return None if key is None else TopicRef(None, key, None)
