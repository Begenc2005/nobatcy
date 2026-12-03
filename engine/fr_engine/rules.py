"""Site rules that turn recognition results into alerts.

Hotel:  people where they are not allowed (restricted zones, expired stays).
Market: watch-listed people entering, staff-only zones, lingering in a zone,
        leaving without passing a checkout (``journey``) and hiding gestures (``gesture``).
Bank:   who may be behind the counter, in the private-banking rooms and in the vault; lingering
        (at the cash machines, for instance); watch-listed people.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .voting import RECOGNIZED, UNIDENTIFIED, UNKNOWN

WATCHLIST = "watchlist"
UNAUTHORIZED_ZONE = "unauthorized_zone"
UNKNOWN_RESTRICTED = "unknown_in_restricted"
UNIDENTIFIED_RESTRICTED = "unidentified_in_restricted"  # in a closed zone, face never seen clearly
UNKNOWN_PERSON = "unknown_person"
EXPIRED = "expired_access"
DWELL = "dwell"
EXIT_NO_CHECKOUT = "exit_no_checkout"
CONCEALMENT = "concealment"

# When one sighting breaks several rules at once, only the most serious is written as an event
# (the live view still shows all of them): first in this list wins.
PRIORITY = (WATCHLIST, UNKNOWN_RESTRICTED, UNIDENTIFIED_RESTRICTED, UNAUTHORIZED_ZONE, EXPIRED, EXIT_NO_CHECKOUT, CONCEALMENT, DWELL, UNKNOWN_PERSON)


def most_serious(names: list[str]) -> str | None:
    return min(names, key=lambda r: PRIORITY.index(r) if r in PRIORITY else len(PRIORITY), default=None)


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
    shift_id: int | None = None


SITE_MODES = ("hotel", "market", "bank")

# The kinds of people each kind of site keeps. Some are shared, each has its own.
CATEGORIES = {
    "hotel": ("guest", "staff", "vip", "visitor", "supplier", "watchlist"),
    "market": ("customer", "vip", "staff", "supplier", "watchlist"),
    "bank": ("customer", "vip", "staff", "security", "visitor", "supplier", "watchlist"),
}
ALL_CATEGORIES = tuple(dict.fromkeys(c for cs in CATEGORIES.values() for c in cs))
# Whose arrivals and departures are kept for the staff attendance report.
WORKFORCE = ("staff", "security")

# What a zone can be, per kind of site. The site type is chosen once, at setup.
MARKET_KINDS = ("normal", "sales", "checkout", "exit")
HOTEL_KINDS = ("normal", "guests", "vip", "staff")
BANK_KINDS = ("normal", "vip", "staff", "vault")
# Which categories of people belong in a zone of each kind. A vault admits no category at all:
# only the people allowed into it one by one, in their own profile.
HOTEL_ENTRY = {"guests": {"guest", "vip", "staff"}, "vip": {"vip", "staff"}, "staff": {"staff"}}
BANK_ENTRY = {"vip": {"vip", "staff", "security"}, "staff": {"staff", "security"}, "vault": set()}


def categories_for(site_mode: str) -> tuple[str, ...]:
    return CATEGORIES.get(site_mode, CATEGORIES["hotel"])


def kinds_for(site_mode: str) -> tuple[str, ...]:
    return {"market": MARKET_KINDS, "bank": BANK_KINDS}.get(site_mode, HOTEL_KINDS)


def entry_rule(site_mode: str, zone: ZoneInfo) -> set[str] | None:
    """The categories that may be in a zone, or None when the zone is open to everyone.

    Anyone can additionally be allowed into single zones in their own profile.
    """
    if zone.restricted:
        return {"staff", "security"} if site_mode == "bank" else {"staff"}
    if site_mode == "hotel":
        return HOTEL_ENTRY.get(zone.kind)
    if site_mode == "bank":
        return BANK_ENTRY.get(zone.kind)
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
    elif state == UNIDENTIFIED and allowed is not None:
        # Elsewhere someone whose face never showed is not alerted: a lobby is full of people seen from behind.
        alerts.append(UNIDENTIFIED_RESTRICTED)
    is_staff = state == RECOGNIZED and person is not None and person.category in WORKFORCE
    if zone.dwell_limit_s > 0 and seconds_in_view >= zone.dwell_limit_s and not is_staff:
        alerts.append(DWELL)
    return alerts
