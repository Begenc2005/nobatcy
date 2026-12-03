"""Staff attendance: working days, missed and extra hours, night shifts, hand corrections, the Excel file."""
from datetime import date, datetime
from types import SimpleNamespace

from fr_engine import attendance as att
from fr_engine import rules

DAY = att.ShiftInfo(1, "Day", "08:00", "17:00", "1111100", grace_min=10, break_min=60)
NIGHT = att.ShiftInfo(2, "Night", "20:00", "08:00", "1111111", grace_min=0, break_min=0)


def rec(first, last, status="", manual=False):
    return SimpleNamespace(first_seen=first, last_seen=last, status=status, manual=manual, note="")


def test_working_day_is_cut_in_the_middle_of_the_time_off():
    assert att.day_start_min(DAY) == 30  # 17:00 + half of the 15 h off = 00:30
    assert att.day_start_min(NIGHT) == 14 * 60
    # A night shift is one working day: the evening it began.
    assert att.work_day(NIGHT, datetime(2026, 11, 3, 21, 0)) == date(2026, 11, 3)
    assert att.work_day(NIGHT, datetime(2026, 11, 4, 7, 50)) == date(2026, 11, 3)
    assert att.work_day(DAY, datetime(2026, 11, 4, 0, 10)) == date(2026, 11, 3)
    assert att.work_day(None, datetime(2026, 11, 4, 3, 0)) == date(2026, 11, 3)


def test_a_normal_day_late_arrival_and_early_leaving():
    now = datetime(2026, 11, 30, 23, 0)
    on_time = att.compute_day(date(2026, 11, 2), DAY, rec(datetime(2026, 11, 2, 7, 55), datetime(2026, 11, 2, 17, 5)), now)
    assert (on_time.expected, on_time.missing, on_time.late, on_time.early) == (480, 0, 0, 0)
    assert on_time.worked == 490 and on_time.overtime == 10
    late = att.compute_day(date(2026, 11, 3), DAY, rec(datetime(2026, 11, 3, 8, 40), datetime(2026, 11, 3, 16, 0)), now)
    assert late.late == 40 and late.early == 60 and late.missing == 100  # 40 late + 60 early
    grace = att.compute_day(date(2026, 11, 4), DAY, rec(datetime(2026, 11, 4, 8, 9), datetime(2026, 11, 4, 17, 0)), now)
    assert grace.late == 0 and grace.missing == 9


def test_absent_leave_weekend_pending_and_once_seen():
    now = datetime(2026, 11, 5, 12, 0)
    assert att.compute_day(date(2026, 11, 2), DAY, None, now).absent
    assert att.compute_day(date(2026, 11, 2), DAY, None, now).missing == 480
    sick = att.compute_day(date(2026, 11, 2), DAY, rec(None, None, "sick"), now)
    assert not sick.absent and sick.missing == 0 and sick.expected == 0
    saturday = att.compute_day(date(2026, 11, 7), DAY, None, datetime(2026, 11, 9))
    assert not saturday.scheduled and not saturday.absent
    today = att.compute_day(date(2026, 11, 5), DAY, rec(datetime(2026, 11, 5, 8, 0), datetime(2026, 11, 5, 11, 0)), now)
    assert today.pending and today.missing == 0
    once = att.compute_day(date(2026, 11, 3), DAY, rec(datetime(2026, 11, 3, 8, 0), datetime(2026, 11, 3, 8, 0)), now)
    assert once.incomplete
    joined_later = att.compute_day(date(2026, 11, 2), DAY, None, now, since=date(2026, 11, 4))
    assert not joined_later.absent


def test_night_shift_and_month_summary():
    now = datetime(2026, 11, 4, 10, 0)
    night = att.compute_day(date(2026, 11, 3), NIGHT, rec(datetime(2026, 11, 3, 19, 58), datetime(2026, 11, 4, 8, 3)), now)
    assert night.expected == 720 and night.missing == 0 and night.last_next_day and night.overtime == 5
    s = att.summarize("2026-11", NIGHT, {"2026-11-03": rec(datetime(2026, 11, 3, 19, 58), datetime(2026, 11, 4, 8, 3))}, now)
    assert len(s.days) == 4 and s.absent_days == 2 and s.present_days == 1  # 1st, 2nd absent; 4th still running
    data = att.workbook("2026-11", [("Aýna", "Night", s)], "tk")
    assert data[:2] == b"PK"


def test_categories_and_zones_per_site():
    assert "customer" in rules.categories_for("bank") and "guest" not in rules.categories_for("bank")
    assert "guest" in rules.categories_for("hotel") and "staff" in rules.categories_for("market")
    vault = rules.ZoneInfo(5, "Vault", kind="vault")
    assert rules.entry_rule("bank", vault) == set()
    staff = rules.PersonInfo(1, "S", "staff")
    keyholder = rules.PersonInfo(2, "K", "staff", allowed_zones=(5,))
    now = datetime(2026, 1, 1)
    assert rules.UNAUTHORIZED_ZONE in rules.evaluate("bank", rules.RECOGNIZED, staff, vault, 1, now)
    assert rules.evaluate("bank", rules.RECOGNIZED, keyholder, vault, 1, now) == []
    counter = rules.ZoneInfo(6, "Counter", kind="staff")
    assert rules.evaluate("bank", rules.RECOGNIZED, rules.PersonInfo(3, "G", "security"), counter, 1, now) == []
    assert rules.most_serious([rules.DWELL, rules.UNKNOWN_RESTRICTED]) == rules.UNKNOWN_RESTRICTED


def test_month_totals_add_up_while_today_is_still_running():
    from types import SimpleNamespace as NS
    from datetime import datetime as dt
    from fr_engine import attendance as A
    shift = A.ShiftInfo(1, "Day", "09:00", "18:00", "1111111", 10, 60)
    recs = {
        "2026-12-01": NS(first_seen=dt(2026, 12, 1, 8, 0), last_seen=dt(2026, 12, 1, 15, 0), status="", manual=False, note=""),
        "2026-12-02": NS(first_seen=dt(2026, 12, 2, 7, 30), last_seen=dt(2026, 12, 2, 12, 0), status="", manual=False, note=""),
    }
    s = A.summarize("2026-12", shift, recs, dt(2026, 12, 2, 12, 5), since=None)
    # worked = expected - missing + overtime must hold for the month, today's open shift left out
    assert s.worked == s.expected - s.missing + s.overtime
    assert s.days[-1].pending and s.days[-1].late == 0
