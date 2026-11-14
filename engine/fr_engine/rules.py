"""Site rules that turn recognition results into alerts.

Hotel:  people where they are not allowed (restricted zones, expired stays).
Market: watch-listed people entering, staff-only zones, lingering in a zone,
        leaving without passing a checkout (``journey``) and hiding gestures (``gesture``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .voting import RECOGNIZED, UNKNOWN

WATCHLIST = "watchlist"
UNAUTHORIZED_ZONE = "unauthorized_zone"
UNKNOWN_RESTRICTED = "unknown_in_restricted"
UNKNOWN_PERSON = "unknown_person"
EXPIRED = "expired_access"
DWELL = "dwell"
EXIT_NO_CHECKOUT = "exit_no_checkout"
CONCEALMENT = "concealment"


@dataclass
class ZoneInfo:
    id: int | None = None
    name: str = ""
    restricted: bool = False
    dwell_limit_s: int = 0
    kind: str = "normal"


@dataclass
class PersonInfo:
    id: int
    name: str
    category: str = "guest"
    watchlist: bool = False
    allowed_zones: tuple[int, ...] = ()
    valid_until: datetime | None = None


def evaluate(site_mode: str, state: str, person: PersonInfo | None, zone: ZoneInfo,
             seconds_in_view: float, now: datetime, alert_unknown_everywhere: bool = False) -> list[str]:
    """Return the rule names violated by one tracked person right now."""
    alerts: list[str] = []
    if state == RECOGNIZED and person is not None:
        if person.watchlist or person.category == "watchlist":
            alerts.append(WATCHLIST)
        if person.valid_until is not None and now > person.valid_until:
            alerts.append(EXPIRED)
        if zone.restricted and person.category != "staff" and (zone.id not in person.allowed_zones):
            alerts.append(UNAUTHORIZED_ZONE)
    elif state == UNKNOWN:
        if zone.restricted:
            alerts.append(UNKNOWN_RESTRICTED)
        elif alert_unknown_everywhere:
            alerts.append(UNKNOWN_PERSON)
    is_staff = state == RECOGNIZED and person is not None and person.category == "staff"
    if site_mode == "market" and zone.dwell_limit_s > 0 and seconds_in_view >= zone.dwell_limit_s and not is_staff:
        alerts.append(DWELL)
    return alerts
