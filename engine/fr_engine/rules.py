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


# What a zone can be, per kind of site. The site type is chosen once, at setup.
MARKET_KINDS = ("normal", "sales", "checkout", "exit")
HOTEL_KINDS = ("normal", "guests", "vip", "staff")
# Hotel: which categories of people belong in a zone of each kind.
HOTEL_ENTRY = {"guests": {"guest", "vip", "staff"}, "vip": {"vip", "staff"}, "staff": {"staff"}}


def kinds_for(site_mode: str) -> tuple[str, ...]:
    return MARKET_KINDS if site_mode == "market" else HOTEL_KINDS


def entry_rule(site_mode: str, zone: ZoneInfo) -> set[str] | None:
    """The categories that may be in a zone, or None when the zone is open to everyone.

    Anyone can additionally be allowed into single zones in their own profile.
    """
    if zone.restricted:
        return {"staff"}
    if site_mode == "hotel":
        return HOTEL_ENTRY.get(zone.kind)
    return None


def evaluate(site_mode: str, state: str, person: PersonInfo | None, zone: ZoneInfo,
             seconds_in_view: float, now: datetime, alert_unknown_everywhere: bool = False) -> list[str]:
    """Return the rule names violated by one tracked person right now."""
    alerts: list[str] = []
    allowed = entry_rule(site_mode, zone)
    if state == RECOGNIZED and person is not None:
        if person.watchlist or person.category == "watchlist":
            alerts.append(WATCHLIST)
        if person.valid_until is not None and now > person.valid_until:
            alerts.append(EXPIRED)
        if allowed is not None and person.category not in allowed and (zone.id not in person.allowed_zones):
            alerts.append(UNAUTHORIZED_ZONE)
    elif state == UNKNOWN:
        if allowed is not None:
            alerts.append(UNKNOWN_RESTRICTED)
        elif alert_unknown_everywhere:
            alerts.append(UNKNOWN_PERSON)
    is_staff = state == RECOGNIZED and person is not None and person.category == "staff"
    if site_mode == "market" and zone.dwell_limit_s > 0 and seconds_in_view >= zone.dwell_limit_s and not is_staff:
        alerts.append(DWELL)
    return alerts
