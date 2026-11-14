"""Market: follow a visitor from the sales floor to the exit.

Each camera belongs to a zone, and a zone has a kind: sales floor, checkout or exit.
A visitor who was on the sales floor and then turns up at an exit without having been
seen at a checkout in between raises ``exit_no_checkout``. Visitors are told apart by
their face (a known person, or the number the engine gives an unknown face), so the
rule needs cameras that see faces at the checkout and at the exit.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass
class Visit:
    last: float = 0.0
    sales: float = 0.0       # last time on the sales floor during this visit
    checkout: float = 0.0    # last time at a checkout during this visit
    left: float = 0.0        # last time at an exit
    alerted: bool = False


class Visits:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._visits: dict[str, Visit] = {}

    def seen(self, who: str, kind: str, now: float, minutes: int = 180, has_checkout: bool = True) -> bool:
        """Note where a visitor is. True when this sighting is an exit without a checkout."""
        if kind not in ("sales", "checkout", "exit"):
            return False
        with self._lock:
            v = self._visits.get(who)
            if v is None or now - v.last > minutes * 60:
                v = self._visits[who] = Visit()
            v.last = now
            if len(self._visits) > 20000:
                cut = now - minutes * 60
                self._visits = {k: x for k, x in self._visits.items() if x.last >= cut}
            if kind == "sales":
                if v.left and now - v.left > 60:  # came back in after leaving: a new visit begins
                    v.checkout, v.alerted, v.left = 0.0, False, 0.0
                v.sales = now
                return False
            if kind == "checkout":
                v.checkout = now
                return False
            v.left = now
            if has_checkout and v.sales and not v.checkout and not v.alerted:
                v.alerted = True
                return True
            return False

    def forget(self) -> None:
        with self._lock:
            self._visits.clear()
