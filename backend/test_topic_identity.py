"""Phase 2.2: topic identification and normalization.

Real code under test: learning/{topic_identity,topic_service}.py, the topics /
topic_aliases tables, the evidence hook in learning/service.py, the identity-aware
mastery engine and routes/{mastery,topics}.py. Evidence rows are inserted
directly with chosen timestamps; a few tests go through the real endpoints.

    python -m pytest test_topic_identity.py -v
"""

import os
import sqlite3
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from learning_test_support import make_env, mcq  # noqa: E402

T0 = datetime(2026, 1, 1, 9, 0, 0)
GOOD = [(0, "q1", 1), (0.1, "q2", 1), (0.2, "q3", 0), (0.3, "q4", 1),
        (48, "q5", 1), (48.1, "q6", 1), (120, "q7", 1), (120.1, "q8", 0)]   # mastery 72.9


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


# ------------------------------------------------------------------ helpers

def add(env, label, hours, item, score, user_id=1, chat="c1", document=None, etype="quiz_answer"):
    """Evidence written straight into the table, as Phase 1 wrote it: no topic row."""
    from learning.models import LearningEvidence

    db = env.Session()
    db.add(LearningEvidence(
        user_id=user_id, chat_id=chat, document=document, source="quiz", evidence_type=etype,
        session_id=f"s-{item}-{hours}", item_key=item, topic=label,
        outcome={1: "correct", 0: "incorrect"}.get(score, "skipped"), score=score,
        created_at=T0 + timedelta(hours=hours),
    ))
    db.commit()
    db.close()


def add_good(env, label="Cell Biology", prefix="", **kw):
    for h, i, s in GOOD:
        add(env, label, h, prefix + i, s, **kw)


def get(env, path="/learning/mastery", user_id=1, **params):
    env.login(user_id)
    return env.client.get(path, params=params)


def topics_in_db(env, user_id=None):
    from learning.models import Topic

    db = env.Session()
    q = db.query(Topic)
    if user_id is not None:
        q = q.filter_by(user_id=user_id)
    out = q.order_by(Topic.normalized_key).all()
    db.close()
    return out


def evidence_snapshot(env):
    return [
        (r.id, r.user_id, r.chat_id, r.document, r.topic, r.item_key, r.score, r.outcome, r.created_at)
        for r in env.rows()
    ]


def key(label):
    from learning.topic_identity import normalize_topic_key

    return normalize_topic_key(label)


# ============================================================ normalization

@pytest.mark.parametrize("label", [
    "Cell Biology", "cell biology", "CELL BIOLOGY", "cElL bIoLoGy",              # 1 case
    " Cell Biology ", "\tCell Biology\n", "  Cell Biology",                       # 2 ends
    "Cell    Biology", "Cell \t Biology", "Cell Biology", "Cell　Biology",  # 3 inner spaces
    "Ｃｅｌｌ Ｂｉｏｌｏｇｙ", "Ce​ll Biology", "Cell­Biology".replace("­", " "),  # 4 unicode
    "Cell Biology.", "Cell Biology:", '"Cell Biology"', "'Cell Biology'", "Cell Biology ;",  # 5 decoration
])
def test_safely_equivalent_labels_share_one_key(label):
    assert key(label) == "cell biology"


@pytest.mark.parametrize("a, b", [
    ("Café Culture", "Café Culture"),            # precomposed vs combining accent
    ("Straße", "STRASSE"),                              # casefold
    ("ﬁnance", "finance"),                              # ligature
    ("Cell – Biology", "Cell - Biology"),               # en dash
    ("Cell — Biology", "cell - biology"),               # em dash
    ("Don’t Panic", "Don't Panic"),                     # curly apostrophe
    ("“Cell” Biology", '"cell" biology'),          # curly quotes inside
    ("Research & Development", "research and development"),
    ("H₂O", "H2O"),                                     # subscript (NFKC)
])
def test_unicode_and_punctuation_variants_agree(a, b):
    assert key(a) == key(b) and key(a) is not None


@pytest.mark.parametrize("a, b", [
    ("C++", "C"), ("C#", "C"), (".NET", "NET"), ("Node.js", "Nodejs"), ("TCP/IP", "TCP IP"),
    ("Python (programming)", "Python"), ("Q&A", "Q and A"), ("state-of-the-art", "state of the art"),
    ("Cell Biology", "Cell Biologies"),                      # no stemming
])
def test_meaningful_punctuation_is_kept(a, b):
    assert key(a) != key(b)


def test_meaningful_words_and_qualifiers_are_never_dropped():
    labels = ["Cell Biology", "Cell Structure", "Cell Division", "Introduction to Cell Biology",
              "Advanced Cell Biology", "Cell Biology Basics", "Cell"]

    assert len({key(x) for x in labels}) == len(labels)


@pytest.mark.parametrize("a, b", [
    ("Cell Biology", "Cell Structure"),
    ("Database Normalization", "Database Design"),
    ("Operating System", "Operating System Scheduling"),
    ("Machine Learning", "Deep Learning"),
    ("Photosynthesis", "Respiration"),
])
def test_related_topics_are_never_merged(a, b):
    assert key(a) != key(b)


@pytest.mark.parametrize("label", ["", "   ", "---", "?!", "...", "​", "​ ‍", None, 5, ["x"]])
def test_labels_with_nothing_usable_have_no_key(label):
    assert key(label) is None


def test_a_label_is_cut_to_a_safe_length():
    assert len(key("x" * 5000)) == 512


def test_normalization_is_idempotent():
    for label in ["  Cell — Biology. ", "ＦＵＬＬ Ｗｉｄｔｈ", "Q&A", "C++"]:
        assert key(key(label)) == key(label)


# ======================================================= stable identity

def test_the_same_topic_resolves_to_the_same_identity(env):
    from learning import topic_service

    db = env.Session()
    ids = {
        topic_service.get_or_create_topic(db, user_id=1, label=label).id
        for label in ["Cell Biology", "cell biology", " CELL  BIOLOGY ", "Cell Biology."]
    }
    db.commit()

    assert len(ids) == 1 and len(topics_in_db(env, 1)) == 1
    db.close()


def test_the_identity_survives_a_restart(env, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from learning import topic_service

    db = env.Session()
    first = topic_service.get_or_create_topic(db, user_id=1, label="Cell Biology").id
    db.commit()
    db.close()

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")           # a fresh connection to the same file
    again = sessionmaker(bind=engine)()
    second = topic_service.get_or_create_topic(again, user_id=1, label="cell biology")
    again.commit()

    assert second.id == first and len(topics_in_db(env, 1)) == 1
    again.close()
    engine.dispose()


def test_generating_and_submitting_quizzes_does_not_mint_new_identities(env):
    env.pdf("c1")
    for attempt in range(5):
        env.submit([mcq(f"Q{attempt}", topic="Cell Biology")], attempt=f"a{attempt}")
        env.submit([mcq(f"R{attempt}", topic="cell biology ")], attempt=f"b{attempt}")

    assert [t.canonical_label for t in topics_in_db(env, 1)] == ["Cell Biology"]


def test_a_new_topic_gets_its_identity_when_its_first_evidence_is_recorded(env):
    env.pdf("c1")
    assert topics_in_db(env) == []

    env.submit([mcq("Q1", topic="Cell Biology"), mcq("Q2", topic="Genetics"), mcq("Q3", topic="General")])

    assert sorted(t.canonical_label for t in topics_in_db(env, 1)) == ["Cell Biology", "Genetics"]   # "General" is no topic


def test_flashcards_and_understanding_checks_register_topics_too(env):
    env.pdf("c1")
    env.login(1)
    env.client.post("/learning/flashcards/review", json={
        "chat_id": "c1", "session_id": "s1", "reviews": [{"question": "Card?", "recall": "forgot", "topic": "Respiration"}]})
    env.client.post("/learning/understanding-check", json={
        "chat_id": "c1", "check_id": "k1", "result": "understood", "topic": "Photosynthesis"})

    assert [t.canonical_label for t in topics_in_db(env, 1)] == ["Photosynthesis", "Respiration"]


def test_the_database_allows_one_identity_per_user_and_key(env):
    from sqlalchemy.exc import IntegrityError

    from learning.models import Topic

    db = env.Session()
    db.add(Topic(id="a" * 32, user_id=1, normalized_key="cell biology", canonical_label="Cell Biology"))
    db.commit()
    db.add(Topic(id="b" * 32, user_id=1, normalized_key="cell biology", canonical_label="cell biology"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.add(Topic(id="c" * 32, user_id=2, normalized_key="cell biology", canonical_label="Cell Biology"))
    db.commit()                                   # another user may have the same key
    db.close()


def test_two_requests_registering_the_same_new_topic_end_up_with_one_identity(env):
    from learning import topic_service

    db = env.Session()
    topic_service.get_or_create_topic(db, user_id=1, label="Cell Biology")
    db.commit()
    other = env.Session()
    real_execute, calls = other.execute, {"n": 0}

    class Nothing:
        def scalar_one_or_none(self):
            return None

    def blind_first_lookup(*a, **k):
        calls["n"] += 1
        return Nothing() if calls["n"] == 1 else real_execute(*a, **k)

    other.execute = blind_first_lookup
    topic = topic_service.get_or_create_topic(other, user_id=1, label="CELL BIOLOGY")

    assert topic.canonical_label == "Cell Biology" and len(topics_in_db(env, 1)) == 1
    other.close()
    db.close()


# ===================================================== original labels kept

def test_original_labels_are_preserved_in_evidence_and_in_the_response(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c2", "B.pdf")
    add_good(env, "Cell Biology", chat="c1", document="A.pdf")
    for h, i in [(0, "x1"), (0.1, "x2")]:
        add(env, "cell   BIOLOGY", h, i, 1, chat="c2", document="B.pdf")

    before = evidence_snapshot(env)
    body = get(env, "/learning/mastery/Cell Biology").json()["mastery"]

    assert body["canonical_topic"] == "Cell Biology" and body["topic"] == "Cell Biology"
    assert body["original_topic_labels"] == [
        {"name": "Cell Biology", "evidence": 8}, {"name": "cell BIOLOGY", "evidence": 2},
    ]
    assert evidence_snapshot(env) == before                     # stored wording never rewritten
    assert {r.topic for r in env.rows()} == {"Cell Biology", "cell   BIOLOGY"}


def test_the_canonical_label_is_the_first_one_seen_and_does_not_change(env):
    env.pdf("c1")
    env.submit([mcq("Q1", topic="CELL BIOLOGY")], attempt="a1")
    env.submit([mcq("Q2", topic="Cell Biology")], attempt="a2")
    env.submit([mcq("Q3", topic="Cell Biology")], attempt="a3")

    assert [t.canonical_label for t in topics_in_db(env, 1)] == ["CELL BIOLOGY"]
    names = [x["canonical_topic"] for x in get(env).json()["topics"]]
    assert names == ["CELL BIOLOGY"]


# ====================================================== cross-document

def test_one_topic_across_two_pdfs_has_one_identity(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c2", "B.pdf")
    add_good(env, "Cell Biology", chat="c1", document="A.pdf")
    add(env, "Photosynthesis", 0, "p1", 1, chat="c1", document="A.pdf")
    add_good(env, "cell biology", prefix="b", chat="c2", document="B.pdf")
    add(env, "Respiration", 0, "r1", 1, chat="c2", document="B.pdf")

    topics = get(env).json()["topics"]

    assert sorted(t["canonical_topic"] for t in topics) == ["Cell Biology", "Photosynthesis", "Respiration"]
    cell = next(t for t in topics if t["canonical_topic"] == "Cell Biology")
    assert cell["topic_id"] and cell["evidence"]["distinct_items"] == 16


def test_overall_mastery_aggregates_documents_and_each_document_stays_separate(env):
    env.pdf("c1", "A.pdf")
    env.pdf("c2", "B.pdf")
    add_good(env, "Cell Biology", chat="c1", document="A.pdf")
    for h, i, s in GOOD:                                                    # B: all wrong, same topic spelled differently
        add(env, " cell biology ", h, "b" + i, 0, chat="c2", document="B.pdf")

    overall = get(env, "/learning/mastery/cell biology").json()
    a = get(env, "/learning/mastery/Cell Biology", chat_id="c1", document="A.pdf").json()["mastery"]
    b = get(env, "/learning/mastery/CELL BIOLOGY", chat_id="c2", document="B.pdf").json()["mastery"]

    assert a["mastery"] == 72.9 and b["mastery"] == 0.0                     # nothing leaks between documents
    assert a["topic_id"] == b["topic_id"] == overall["mastery"]["topic_id"]  # one identity everywhere
    assert overall["mastery"]["evidence"]["distinct_items"] == 16
    docs = {(d["chat_id"], d["document"]): d["mastery"] for d in overall["by_document"]}
    assert docs[("c1", "A.pdf")]["mastery"] == 72.9 and docs[("c2", "B.pdf")]["mastery"] == 0.0
    assert docs[("c1", "A.pdf")]["topic_id"] == docs[("c2", "B.pdf")]["topic_id"]


def test_document_scope_never_includes_evidence_without_a_document(env):
    env.pdf("c1", "A.pdf")
    add_good(env, "Cell Biology", document="A.pdf")
    add(env, "CELL BIOLOGY", 1, "n1", 0, document=None)

    a = get(env, "/learning/mastery/Cell Biology", chat_id="c1", document="A.pdf").json()["mastery"]

    assert a["evidence"]["scored_observations"] == 8 and a["mastery"] == 72.9


def test_related_topics_stay_separate_in_the_api(env):
    env.pdf("c1", "A.pdf")
    for label in ["Machine Learning", "Deep Learning", "Operating System", "Operating System Scheduling"]:
        add_good(env, label, prefix=label[:3] + label[-3:], document="A.pdf")

    topics = get(env).json()["topics"]

    assert len(topics) == 4 and len({t["topic_id"] for t in topics}) == 4
    assert all(t["evidence"]["distinct_items"] == 8 for t in topics)


# ===================================================== user isolation

def test_the_same_topic_of_two_users_has_two_identities_and_separate_evidence(env):
    env.pdf("c1", "A.pdf", user_id=1)
    env.pdf("c1", "A.pdf", user_id=2)
    add_good(env, "Cell Biology", user_id=1, document="A.pdf")
    add(env, "cell biology", 0, "x1", 0, user_id=2, document="A.pdf")

    one = get(env, user_id=1).json()["topics"][0]
    two = get(env, user_id=2).json()["topics"][0]

    assert one["topic_id"] != two["topic_id"]
    assert one["evidence"]["distinct_items"] == 8 and two["evidence"]["distinct_items"] == 1
    assert {t.user_id for t in topics_in_db(env)} == {1, 2}


def test_another_users_topic_id_is_not_found(env):
    env.pdf("c1", "A.pdf", user_id=1)
    add_good(env, "Cell Biology", user_id=1, document="A.pdf")
    mine = get(env, "/learning/topics").json()["topics"][0]["topic_id"]

    assert get(env, f"/learning/topics/{mine}/mastery", user_id=1).status_code == 200
    other = get(env, f"/learning/topics/{mine}/mastery", user_id=2)
    missing = get(env, f"/learning/topics/{'0' * 32}/mastery", user_id=2)

    assert (other.status_code, other.json()) == (missing.status_code, missing.json()) == (404, {"detail": "Topic not found."})
    assert get(env, "/learning/topics", user_id=2).json() == {"topics": []}


def test_a_resolver_only_knows_its_own_users_topics(env):
    from learning import topic_service

    db = env.Session()
    topic_service.get_or_create_topic(db, user_id=1, label="Secret")
    db.commit()

    assert topic_service.build_resolver(db, user_id=2).resolve("secret").id is None
    assert topic_service.build_resolver(db, user_id=1).resolve("SECRET").id is not None
    db.close()


def test_topic_endpoints_need_a_login(env):
    env.login(None)

    for path in ("/learning/topics", f"/learning/topics/{'a' * 32}/mastery", "/learning/mastery/Cell Biology"):
        assert env.client.get(path).status_code == 401


# =================================================== legacy evidence (11)

def test_legacy_evidence_without_any_topic_row_still_counts(env):
    """Evidence written before topics had identities: still usable, never rewritten."""
    from learning import mastery_service

    env.pdf("c1", "A.pdf")
    add_good(env, "Cell Biology", document="A.pdf")
    assert topics_in_db(env) == []
    before = evidence_snapshot(env)

    plain = mastery_service.calculate_topics(env.rows(1))["topics"][0]          # no identity at all
    api = get(env).json()["topics"][0]

    assert plain["topic_id"] is None and plain["mastery"] == 72.9
    assert api["mastery"] == 72.9 and api["topic_id"] is not None            # identity registered on demand
    assert evidence_snapshot(env) == before


def test_old_flashcard_and_check_evidence_is_usable_too(env):
    env.pdf("c1", "A.pdf")
    for i, (etype, score) in enumerate([("flashcard_recall", 1), ("flashcard_recall", 0), ("understanding_check", 1),
                                         ("understanding_check", 1)]):
        add(env, "cell biology", i / 10, f"i{i}", score, etype=etype, document="A.pdf")

    t = get(env).json()["topics"][0]

    assert t["evidence"]["by_type"]["flashcard_recall"]["items"] == 2
    assert t["evidence"]["by_type"]["understanding_check"]["items"] == 2


def test_legacy_evidence_without_a_usable_topic_is_left_alone(env):
    env.pdf("c1")
    add(env, None, 0, "a", 1)
    add(env, "?!", 1, "b", 1)
    add_good(env, "Cell Biology")
    before = evidence_snapshot(env)

    body = get(env).json()

    assert [t["canonical_topic"] for t in body["topics"]] == ["Cell Biology"]
    assert body["scored_evidence_without_topic"] == 2
    assert evidence_snapshot(env) == before


def test_mastery_numbers_are_the_same_with_and_without_identities(env):
    from learning import mastery_service

    add_good(env, "Cell Biology")
    add_good(env, "Genetics", prefix="g")

    plain = mastery_service.calculate_topics(env.rows(1))["topics"]
    get(env)                                                                # registers identities
    with_ids = get(env).json()["topics"]

    for p, w in zip(plain, with_ids):
        assert (p["mastery"], p["level"], p["dimensions"], p["evidence"]) == (w["mastery"], w["level"], w["dimensions"], w["evidence"])


# ============================================================ backfill (15)

def test_backfill_registers_every_legacy_topic_and_is_idempotent(env):
    from learning import topic_service

    add_good(env, "Cell Biology", user_id=1)
    add(env, "cell biology", 5, "z", 1, user_id=1)
    add(env, "Genetics", 0, "g", 1, user_id=1)
    add(env, "Cell Biology", 0, "u2", 1, user_id=2)
    add(env, None, 0, "none", 1, user_id=2)
    before = evidence_snapshot(env)

    db = env.Session()
    first = topic_service.backfill_topics(db)
    second = topic_service.backfill_topics(db)
    third = topic_service.backfill_topics(db, user_id=1)
    db.close()

    assert first == {"users": 2, "topics_created": 3}
    assert second == {"users": 2, "topics_created": 0} and third == {"users": 1, "topics_created": 0}
    assert sorted((t.user_id, t.canonical_label) for t in topics_in_db(env)) == [(1, "Cell Biology"), (1, "Genetics"), (2, "Cell Biology")]
    assert evidence_snapshot(env) == before                                  # no evidence touched


def test_backfill_ids_do_not_change_when_it_is_repeated(env):
    from learning import topic_service

    add_good(env, "Cell Biology")
    db = env.Session()
    topic_service.backfill_topics(db)
    ids = [t.id for t in topics_in_db(env)]
    topic_service.backfill_topics(db)
    get(env)                                                                 # the lazy path too
    db.close()

    assert [t.id for t in topics_in_db(env)] == ids


def test_the_first_label_by_evidence_order_becomes_canonical(env):
    from learning import topic_service

    add(env, "CELL biology", 0, "a", 1)
    add(env, "Cell Biology", 1, "b", 1)
    db = env.Session()
    topic_service.backfill_topics(db)
    db.close()

    assert topics_in_db(env)[0].canonical_label == "CELL biology"


def test_the_backfill_script_is_importable_and_uses_the_service():
    import importlib

    module = importlib.import_module("backfill_topics")

    assert module.backfill_topics.__module__ == "learning.topic_service"


# ============================================================= aliases (16)

def _two_topics(env):
    from learning import topic_service

    env.pdf("c1", "A.pdf")
    add_good(env, "Cell Biology", document="A.pdf")
    add_good(env, "Cytology", prefix="y", document="A.pdf")
    db = env.Session()
    topic_service.backfill_topics(db)
    ids = {t.canonical_label: t.id for t in topics_in_db(env, 1)}
    return db, ids


def test_an_explicit_alias_merges_two_topics_and_can_be_undone(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    assert sorted(t["canonical_topic"] for t in get(env).json()["topics"]) == ["Cell Biology", "Cytology"]
    before = evidence_snapshot(env)

    alias = topic_service.add_alias(db, user_id=1, alias_label=" CYTOLOGY ", topic_id=ids["Cell Biology"], note="same subject")

    merged = get(env).json()["topics"]
    assert [t["canonical_topic"] for t in merged] == ["Cell Biology"]
    assert merged[0]["evidence"]["distinct_items"] == 16
    assert {v["name"] for v in merged[0]["original_topic_labels"]} == {"Cell Biology", "Cytology"}
    assert get(env, "/learning/mastery/cytology").json()["mastery"]["topic_id"] == ids["Cell Biology"]

    topic_service.remove_alias(db, user_id=1, alias_id=alias.id)

    assert sorted(t["canonical_topic"] for t in get(env).json()["topics"]) == ["Cell Biology", "Cytology"]
    assert evidence_snapshot(env) == before                                   # merge and undo touched no evidence
    assert len(topics_in_db(env, 1)) == 2                                    # and no topic was deleted
    db.close()


def test_aliases_are_auditable_and_listed(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    topic_service.add_alias(db, user_id=1, alias_label="Cytology", topic_id=ids["Cell Biology"], note="student fix")

    listing = get(env, "/learning/topics").json()["topics"]
    cell = next(t for t in listing if t["topic_id"] == ids["Cell Biology"])
    cyto = next(t for t in listing if t["topic_id"] == ids["Cytology"])

    [alias] = cell["aliases"]
    assert (alias["alias_label"], alias["alias_key"], alias["source"], alias["note"]) == ("Cytology", "cytology", "manual", "student fix")
    assert alias["created_at"] and alias["alias_id"]
    assert cyto["merged_into"] == ids["Cell Biology"] and cell["merged_into"] is None
    db.close()


def test_an_alias_cannot_cross_a_user_boundary(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    env.pdf("c1", "A.pdf", user_id=2)
    add_good(env, "Cell Biology", user_id=2, document="A.pdf")

    with pytest.raises(topic_service.TopicError) as e:
        topic_service.add_alias(db, user_id=2, alias_label="Cytology", topic_id=ids["Cell Biology"])   # user 1's topic

    assert e.value.status_code == 404
    assert get(env, user_id=2).json()["topics"][0]["canonical_topic"] == "Cell Biology"
    assert not topic_service.list_aliases(db, user_id=1) and not topic_service.list_aliases(db, user_id=2)


def test_an_alias_of_one_user_does_not_change_another_users_topics(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    env.pdf("c1", "A.pdf", user_id=2)
    add_good(env, "Cell Biology", user_id=2, document="A.pdf")
    add_good(env, "Cytology", prefix="y", user_id=2, document="A.pdf")
    topic_service.add_alias(db, user_id=1, alias_label="Cytology", topic_id=ids["Cell Biology"])

    assert [t["canonical_topic"] for t in get(env, user_id=1).json()["topics"]] == ["Cell Biology"]
    assert sorted(t["canonical_topic"] for t in get(env, user_id=2).json()["topics"]) == ["Cell Biology", "Cytology"]
    db.close()


def test_alias_rules_keep_mappings_unambiguous(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    add_good(env, "Genetics", prefix="g", document="A.pdf")
    topic_service.backfill_topics(db)
    ids = {t.canonical_label: t.id for t in topics_in_db(env, 1)}
    topic_service.add_alias(db, user_id=1, alias_label="Cytology", topic_id=ids["Cell Biology"])

    def refused(**kw):
        with pytest.raises(topic_service.TopicError) as e:
            topic_service.add_alias(db, user_id=1, **kw)
        return e.value.status_code

    assert refused(alias_label="cytology", topic_id=ids["Genetics"]) == 409          # already an alias
    assert refused(alias_label="Genetics", topic_id=ids["Cytology"]) == 422          # target is itself merged away
    assert refused(alias_label="Cell Biology", topic_id=ids["Genetics"]) == 422      # would chain: others point at it
    assert refused(alias_label="GENETICS ", topic_id=ids["Genetics"]) == 422         # alias of itself
    assert refused(alias_label="?!", topic_id=ids["Genetics"]) == 422                # unusable wording
    assert refused(alias_label="x", topic_id="0" * 32) == 404
    db.close()


def test_removing_an_alias_that_is_not_the_users_is_refused(env):
    from learning import topic_service

    db, ids = _two_topics(env)
    alias = topic_service.add_alias(db, user_id=1, alias_label="Cytology", topic_id=ids["Cell Biology"])

    with pytest.raises(topic_service.TopicError):
        topic_service.remove_alias(db, user_id=2, alias_id=alias.id)

    assert len(topic_service.list_aliases(db, user_id=1)) == 1
    db.close()


def test_nothing_creates_aliases_automatically(env):
    env.pdf("c1")
    for label in ["Cell Biology", "Cell Structure", "Cell Division", "Machine Learning", "Deep Learning"]:
        env.submit([mcq(f"Q-{label}", topic=label)], attempt=f"a-{label[:4]}-{label[-3:]}")
    get(env)
    get(env, "/learning/topics")

    from learning.models import TopicAlias

    db = env.Session()
    assert db.query(TopicAlias).count() == 0 and len(topics_in_db(env, 1)) == 5
    db.close()


# ===================================================== duplicates (17)

def test_duplicate_evidence_is_not_counted_twice_and_adds_no_topics(env):
    env.pdf("c1")
    answers = [mcq(f"Q{i}", topic="Cell Biology") for i in range(4)]
    env.submit(answers, attempt="a1")
    before = get(env).json()["topics"][0]["evidence"]

    for _ in range(3):
        env.submit(answers, attempt="a1")

    assert get(env).json()["topics"][0]["evidence"] == before
    assert before["scored_observations"] == 4 and len(topics_in_db(env, 1)) == 1


def test_different_spellings_do_not_make_one_answer_count_twice(env):
    env.pdf("c1")
    quiz_id, [q1] = env.store_quiz([mcq("Q1", topic="Cell Biology")])
    env.login(1)

    def send(attempt):
        return env.client.post("/learning/quiz/submit", json={
            "chat_id": "c1", "quiz_id": quiz_id, "attempt_id": attempt,
            "answers": [{"question_id": q1, "selected_answer": "Mitochondria"}]})

    send("a1")
    send("a1")

    assert len(env.rows(1)) == 1 and len(topics_in_db(env, 1)) == 1


# ================================================= API shape and wiring

def test_the_mastery_response_has_identity_fields_and_keeps_the_old_ones(env):
    env.pdf("c1", "A.pdf")
    add_good(env, "Cell Biology", document="A.pdf")

    t = get(env, chat_id="c1", document="A.pdf").json()["topics"][0]

    assert {"topic", "topic_id", "canonical_topic", "topic_key", "original_topic_labels", "variants",
            "status", "mastery", "level", "dimensions", "evidence", "confidence", "explanation"} <= set(t)
    assert t["topic"] == t["canonical_topic"] == "Cell Biology"
    assert t["topic_key"] == "cell biology" and len(t["topic_id"]) == 32
    assert t["original_topic_labels"] == t["variants"] == [{"name": "Cell Biology", "evidence": 8}]


def test_the_by_id_endpoint_matches_the_by_name_endpoint(env):
    env.pdf("c1", "A.pdf")
    add_good(env, "Cell Biology", document="A.pdf")
    topic_id = get(env, "/learning/topics").json()["topics"][0]["topic_id"]

    by_id = get(env, f"/learning/topics/{topic_id}/mastery").json()
    by_name = get(env, "/learning/mastery/cell  biology").json()
    scoped = get(env, f"/learning/topics/{topic_id}/mastery", chat_id="c1", document="A.pdf").json()

    assert by_id == by_name
    assert scoped["scope"]["type"] == "document" and scoped["mastery"]["mastery"] == 72.9 and scoped["by_document"] is None


def test_an_unusable_topic_name_is_rejected(env):
    assert get(env, "/learning/mastery/%3F%21").status_code == 422
    assert get(env, "/learning/mastery/---").status_code == 422


def test_the_topic_list_shows_every_wording(env):
    add_good(env, "Cell Biology")
    add(env, "cell biology", 1, "x", 1)
    add(env, "CELL BIOLOGY.", 2, "y", 1)

    [topic] = get(env, "/learning/topics").json()["topics"]

    assert topic["canonical_topic"] == "Cell Biology" and topic["normalized_key"] == "cell biology"
    assert [(v["name"], v["evidence"]) for v in topic["original_topic_labels"]] == [
        ("Cell Biology", 8), ("CELL BIOLOGY.", 1), ("cell biology", 1)]
    assert topic["aliases"] == [] and topic["merged_into"] is None


def test_the_routes_are_part_of_the_app(env):
    paths = set(env.app_module.app.openapi()["paths"])

    assert {"/learning/topics", "/learning/topics/{topic_id}/mastery",
            "/learning/mastery", "/learning/mastery/{topic}"} <= paths


# ======================================================= database safety

def test_the_new_tables_are_added_to_an_existing_database_without_altering_anything(env, tmp_path, monkeypatch):
    """Start-up only creates what is missing: a copy of the real studypilot.db keeps
    its users, and the existing learning_evidence table is not altered."""
    path = tmp_path / "existing.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, hashed_password TEXT, created_at TEXT)")
    old.execute("INSERT INTO users VALUES (1, 'Anushka', 'a@example.com', 'x', '2026-01-01')")
    old.commit()
    old.close()
    monkeypatch.setattr(env.db_module, "DATABASE_URL", f"sqlite:///{path}")
    env.db_module.get_engine.__wrapped__().dispose()                          # first start-up creates Phase 1-2.1 tables

    check = sqlite3.connect(path)
    evidence_sql = check.execute("SELECT sql FROM sqlite_master WHERE name='learning_evidence'").fetchone()
    users_before = check.execute("SELECT * FROM users").fetchall()
    check.execute("INSERT INTO learning_evidence (user_id, chat_id, source, evidence_type, session_id, item_key, topic, outcome, score, created_at)"
                  " VALUES (1,'c1','quiz','quiz_answer','s','i','Cell Biology','correct',1.0,'2026-01-01 09:00:00')")
    check.commit()
    check.execute("DROP TABLE IF EXISTS topic_aliases")        # simulate a database from before this phase
    check.execute("DROP TABLE IF EXISTS topics")
    check.commit()
    check.close()

    for _ in range(2):                                                         # an older database without the new tables
        env.db_module.get_engine.__wrapped__().dispose()

    after = sqlite3.connect(path)
    tables = {r[0] for r in after.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    topic_cols = {r[1] for r in after.execute("PRAGMA table_info(topics)")}
    alias_cols = {r[1] for r in after.execute("PRAGMA table_info(topic_aliases)")}
    evidence_after = after.execute("SELECT sql FROM sqlite_master WHERE name='learning_evidence'").fetchone()
    rows = after.execute("SELECT topic, score FROM learning_evidence").fetchall()
    users_after = after.execute("SELECT * FROM users").fetchall()
    after.close()

    assert {"topics", "topic_aliases"} <= tables
    assert {"id", "user_id", "normalized_key", "canonical_label", "created_at"} <= topic_cols
    assert {"id", "user_id", "alias_key", "alias_label", "topic_id", "source", "note", "created_at"} <= alias_cols
    assert evidence_after == evidence_sql                                      # no column added to the evidence table
    assert rows == [("Cell Biology", 1.0)] and users_after == users_before


def test_the_real_database_file_is_never_opened_by_these_tests(env):
    real = os.path.join(os.path.dirname(os.path.abspath(__file__)), "studypilot.db")
    if not os.path.exists(real):
        pytest.skip("no studypilot.db next to the tests")
    before = os.stat(real).st_mtime_ns

    add_good(env, "Cell Biology")
    get(env)

    assert os.stat(real).st_mtime_ns == before
