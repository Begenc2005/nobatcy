"""Staff attendance: when each member of staff came and went, and how many hours that makes in a month.

A working day runs from the first to the last time any camera recognised the person ("first and
last seen"). What they should have worked comes from their shift. Days are cut in the middle of the
time off between two shifts, so a night shift (20:00-08:00) stays one working day: the one it began on.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

LEAVE_STATUSES = ("leave", "sick", "holiday")  # days that are not counted as missed


@dataclass
class ShiftInfo:
    id: int
    name: str
    start: str = "09:00"
    end: str = "18:00"
    days: str = "1111100"
    grace_min: int = 10
    break_min: int = 60

    @property
    def start_min(self) -> int:
        return minutes(self.start)

    @property
    def length_min(self) -> int:
        """How long the shift lasts, breaks included; 24 h when start and end are the same."""
        return (minutes(self.end) - self.start_min) % 1440 or 1440

    def works(self, d: date) -> bool:
        return len(self.days) == 7 and self.days[d.weekday()] == "1"

    def window(self, d: date) -> tuple[datetime, datetime]:
        begin = datetime(d.year, d.month, d.day) + timedelta(minutes=self.start_min)
        return begin, begin + timedelta(minutes=self.length_min)

    @property
    def expected_min(self) -> int:
        return max(0, self.length_min - self.break_min)


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def valid_hhmm(s: str) -> bool:
    try:
        h, m = s.split(":")
        return len(h) == 2 and len(m) == 2 and 0 <= int(h) < 24 and 0 <= int(m) < 60
    except ValueError:
        return False


def day_start_min(shift: ShiftInfo | None) -> int:
    """Minutes after midnight where a working day begins: the middle of the time off between two shifts."""
    if shift is None:
        return 4 * 60  # without a shift: a day runs from 04:00 to 04:00
    off = 1440 - shift.length_min
    return (minutes(shift.end) + off // 2) % 1440


def work_day(shift: ShiftInfo | None, t: datetime) -> date:
    return (t - timedelta(minutes=day_start_min(shift))).date()


@dataclass
class DayRow:
    day: str
    weekday: int
    scheduled: bool
    first: str = ""   # HH:MM
    last: str = ""
    last_next_day: bool = False
    status: str = ""  # leave / sick / holiday, or "" for a normal day
    manual: bool = False
    note: str = ""
    worked: int = 0     # minutes present (break taken off on a working day)
    expected: int = 0   # minutes the shift asks for
    missing: int = 0    # minutes of the shift not worked
    overtime: int = 0   # minutes outside the shift
    late: int = 0       # minutes after the start, beyond the grace time
    early: int = 0      # minutes before the end, beyond the grace time
    absent: bool = False
    incomplete: bool = False  # seen only once: the leaving was not seen
    pending: bool = False     # the shift has not ended yet
    before_start: bool = False  # before the person was enrolled: nothing expected


@dataclass
class Summary:
    worked: int = 0
    expected: int = 0
    missing: int = 0
    overtime: int = 0
    late_days: int = 0
    late_min: int = 0
    early_days: int = 0
    absent_days: int = 0
    leave_days: int = 0
    incomplete_days: int = 0
    present_days: int = 0
    days: list[DayRow] = field(default_factory=list)

    def totals(self) -> dict:
        return {k: getattr(self, k) for k in ("worked", "expected", "missing", "overtime", "late_days", "late_min",
                                              "early_days", "absent_days", "leave_days", "incomplete_days", "present_days")}


def month_days(month: str) -> list[date]:
    y, m = (int(x) for x in month.split("-"))
    return [date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)]


def overlap(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> int:
    return max(0, int((min(a1, b1) - max(a0, b0)).total_seconds() // 60))


def compute_day(d: date, shift: ShiftInfo | None, rec, now: datetime, since: date | None = None) -> DayRow:
    """One day of one person. ``rec`` is the stored AttendanceDay or None; ``since`` is when they joined."""
    # Before someone was enrolled nothing is expected of them, unless a day was recorded for them anyway.
    known = rec is not None and (rec.first_seen is not None or bool(rec.status))
    scheduled = shift is not None and shift.works(d) and (since is None or d >= since or known)
    row = DayRow(day=d.isoformat(), weekday=d.weekday(), scheduled=scheduled,
                 before_start=since is not None and d < since and not known)
    first = rec.first_seen if rec is not None else None
    last = rec.last_seen if rec is not None else None
    if rec is not None:
        row.status, row.manual, row.note = rec.status or "", bool(rec.manual), rec.note or ""
    if first is not None:
        row.first = first.strftime("%H:%M")
    if last is not None:
        row.last = last.strftime("%H:%M")
        row.last_next_day = first is not None and last.date() > first.date()
    if row.status in LEAVE_STATUSES:
        return row  # leave, sick, holiday: nothing expected, nothing missed
    win = shift.window(d) if scheduled else None
    if win is not None:
        row.expected = shift.expected_min
        if now < win[1]:
            row.pending = True  # today's shift is not over: nothing is counted as missed yet
    if first is None:
        if win is not None and not row.pending:
            row.absent, row.missing = True, row.expected
        if row.pending:
            row.expected = 0
        return row
    if last is None or last <= first:
        row.incomplete = not row.pending
        last = first
    span = int((last - first).total_seconds() // 60)
    if win is None:
        row.worked = row.overtime = span
        return row
    inside = overlap(first, last, win[0], win[1])
    brk = min(shift.break_min, inside)
    row.worked = max(0, span - brk)
    row.overtime = max(0, span - inside)
    delay = int((first - win[0]).total_seconds() // 60)
    row.late = delay if delay > shift.grace_min else 0  # past the grace time, the whole delay counts
    if not row.pending and not row.incomplete and last < win[1]:
        gap = int((win[1] - last).total_seconds() // 60)
        row.early = gap if gap > shift.grace_min else 0
    if row.pending:
        row.expected = 0
        return row
    row.missing = max(0, row.expected - max(0, inside - brk))
    return row


def summarize(month: str, shift: ShiftInfo | None, records: dict[str, object], now: datetime,
              since: date | None = None) -> Summary:
    s = Summary()
    for d in month_days(month):
        if d > now.date():
            break
        row = compute_day(d, shift, records.get(d.isoformat()), now, since)
        s.days.append(row)
        if not row.pending:
            # Today's shift is still going: its hours join the totals when it ends. Counting them now
            # made "worked" larger than "expected minus missing plus overtime" in the middle of a day.
            s.worked += row.worked
            s.overtime += row.overtime
        s.expected += row.expected
        s.missing += row.missing
        if row.late:
            s.late_days += 1
            s.late_min += row.late
        s.early_days += 1 if row.early else 0
        s.absent_days += 1 if row.absent else 0
        s.leave_days += 1 if row.status in LEAVE_STATUSES else 0
        s.incomplete_days += 1 if row.incomplete else 0
        s.present_days += 1 if row.first else 0
    return s


# ------------------------------------------------------------------------------------- Excel
LABELS = {
    "en": ("Staff attendance", "Name", "Shift", "Worked (h)", "Expected (h)", "Missing (h)", "Overtime (h)",
           "Late (days)", "Late (min)", "Left early (days)", "Absent (days)", "Leave (days)", "Exit not seen (days)",
           "Date", "Arrived", "Left", "Status", "Note", "Day", ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
           {"leave": "Leave", "sick": "Sick", "holiday": "Holiday", "absent": "Absent", "incomplete": "Exit not seen"}),
    "ru": ("Учёт рабочего времени", "Имя", "Смена", "Отработано (ч)", "По графику (ч)", "Недоработка (ч)", "Сверхурочно (ч)",
           "Опоздания (дн)", "Опоздания (мин)", "Ранний уход (дн)", "Прогулы (дн)", "Отпуск (дн)", "Уход не виден (дн)",
           "Дата", "Пришёл", "Ушёл", "Статус", "Примечание", "День", ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"),
           {"leave": "Отпуск", "sick": "Больничный", "holiday": "Праздник", "absent": "Прогул", "incomplete": "Уход не виден"}),
    "tk": ("Işgärleriň iş wagty", "Ady", "Smena", "Işlenen (sag)", "Tertip boýunça (sag)", "Kem (sag)", "Artyk (sag)",
           "Gijä galmak (gün)", "Gijä galmak (min)", "Ir gitmek (gün)", "Gelmedik (gün)", "Rugsat (gün)", "Gidişi görülmedi (gün)",
           "Sene", "Geldi", "Gitdi", "Ýagdaýy", "Bellik", "Gün", ("Db", "Sb", "Çb", "Pb", "An", "Şb", "Ýb"),
           {"leave": "Rugsat", "sick": "Kesel", "holiday": "Baýramçylyk", "absent": "Gelmedi", "incomplete": "Gidişi görülmedi"}),
    "tr": ("Personel devam raporu", "Ad soyad", "Vardiya", "Çalışılan (saat)", "Olması gereken (saat)", "Eksik (saat)",
           "Fazla mesai (saat)", "Geç kalma (gün)", "Geç kalma (dk)", "Erken çıkış (gün)", "Gelmediği gün", "İzinli (gün)",
           "Çıkışı görülmedi (gün)", "Tarih", "Geliş", "Çıkış", "Durum", "Not", "Gün", ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"),
           {"leave": "İzinli", "sick": "Raporlu", "holiday": "Tatil", "absent": "Gelmedi", "incomplete": "Çıkışı görülmedi"}),
}


def workbook(month: str, people: list[tuple[str, str, Summary]], lang: str = "en") -> bytes:
    """The month as an Excel file: a summary sheet, then one sheet per person with every day."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    L = LABELS.get(lang, LABELS["en"])
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0E5566")
    hours = lambda m: round(m / 60, 2)  # noqa: E731

    def header(ws, cols):
        ws.append(cols)
        for c in ws[ws.max_row]:
            c.font, c.fill, c.alignment = head_font, head_fill, Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[ws.max_row].height = 32

    wb = Workbook()
    ws = wb.active
    ws.title = month
    ws.append([f"{L[0]} — {month}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    header(ws, list(L[1:13]))
    for name, shift, s in people:
        ws.append([name, shift, hours(s.worked), hours(s.expected), hours(s.missing), hours(s.overtime), s.late_days,
                   s.late_min, s.early_days, s.absent_days, s.leave_days, s.incomplete_days])
    for i, w in enumerate((28, 18, 12, 12, 12, 12, 11, 11, 11, 11, 11, 13), start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B4"
    used: set[str] = {month}
    for name, shift, s in people:
        title = "".join(ch for ch in name if ch not in '[]:*?/\\')[:28] or "?"
        base, n = title, 2
        while title in used:
            title, n = f"{base[:25]} {n}", n + 1
        used.add(title)
        sh = wb.create_sheet(title)
        sh.append([name, shift])
        sh["A1"].font = Font(bold=True, size=13)
        sh.append([])
        header(sh, [L[13], L[18], L[14], L[15], L[3], L[4], L[5], L[6], L[8], L[16], L[17]])
        for r in s.days:
            state = L[20].get(r.status) or (L[20]["absent"] if r.absent else L[20]["incomplete"] if r.incomplete else "")
            sh.append([r.day, L[19][r.weekday], r.first, (r.last + " (+1)") if r.last_next_day else r.last,
                       hours(r.worked), hours(r.expected), hours(r.missing), hours(r.overtime), r.late or "", state, r.note])
        for i, w in enumerate((12, 7, 9, 11, 12, 12, 12, 12, 11, 16, 30), start=1):
            sh.column_dimensions[get_column_letter(i)].width = w
        sh.freeze_panes = "A4"
    out = BytesIO()
    wb.save(out)
    return out.getvalue()
