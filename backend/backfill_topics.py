"""Give every topic label already stored in learning_evidence a stable topic id.

    python backfill_topics.py

Safe to run any number of times: it only adds missing rows to the `topics`
table and never changes or deletes learning evidence. (The mastery endpoints do
the same registration on demand, so running this is optional.)
"""

from auth.database import get_engine, get_session_local
from learning.topic_service import backfill_topics

if __name__ == "__main__":
    get_engine()  # makes sure the tables exist
    db = get_session_local()()
    try:
        print(backfill_topics(db))
    finally:
        db.close()
