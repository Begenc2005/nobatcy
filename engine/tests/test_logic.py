"""Tests for the decision logic that needs no model files."""
import numpy as np

from fr_engine import mrz, rules
from fr_engine.config import RecognitionSettings
from fr_engine.gallery import Gallery, Match
from fr_engine.tracker import ByteTracker
from fr_engine.voting import ANALYZING, RECOGNIZED, UNKNOWN, TrackVote

CFG = RecognitionSettings()


def unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=512).astype(np.float32)
    return v / np.linalg.norm(v)


def near(v: np.ndarray, noise: float, seed: int) -> np.ndarray:
    w = v + noise * unit(seed)
    return (w / np.linalg.norm(w)).astype(np.float32)


# ------------------------------------------------------------------ voting
def vote(frames):
    tv = TrackVote()
    for q, top in frames:
        tv.add(q, Match(top[0][0], top[0][1], None, 0.0, top))
    return tv.decide(CFG)


def test_recognized_needs_three_good_frames():
    assert vote([(0.8, [(1, 0.6), (2, 0.1)])] * 2).state == ANALYZING
    d = vote([(0.8, [(1, 0.6), (2, 0.1)])] * 3)
    assert d.state == RECOGNIZED and d.person_id == 1


def test_margin_rule_keeps_silent_for_lookalikes():
    # Best is above the accept threshold but only 4 points ahead of the runner-up.
    d = vote([(0.9, [(1, 0.50), (2, 0.46)])] * 8)
    assert d.state == ANALYZING and d.person_id is None


def test_unknown_needs_six_frames_all_low():
    assert vote([(0.9, [(1, 0.20)])] * 5).state == ANALYZING
    assert vote([(0.9, [(1, 0.20)])] * 6).state == UNKNOWN
    # One frame with a decent similarity blocks "unknown".
    assert vote([(0.9, [(1, 0.20)])] * 6 + [(0.9, [(1, 0.35)])]).state == ANALYZING


def test_quality_weights_frames():
    frames = [(0.9, [(1, 0.55), (2, 0.10)])] * 3 + [(0.05, [(2, 0.60), (1, 0.05)])] * 3
    assert vote(frames).person_id == 1


def test_identity_swap_resets_the_vote():
    """Two people cross and the tracker swaps their numbers: the name must not stick to the wrong person."""
    tv = TrackVote()
    for _ in range(12):
        tv.add(0.8, Match(1, 0.62, 2, 0.1, [(1, 0.62), (2, 0.1)]), CFG)
    assert tv.decide(CFG).person_id == 1
    # one odd frame alone changes nothing
    assert tv.add(0.8, Match(2, 0.6, 1, 0.1, [(2, 0.6), (1, 0.1)]), CFG) is False
    assert tv.decide(CFG).person_id == 1 and tv.due(0.0, CFG)
    # the second contradicting frame drops the old evidence
    assert tv.add(0.8, Match(2, 0.6, 1, 0.1, [(2, 0.6), (1, 0.1)]), CFG) is True
    assert tv.decide(CFG).state == ANALYZING
    tv.add(0.8, Match(2, 0.6, 1, 0.1, [(2, 0.6), (1, 0.1)]), CFG)
    d = tv.decide(CFG)
    assert d.state == RECOGNIZED and d.person_id == 2


def test_sharp_later_frames_outvote_early_poor_ones():
    """Someone walks towards the camera: far, weak frames first, clear ones later."""
    tv = TrackVote()
    for _ in range(5):
        tv.add(0.36, Match(1, 0.30, None, 0, [(1, 0.30)]), CFG)
    assert tv.decide(CFG).state == ANALYZING
    for _ in range(10):
        tv.add(0.85, Match(1, 0.60, None, 0, [(1, 0.60)]), CFG)
    d = tv.decide(CFG)
    assert d.state == RECOGNIZED and d.score > 0.55


def test_recognized_is_rechecked_every_two_seconds():
    tv = TrackVote()
    for _ in range(3):
        tv.add(0.8, Match(1, 0.6, None, 0, [(1, 0.6)]))
    tv.decide(CFG)
    tv.last_analysis = 100.0
    assert not tv.due(101.0, CFG) and tv.due(102.1, CFG)


# ----------------------------------------------------------------- gallery
def test_gallery_top2_mean_ignores_one_bad_sample():
    g = Gallery()
    a, b = unit(1), unit(2)
    g.add("m", 1, 10, near(a, 0.1, 11))
    g.add("m", 2, 10, near(a, 0.1, 12))
    g.add("m", 3, 10, unit(99))  # a bad enrolment photo
    g.add("m", 4, 20, near(b, 0.1, 13))
    m = g.match({"m": a}, {"m": 1.0})
    assert m.person_id == 10 and m.score > 0.9 and m.second_id == 20 and m.second < 0.2


def test_gallery_fuses_two_models_and_excludes():
    g = Gallery()
    a, b = unit(1), unit(2)
    for tag in ("lv", "ada"):
        g.add(tag, 1, 10, a)
        g.add(tag, 2, 20, b)
    m = g.match({"lv": a, "ada": near(a, 0.5, 5)}, {"lv": 0.55, "ada": 0.45})
    assert m.person_id == 10 and 0.9 < m.score <= 1.0
    assert g.match({"lv": a, "ada": a}, {"lv": 0.55, "ada": 0.45}, exclude_person=10).person_id == 20


def test_models_are_never_mixed():
    g = Gallery()
    g.add("lvface_b@1", 1, 10, unit(1))
    # A vector from another model finds nothing, even if numerically identical.
    assert g.match({"lvface_l@2": unit(1)}, {"lvface_l@2": 1.0}).person_id is None


def test_lookalikes_lists_close_pairs():
    g = Gallery()
    a = unit(1)
    g.add("m", 1, 10, a)
    g.add("m", 2, 20, near(a, 0.6, 7))
    g.add("m", 3, 30, unit(3))
    pairs = g.lookalikes({"m": 1.0}, 0.36)
    assert [(p[0], p[1]) for p in pairs] == [(10, 20)]


def test_remove_person():
    g = Gallery()
    g.add("m", 1, 10, unit(1))
    g.remove_person(10)
    assert g.match({"m": unit(1)}, {"m": 1.0}).person_id is None


# ----------------------------------------------------------------- tracker
def test_tracker_keeps_id_through_occlusion_and_low_confidence():
    tr = ByteTracker(high=0.5, low=0.1, lost_seconds=2.0)
    box = lambda x: np.array([[x, 100, x + 60, 300]], np.float32)  # noqa: E731
    ids = []
    t = 0.0
    for i in range(6):
        out = tr.update(box(100 + 5 * i), np.array([0.9], np.float32), t)
        ids += [o.id for o in out]
        t += 0.1
    # weak detection keeps the track alive but would not start a new one
    out = tr.update(box(130), np.array([0.2], np.float32), t)
    assert [o.id for o in out] == [ids[-1]]
    t += 0.1
    # hidden behind a pillar for half a second
    for _ in range(5):
        assert tr.update(np.zeros((0, 4), np.float32), np.zeros(0, np.float32), t) == []
        t += 0.1
    out = tr.update(box(160), np.array([0.9], np.float32), t)
    assert [o.id for o in out] == [ids[-1]] and len(set(ids)) == 1


def test_weak_box_alone_never_starts_a_track():
    tr = ByteTracker()
    for i in range(5):
        assert tr.update(np.array([[10, 10, 60, 200]], np.float32), np.array([0.3], np.float32), i * 0.1) == []


def test_two_people_get_two_ids():
    tr = ByteTracker()
    boxes = np.array([[10, 10, 60, 200], [300, 10, 360, 200]], np.float32)
    out = []
    for i in range(3):
        out = tr.update(boxes, np.array([0.9, 0.8], np.float32), i * 0.1)
    assert len({o.id for o in out}) == 2


# --------------------------------------------------------------------- mrz
def test_mrz_td3_specimen():
    r = mrz.parse("P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10")
    assert r["ok"] and r["valid"] and r["format"] == "TD3"
    assert r["surname"] == "Eriksson" and r["given_names"] == "Anna Maria"
    assert r["doc_number"] == "L898902C3" and r["nationality"] == "UTO" and r["sex"] == "F"
    assert r["birth_date"] == "1974-08-12"


def test_mrz_td1_specimen_and_bad_check_digit():
    good = "I<UTOD231458907<<<<<<<<<<<<<<<\n7408122F1204159UTO<<<<<<<<<<<6\nERIKSSON<<ANNA<MARIA<<<<<<<<<<"
    r = mrz.parse(good)
    assert r["valid"] and r["format"] == "TD1" and r["doc_number"] == "D23145890"
    assert not mrz.parse(good.replace("7408122F", "7408123F"))["valid"]
    assert not mrz.parse("hello")["ok"]


# ------------------------------------------------------------------- rules
def test_hotel_rules():
    from datetime import datetime, timedelta

    now = datetime(2026, 11, 11, 12)
    restricted = rules.ZoneInfo(5, "Staff corridor", True)
    lobby = rules.ZoneInfo(1, "Lobby", False)
    guest = rules.PersonInfo(1, "Guest", "guest")
    staff = rules.PersonInfo(2, "Staff", "staff")
    allowed = rules.PersonInfo(3, "VIP", "vip", allowed_zones=(5,))
    ev = lambda st, p, z: rules.evaluate("hotel", st, p, z, 10, now)  # noqa: E731
    assert ev(RECOGNIZED, guest, restricted) == [rules.UNAUTHORIZED_ZONE]
    assert ev(RECOGNIZED, staff, restricted) == [] and ev(RECOGNIZED, allowed, restricted) == []
    assert ev(UNKNOWN, None, restricted) == [rules.UNKNOWN_RESTRICTED]
    assert ev(UNKNOWN, None, lobby) == [] and ev(ANALYZING, None, restricted) == []
    left = rules.PersonInfo(4, "Checked out", "guest", valid_until=now - timedelta(hours=1))
    assert ev(RECOGNIZED, left, lobby) == [rules.EXPIRED]


def test_market_rules():
    from datetime import datetime

    now = datetime(2026, 11, 11, 12)
    shelf = rules.ZoneInfo(2, "Electronics", False, dwell_limit_s=120)
    thief = rules.PersonInfo(9, "Known", "visitor", watchlist=True)
    staff = rules.PersonInfo(2, "Staff", "staff")
    assert rules.evaluate("market", RECOGNIZED, thief, shelf, 5, now) == [rules.WATCHLIST]
    assert rules.evaluate("market", ANALYZING, None, shelf, 130, now) == [rules.DWELL]
    assert rules.evaluate("market", RECOGNIZED, staff, shelf, 500, now) == []
