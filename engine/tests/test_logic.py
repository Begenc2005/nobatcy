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


# ------------------------------------------------------------------ passports
def test_mrz_strict_rejects_impossible_dates_and_flags_expiry():
    from fr_engine import mrz

    good = mrz.parse("P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10")
    assert good["valid"] and good["expired"] and good["birth_date"] == "1974-08-12"
    # Month 13 with a matching check digit is still not a date.
    bad = "741312"
    line = "L898902C36UTO" + bad + mrz.check_digit(bad) + "F1204159ZE184226B<<<<<1"
    line += mrz.check_digit(line[0:10] + line[13:20] + line[21:43])
    assert mrz.parse("P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n" + line)["valid"] is False


def test_mrz_visa_has_no_overall_check_digit():
    from fr_engine import mrz

    res = mrz.parse("V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL8988901C4XXX4009078F96121096ZE184226B<<<<<<")
    assert res["ok"] and res["valid"] and res["format"] == "MRVA" and res["doc_number"] == "L8988901C"


def test_mrz_from_a_picture_is_repaired_only_when_certain():
    from fr_engine import mrz

    # Dropped fillers, 0 for O in the country code, a filler seen as K after the names.
    res = mrz.parse_ocr(["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<K<<<<<<<", "L898902C36UT07408122F1204159ZE184226B<<<<10"])
    assert res["valid"] and res["corrected"] and res["full_name"] == "Anna Maria Eriksson" and res["nationality"] == "UTO"
    # A letter O read inside the digits of the document number.
    res = mrz.parse_ocr(["P<NLDMEULENDIJK<<LOES<ALBERTINE<<<<<<<<<<<<<", "XA00O00148NLD7110195F0604121123456782<<<<<02"])
    assert res["valid"] and res["doc_number"] == "XA0000014"
    # A wrong digit that no look-alike explains stays wrong and is reported as not valid.
    res = mrz.parse_ocr(["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408722F1204159ZE184226B<<<<<10"])
    assert res["ok"] and not res["valid"]
    assert mrz.parse_ocr(["HELLO WORLD"])["ok"] is False


def test_mrz_td1_card_from_a_picture():
    from fr_engine import mrz

    res = mrz.parse_ocr(["I<UTOD231458907<<<<<<<<<<<<<<", "7408122F1204159UTO<<<<<<<<<<<6", "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"])
    assert res["valid"] and res["format"] == "TD1" and res["doc_number"] == "D23145890" and res["surname"] == "Eriksson"


# ---------------------------------------------------------------- market rules
def test_visit_exit_without_checkout():
    from fr_engine.journey import Visits

    v = Visits()
    assert not v.seen("u1", "exit", 0)            # walking in through the door
    assert not v.seen("u1", "sales", 10)
    assert v.seen("u1", "exit", 60)               # out again without a checkout
    assert not v.seen("u1", "exit", 61)           # one alert per visit
    assert not v.seen("u2", "sales", 0) and not v.seen("u2", "checkout", 50) and not v.seen("u2", "exit", 60)
    assert not v.seen("u3", "sales", 0) and not v.seen("u3", "exit", 30, has_checkout=False)  # no checkout zone set up
    # Back later the same day: a new visit, judged on its own.
    assert not v.seen("u2", "sales", 500) and v.seen("u2", "exit", 560)
    # Long after the visit window everything starts afresh.
    assert not v.seen("u1", "exit", 60 + 181 * 60)


def _pose(l_wrist, r_wrist=(130, 190), l_elbow=None, r_elbow=(128, 150)):
    import numpy as np

    pts = np.zeros((17, 2), np.float32)
    pts[5], pts[6], pts[11], pts[12] = (80, 100), (120, 100), (85, 200), (115, 200)  # shoulders, hips
    pts[9], pts[10] = l_wrist, r_wrist
    pts[7] = l_elbow if l_elbow is not None else ((80 + l_wrist[0]) / 2 - 12, (100 + l_wrist[1]) / 2 + 12)
    pts[8] = r_elbow
    return pts, np.ones(17, np.float32)


def test_gesture_reach_then_hide_is_counted_and_idle_arms_are_not():
    from fr_engine.gesture import GestureWatch

    g, t = GestureWatch(), 0.0
    fired = False
    for _ in range(2):  # two reach-and-hide sequences
        for _ in range(4):
            fired |= g.update(*_pose((-15, 105)), t)         # arm stretched out to the side
            t += 0.15
        for _ in range(6):
            fired |= g.update(*_pose((95, 160), l_elbow=(60, 150)), t)   # hand at the trunk, elbow bent
            t += 0.15
        for _ in range(3):
            fired |= g.update(*_pose((70, 205), l_elbow=(76, 152)), t)   # arm hangs again
            t += 0.15
    assert fired
    idle, fired = GestureWatch(), False
    for i in range(200):  # arms hanging, a person just standing
        fired |= idle.update(*_pose((72, 205), l_elbow=(76, 152)), i * 0.15)
    assert not fired
    # A hand that was at the body all along (phone in front of the chest) without reaching first.
    still, fired = GestureWatch(), False
    for i in range(200):
        fired |= still.update(*_pose((95, 160), l_elbow=(60, 150)), i * 0.15)
    assert not fired


def test_database_of_an_older_version_gains_new_columns(tmp_path):
    import sqlite3

    from sqlalchemy import select

    from fr_engine.store import Zone, open_db

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE zones (id INTEGER PRIMARY KEY, name VARCHAR(120), restricted BOOLEAN, dwell_limit_s INTEGER)")
    con.execute("INSERT INTO zones (name, restricted, dwell_limit_s) VALUES ('Lobby', 0, 0)")
    con.commit()
    con.close()
    Session = open_db(f"sqlite:///{path.as_posix()}")
    with Session() as db:
        z = db.scalars(select(Zone)).one()
        assert z.name == "Lobby" and z.kind == "normal"


def test_hotel_zone_types_decide_who_belongs():
    from datetime import datetime

    from fr_engine import rules
    from fr_engine.voting import RECOGNIZED, UNKNOWN

    now = datetime(2026, 1, 1)
    who = lambda cat, zones=(): rules.PersonInfo(1, cat.title(), cat, False, tuple(zones))  # noqa: E731
    lobby, floor, lounge, kitchen = (rules.ZoneInfo(i, n, False, 0, k) for i, (n, k) in enumerate(
        (("Lobby", "normal"), ("Floor 2", "guests"), ("Lounge", "vip"), ("Kitchen", "staff")), start=1))
    ev = lambda p, z: rules.evaluate("hotel", RECOGNIZED, p, z, 5, now)  # noqa: E731
    assert all(ev(who(c), lobby) == [] for c in ("guest", "visitor", "supplier", "vip", "staff"))
    assert ev(who("guest"), floor) == [] and ev(who("vip"), floor) == [] and ev(who("staff"), floor) == []
    assert ev(who("visitor"), floor) == [rules.UNAUTHORIZED_ZONE] and ev(who("supplier"), floor) == [rules.UNAUTHORIZED_ZONE]
    assert ev(who("guest"), lounge) == [rules.UNAUTHORIZED_ZONE] and ev(who("vip"), lounge) == []
    assert ev(who("guest"), kitchen) == [rules.UNAUTHORIZED_ZONE] and ev(who("staff"), kitchen) == []
    # One person let into one zone from the profile.
    assert ev(who("supplier", {kitchen.id}), kitchen) == [] and ev(who("supplier", {kitchen.id}), lounge) == [rules.UNAUTHORIZED_ZONE]
    # Unknown faces: fine in the lobby, an alert everywhere else.
    assert rules.evaluate("hotel", UNKNOWN, None, lobby, 5, now) == []
    assert all(rules.evaluate("hotel", UNKNOWN, None, z, 5, now) == [rules.UNKNOWN_RESTRICTED] for z in (floor, lounge, kitchen))
    # Hotel zone types mean nothing in a market, and the other way round.
    assert rules.evaluate("market", RECOGNIZED, who("visitor"), floor, 5, now) == []
    assert rules.kinds_for("hotel") == rules.HOTEL_KINDS and "sales" not in rules.kinds_for("hotel")


# ---------------------------------------------------------------- nobody passes without a record
from fr_engine.voting import UNIDENTIFIED  # noqa: E402


def test_runner_keeps_one_track_when_boxes_stop_overlapping():
    # A slow camera sees a runner move a whole body width between frames: IoU is 0, the track must hold.
    tr = ByteTracker(high=0.5, low=0.1, lost_seconds=2.0)
    ids = []
    for i in range(6):
        x = 50 + 90 * i  # box is 60 px wide: no overlap between frames
        out = tr.update(np.array([[x, 100, x + 60, 300]], np.float32), np.array([0.6], np.float32), i * 0.3)
        ids += [o.id for o in out]
    assert len(ids) >= 5 and len(set(ids)) == 1


def test_blurred_runner_still_starts_a_track():
    # Motion blur lowers the detector's confidence; two frames at 0.4 are enough to follow the person.
    tr = ByteTracker(high=0.5, low=0.1)
    tr.update(np.array([[10, 10, 60, 200]], np.float32), np.array([0.4], np.float32), 0.0)
    out = tr.update(np.array([[80, 10, 130, 200]], np.float32), np.array([0.4], np.float32), 0.2)
    assert len(out) == 1


def test_very_sure_box_is_shown_from_the_first_frame():
    tr = ByteTracker(high=0.5, low=0.1)
    assert len(tr.update(np.array([[10, 10, 60, 200]], np.float32), np.array([0.9], np.float32), 0.0)) == 1


def test_final_decision_when_the_person_leaves_early():
    cfg = RecognitionSettings()
    tv = TrackVote()
    assert tv.final(cfg).state == UNIDENTIFIED  # face never seen
    tv = TrackVote()
    tv.add(0.6, Match(1, 0.12, None, 0, [(1, 0.12)]))
    assert tv.final(cfg).state == UNKNOWN  # one look, like nobody enrolled
    tv = TrackVote()
    tv.add(0.6, Match(1, 0.40, None, 0, [(1, 0.40)]))
    assert tv.final(cfg).state == UNIDENTIFIED  # a bit like someone: not called a stranger, not given a name
    tv = TrackVote()
    for _ in range(2):
        tv.add(0.7, Match(1, 0.62, 2, 0.1, [(1, 0.62), (2, 0.1)]))
    d = tv.final(cfg)
    assert d.state == RECOGNIZED and d.person_id == 1  # two clear frames are enough at the exit


def test_long_doubt_ends_as_unknown():
    cfg = RecognitionSettings()
    tv = TrackVote()
    for _ in range(2 * cfg.unknown_frames):
        tv.add(0.7, Match(1, 0.33, None, 0, [(1, 0.33)]))
    assert tv.decide(cfg).state == UNKNOWN


def test_unidentified_alerts_only_in_closed_zones():
    vault = rules.ZoneInfo(5, "Vault", True, kind="vault")
    lobby = rules.ZoneInfo(1, "Lobby", False)
    now = __import__("datetime").datetime(2026, 1, 1)
    assert rules.evaluate("bank", UNIDENTIFIED, None, vault, 1, now) == [rules.UNIDENTIFIED_RESTRICTED]
    assert rules.evaluate("bank", UNIDENTIFIED, None, lobby, 1, now, True) == []


class _FakeCore:
    def __init__(self, site_mode="bank"):
        from fr_engine.config import Settings
        self.settings = Settings(site_mode=site_mode)
        self.people = {}
        self.events, self.updates = [], []

    def cooldown_ok(self, *_):
        return True

    def unknown_identity(self, *_):
        return 7

    def attendance_seen(self, *_):
        pass

    def record_event(self, kind, cam, tid, pid, score, rule="", snapshot=None):
        self.events.append((kind, rule, snapshot))
        return len(self.events)

    def update_event(self, eid, rule=None, person_id=None, score=None, snapshot=None):
        self.updates.append((eid, rule, person_id))


def _worker(core, zone):
    from fr_engine.pipeline import CameraWorker
    return CameraWorker(core, 1, "Cam", "0", zone)


def test_face_hidden_in_vault_raises_an_alert_while_in_view_and_once_only():
    from fr_engine.pipeline import TrackState
    core = _FakeCore()
    w = _worker(core, rules.ZoneInfo(5, "Vault", True, kind="vault"))
    st = TrackState(first_seen=0.0, hits=5, body_snap=b"body")
    w._after_decision(3, st, 1.0)
    assert core.events == []  # still within the grace time
    w._after_decision(3, st, 4.0)
    assert core.events == [("alert", rules.UNIDENTIFIED_RESTRICTED, b"body")]
    w._after_decision(3, st, 5.0)
    w._finish(3, st, 6.0)  # leaves without ever showing the face
    assert len(core.events) == 1


def test_face_shown_after_the_alert_corrects_the_same_event():
    from fr_engine.pipeline import TrackState
    core = _FakeCore()
    w = _worker(core, rules.ZoneInfo(5, "Vault", True, kind="vault"))
    st = TrackState(first_seen=0.0, hits=5, body_snap=b"body")
    w._after_decision(3, st, 4.0)
    st.vote.add(0.7, Match(1, 0.10, None, 0, [(1, 0.10)]))
    st.best_vecs = {"x": np.zeros(4, np.float32)}
    w._finish(3, st, 5.0)  # one clear look at a stranger, then gone
    assert len(core.events) == 1 and core.updates == [(1, rules.UNKNOWN_RESTRICTED, None)]


def test_runner_through_the_lobby_with_a_glimpse_is_recorded():
    from fr_engine.pipeline import TrackState
    core = _FakeCore("hotel")
    w = _worker(core, rules.ZoneInfo(1, "Lobby", False))
    st = TrackState(first_seen=0.0, hits=3, glimpses=1, glimpse_snap=b"face")
    w._finish(4, st, 1.0)  # a blurred face, then gone: not enough to name, still recorded
    assert core.events == [("unknown", "", b"face")]
    core.events.clear()
    st = TrackState(first_seen=0.0, hits=3, body_snap=b"back")
    w._finish(5, st, 1.0)  # seen only from behind in a lobby: nothing to alert about
    assert core.events == []


def test_single_frame_false_detection_is_not_recorded():
    from fr_engine.pipeline import TrackState
    core = _FakeCore()
    w = _worker(core, rules.ZoneInfo(5, "Vault", True, kind="vault"))
    w._finish(9, TrackState(first_seen=0.0, hits=1, body_snap=b"x"), 1.0)
    assert core.events == []


def test_a_track_that_breaks_up_does_not_repeat_the_alert():
    from fr_engine.pipeline import TrackState
    core = _FakeCore()
    seen = set()
    core.cooldown_ok = lambda key, _s: not (key in seen or seen.add(key))
    w = _worker(core, rules.ZoneInfo(5, "Vault", True, kind="vault"))
    for tid in (3, 4, 5):  # the same intruder, lost and found again under new track numbers
        w._after_decision(tid, TrackState(first_seen=0.0, hits=5, body_snap=b"x"), 4.0)
    assert len(core.events) == 1
