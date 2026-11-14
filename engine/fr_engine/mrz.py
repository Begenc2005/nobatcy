"""Machine-readable zone parser for passports (TD3) and ID cards (TD1, TD2).

Passport readers that behave like a keyboard or a serial device deliver these
lines as plain text; the console forwards them here and fills the form.
"""
from __future__ import annotations

import re
from datetime import date
from itertools import combinations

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
    """ISO date, or "" when the six digits are not a real calendar day."""
    if not re.fullmatch(r"\d{6}", yymmdd):
        return ""
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    now = date.today().year % 100
    # Birth dates lie in the past; an expiry date may lie up to 50 years ahead (or behind, on an old document).
    century = 2000 if yy <= (now + 50 if future else now) else 1900
    try:
        return date(century + yy, mm, dd).isoformat()
    except ValueError:
        return ""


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
        checks = [_ok(b[0:9], b[9]), _ok(b[13:19], b[19]), _ok(b[21:27], b[27])]
        if a[0] == "V":  # a visa (MRV-A) has no overall check digit
            return _result("MRVA", a[0], a[2:5], surname, given, b[0:9], b[10:13], b[13:19], b[20], b[21:27], checks)
        checks += [_ok(b[28:42], b[42]), _ok(b[0:10] + b[13:20] + b[21:43], b[43])]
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
        checks = [_ok(b[0:9], b[9]), _ok(b[13:19], b[19]), _ok(b[21:27], b[27])]
        if a[0] == "V":  # visa (MRV-B)
            return _result("MRVB", a[0], a[2:5], surname, given, b[0:9], b[10:13], b[13:19], b[20], b[21:27], checks)
        checks.append(_ok(b[0:10] + b[13:20] + b[21:35], b[35]))
        return _result("TD2", a[0], a[2:5], surname, given, b[0:9], b[10:13], b[13:19], b[20], b[21:27], checks)
    return {"ok": False, "valid": False, "error": "not_mrz"}


def _result(fmt, doc_type, country, surname, given, number, nationality, birth, sex, expiry, checks) -> dict:
    birth_iso, expiry_iso = _date(birth, future=False), _date(expiry, future=True)
    return {
        "ok": True,
        # A date that is not a calendar day is a misread even when its check digit happens to fit.
        "valid": all(checks) and bool(birth_iso) and (bool(expiry_iso) or set(expiry) <= {"<"}),
        "expired": bool(expiry_iso) and expiry_iso < date.today().isoformat(),
        "format": fmt,
        "document_type": doc_type,
        "issuing_country": country.replace("<", ""),
        "surname": surname,
        "given_names": given,
        "full_name": f"{given} {surname}".strip(),
        "doc_number": number.replace("<", ""),
        "nationality": nationality.replace("<", ""),
        "birth_date": birth_iso,
        "sex": sex if sex in "MF" else "",
        "expiry_date": expiry_iso,
    }


# ----------------------------------------------------------------- text read from a picture
# Optical reading makes mistakes a reader device does not: a filler "<" is dropped, doubled or
# taken for a letter, and look-alike characters are swapped (O/0, I/1, S/5 ...). The layout says
# which positions hold letters and which hold digits, and the check digits tell a right repair
# from a wrong one, so most of these mistakes can be undone safely.
_TO_DIGIT = str.maketrans("OQDILZSBG", "000112586")
_TO_ALPHA = str.maketrans("0125868", "OIZSBGB")
_SWAPS = {"O": "0", "Q": "0", "D": "0", "0": "OD", "I": "1", "L": "1", "1": "I", "Z": "2", "2": "Z", "S": "5",
          "5": "S", "B": "8", "8": "B", "G": "6", "6": "G", "<": "", "K": "<", "C": "<", "E": "<", "X": "<"}
# A = letters or filler, N = digits, X = anything, S = sex, C = check digit that may be a filler.
_LAYOUT = {
    "TD3": ("AAAAA" + "A" * 39, "XXXXXXXXXNAAANNNNNNNSNNNNNNN" + "X" * 14 + "CN"),
    "TD2": ("AAAAA" + "A" * 31, "XXXXXXXXXNAAANNNNNNNSNNNNNNN" + "X" * 7 + "N"),
    "TD1": ("AXAAAXXXXXXXXXN" + "X" * 15, "NNNNNNNSNNNNNNNAAA" + "X" * 11 + "N", "A" * 30),
}
# (line, start, end, line of the digit, position of the digit) for every checked field.
_CHECKED = {
    "TD3": ((1, 0, 9, 1, 9), (1, 13, 19, 1, 19), (1, 21, 27, 1, 27), (1, 28, 42, 1, 42)),
    "TD2": ((1, 0, 9, 1, 9), (1, 13, 19, 1, 19), (1, 21, 27, 1, 27)),
    "TD1": ((0, 5, 14, 0, 14), (1, 0, 6, 1, 6), (1, 8, 14, 1, 14)),
}


def _fit(s: str, n: int, tail: int = 0) -> str:
    """Bring a line to its exact length by lengthening or shortening a run of fillers only.

    ``tail`` characters at the end (check digits) keep their place.
    """
    if len(s) == n:
        return s
    body, end = (s[:-tail], s[-tail:]) if tail and len(s) > tail else (s, "")
    need = n - len(s)
    if need > 0:
        if tail and not body.endswith("<"):
            runs = [(m.end() - m.start(), m.start()) for m in re.finditer(r"<+", body)]
            if runs:
                _, at = max(runs)
                return body[:at] + "<" * need + body[at:] + end
        return body + "<" * need + end
    over = -need
    while over > 0:
        runs = [(m.end() - m.start(), m.start()) for m in re.finditer(r"<+", body)]
        if not runs or max(runs)[0] < 2:
            break
        size, at = max(runs)
        cut = min(size - 1, over)
        body = body[:at] + body[at + cut:]
        over -= cut
    out = body + end
    return out[:n] if over > 0 else out


def _typed(line: str, layout: str) -> str:
    out = []
    for ch, kind in zip(line, layout):
        if kind == "N" or (kind == "C" and ch != "<"):
            ch = ch.translate(_TO_DIGIT)
        elif kind == "A":
            ch = ch.translate(_TO_ALPHA)
        elif kind == "S":
            ch = {"H": "M", "N": "M", "P": "F", "E": "F", "K": "<", "C": "<"}.get(ch, ch)
        out.append(ch)
    return "".join(out)


def _names_line(line: str, start: int) -> str:
    """Nothing but fillers may follow the names: letters seen after three fillers are misread fillers."""
    head, names = line[:start], line[start:]
    m = re.search(r"<<<", names)
    if m:
        names = names[:m.start()] + "<" * (len(names) - m.start())
    return head + names


def _repair_field(lines: list[str], spec: tuple) -> bool:
    """Make one checked field agree with its check digit by undoing look-alike misreads.

    Misreads towards the wrong kind of character are tried first: a letter O among digits is far
    more often a misread 0 than the other way round. Up to three such characters may change at
    once. A repair is taken only when it is the single smallest one that satisfies the digit.
    """
    li, a, b, di, dp = spec
    field, digit = lines[li][a:b], lines[di][dp]
    if _ok(field, digit):
        return True
    core = field.replace("<", "")
    mostly_digits = sum(c.isdigit() for c in core) >= len(core) / 2
    table = _TO_DIGIT if mostly_digits else _TO_ALPHA
    spots = [i for i, ch in enumerate(field) if ch.translate(table) != ch]
    for size in (1, 2, 3):
        fixes = set()
        for combo in combinations(spots, size):
            cand = "".join(ch.translate(table) if i in combo else ch for i, ch in enumerate(field))
            if _ok(cand, digit):
                fixes.add(cand)
        if len(fixes) == 1:
            lines[li] = lines[li][:a] + fixes.pop() + lines[li][b:]
            return True
        if fixes:
            return False  # more than one way to satisfy the digit: do not guess
    fixes = set()
    for i, ch in enumerate(field):
        for alt in _SWAPS.get(ch, ""):
            cand = field[:i] + alt + field[i + 1:]
            if _ok(cand, digit):
                fixes.add(cand)
    if len(fixes) == 1:
        lines[li] = lines[li][:a] + fixes.pop() + lines[li][b:]
        return True
    return False


def parse_ocr(raw_lines: list[str]) -> dict:
    """Parse MRZ lines that were read from a picture, repairing what can be repaired with certainty."""
    ls = [re.sub(r"[^A-Z0-9<]", "", x.upper().replace("«", "<").replace(" ", "")) for x in raw_lines]
    ls = [x for x in ls if len(x) >= 20]
    best: dict = {"ok": False, "valid": False, "error": "not_mrz"}
    # The zone is normally the last lines of the page, but a footer may follow it: every run of
    # neighbouring lines is tried, from the bottom up, until one checks out.
    shapes = []
    for end in range(len(ls), 1, -1):
        if end >= 3 and all(26 <= len(x) <= 34 for x in ls[end - 3:end]):
            shapes.append(("TD1", ls[end - 3:end], 30))
        a, b = ls[end - 2:end]
        if 40 <= len(a) <= 48 or 40 <= len(b) <= 48:
            shapes.append(("TD3", [a, b], 44))
        if 32 <= len(a) <= 39 or 32 <= len(b) <= 39:
            shapes.append(("TD2", [a, b], 36))
    for fmt, src, n in shapes:
        visa = fmt != "TD1" and src[0][:1] == "V"
        if fmt == "TD1":
            lines = [_fit(src[0], n), _fit(src[1], n, tail=1), _fit(src[2], n)]
        else:
            lines = [_fit(src[0], n), _fit(src[1], n, tail=0 if visa else (2 if fmt == "TD3" else 1))]
        if any(len(x) != n for x in lines):
            continue
        layout = _LAYOUT[fmt]
        if visa:
            layout = (layout[0], layout[1][:28] + "X" * (n - 28))
        lines = [_typed(x, lay) for x, lay in zip(lines, layout)]
        lines[0 if fmt != "TD1" else 2] = _names_line(lines[0 if fmt != "TD1" else 2], 5 if fmt != "TD1" else 0)
        before = list(lines)
        for spec in _CHECKED[fmt][:3 if visa else None]:
            _repair_field(lines, spec)
        res = parse("\n".join(lines))
        if res.get("ok"):
            res["mrz"] = lines
            res["corrected"] = lines != before or [x for x in src] != lines
            if res["valid"] or not best.get("ok"):
                best = res
            if res["valid"]:
                break
    return best
