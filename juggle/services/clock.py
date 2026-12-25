"""Dates and times in the user's own timezone."""
from datetime import datetime, timedelta
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@cache
def timezones():
    return available_timezones()


def current_time(zone):
    """Kept separate so tests can set the clock."""
    return datetime.now(ZoneInfo(zone)).replace(tzinfo=None)


def local_now(user):
    return current_time(user.profile.timezone if user.profile else "UTC")


def monday_of(day):
    return day - timedelta(days=day.weekday())


def to_minutes(value):
    return value.hour * 60 + value.minute


def format_minute(minute):
    """540 -> '09:00'. End of day shows as 24:00."""
    return f"{minute // 60:02d}:{minute % 60:02d}"


def format_duration(minutes):
    hours, rest = divmod(int(minutes or 0), 60)
    if hours and rest:
        return f"{hours}h {rest}m"
    return f"{hours}h" if hours or not rest else f"{rest}m"
