"""Machine-readable zone parser for passports (TD3) and ID cards (TD1, TD2).

Passport readers that behave like a keyboard or a serial device deliver these
lines as plain text; the console forwards them here and fills the form.
"""
from __future__ import annotations

import re

_WEIGHTS = (7, 3, 1)


def _value(ch: str) -> int:
    if ch.isdigit():
        return int(ch)
    if ch == "<":
        return 0
    return ord(ch) - 55  # A=10 .. Z=35


def check_digit(field: str) -> str:
    return str(sum(_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(field)) % 10)


def _ok(field: str, digit: str) -> bool:
    return digit == check_digit(field) or (digit == "<" and set(field) <= {"<"})


def _date(yymmdd: str, future: bool) -> str:
    if not re.fullmatch(r"\d{6}", yymmdd):
        return ""
    yy, mm, dd = int(yymmdd[:2]), yymmdd[2:4], yymmdd[4:6]
    from datetime import date

    now = date.today().year % 100
    century = 2000 if (future or yy <= now) else 1900
    return f"{century + yy:04d}-{mm}-{dd}"


def _names(field: str) -> tuple[str, str]:
    surname, _, given = field.partition("<<")
    clean = lambda s: " ".join(p for p in s.replace("<", " ").split())  # noqa: E731
    return clean(surname).title(), clean(given).title()


def _lines(text: str) -> list[str]:
    out = []
    for raw in re.split(r"[\r\n]+", text.upper()):
        s = re.sub(r"[^A-Z0-9<]", "", raw.replace(" ", ""))
        if len(s) >= 28:
            out.append(s)
    if len(out) == 1:  # some readers send everything on one line
        s = out[0]
        for n, w in ((2, 44), (3, 30), (2, 36)):
            if len(s) == n * w:
                return [s[i * w:(i + 1) * w] for i in range(n)]
    return out


def parse(text: str) -> dict:
    """Return the fields of an MRZ, with ``valid`` telling whether all check digits pass."""
    ls = _lines(text)
    if len(ls) >= 2 and len(ls[-2]) == 44 and len(ls[-1]) == 44:
        a, b = ls[-2], ls[-1]
        surname, given = _names(a[5:44])
        checks = [_ok(b[0:9], b[9]), _ok(b[13:19], b[19]), _ok(b[21:27], b[27]),
                  _ok(b[0:10] + b[13:20] + b[21:43], b[43])]
        return _result("TD3", a[0], a[2:5], surname, given, b[0:9], b[10:13], b[13:19], b[20], b[21:27], checks)
    if len(ls) >= 3 and all(len(x) == 30 for x in ls[-3:]):
        a, b, c = ls[-3:]
        surname, given = _names(c)
        checks = [_ok(a[5:14], a[14]), _ok(b[0:6], b[6]), _ok(b[8:14], b[14]),
                  _ok(a[5:30] + b[0:7] + b[8:15] + b[18:29], b[29])]
        return _result("TD1", a[0], a[2:5], surname, given, a[5:14], b[15:18], b[0:6], b[7], b[8:14], checks)
    if len(ls) >= 2 and len(ls[-2]) == 36 and len(ls[-1]) == 36:
        a, b = ls[-2], ls[-1]
        surname, given = _names(a[5:36])
        checks = [_ok(b[0:9], b[9]), _ok(b[13:19], b[19]), _ok(b[21:27], b[27]),
                  _ok(b[0:10] + b[13:20] + b[21:35], b[35])]
        return _result("TD2", a[0], a[2:5], surname, given, b[0:9], b[10:13], b[13:19], b[20], b[21:27], checks)
    return {"ok": False, "valid": False, "error": "not_mrz"}


def _result(fmt, doc_type, country, surname, given, number, nationality, birth, sex, expiry, checks) -> dict:
    return {
        "ok": True,
        "valid": all(checks),
        "format": fmt,
        "document_type": doc_type,
        "issuing_country": country.replace("<", ""),
        "surname": surname,
        "given_names": given,
        "full_name": f"{given} {surname}".strip(),
        "doc_number": number.replace("<", ""),
        "nationality": nationality.replace("<", ""),
        "birth_date": _date(birth, future=False),
        "sex": sex if sex in "MF" else "",
        "expiry_date": _date(expiry, future=True),
    }
