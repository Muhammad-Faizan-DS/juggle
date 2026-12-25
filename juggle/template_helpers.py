"""Filters and shared values available in every template."""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from flask import g, request
from sqlalchemy import func, select

from .extensions import db
from .models import Notification
from .resources import grouped_resources
from .services import rewards
from .services.clock import WEEKDAYS, format_duration, format_minute, local_now


ROLE_ICONS = {
    "Personal": "home", "Student": "book", "Freelancer / agency": "briefcase",
    "Creator": "camera", "Job seeker": "search", "Teacher / tutor": "board",
    "Volunteer / community leader": "heart",
}
RESOURCE_ICONS = {
    "roles": "star", "goals": "target", "targets": "chart", "tasks": "check", "projects": "box",
    "milestones": "flag", "recurring": "loop", "dependencies": "link", "time-entries": "clock",
    "commitments": "week", "routines": "loop", "steps": "list", "routine-logs": "check",
    "availability": "sun", "rules": "sliders", "check-ins": "face", "accounts": "me",
    "slots": "clock", "pillars": "chat", "ideas": "bulb", "content": "camera", "posts": "horn",
    "metrics": "chart",
}
OPTION_ICONS = {
    "Morning": "sunrise", "Afternoon": "sun", "Evening": "moon", "Daily": "loop",
    "Weekdays": "briefcase", "Weekends": "home", "Open": "clock", "Done": "check",
    "Canceled": "close", "Active": "play", "Paused": "pause", "Finished": "check",
    "Reached": "flag", "Dropped": "close", "Draft": "pencil", "Ready": "check",
    "Scheduled": "clock", "Published": "horn", "30 minutes": "clock", "45 minutes": "clock",
    "1 hour": "clock", "1.5 hours": "clock",
}


def show_value(value):
    """Readable text for any value shown in a table."""
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return f"{value:%a %d %b, %H:%M}"
    if isinstance(value, date):
        return f"{value:%d %b %Y}"
    if isinstance(value, time):
        return f"{value:%H:%M}"
    return str(value)


def cell(record, column):
    value = getattr(record, column)
    if column == "weekday":
        return WEEKDAYS[value]
    if column in ("kind", "stage", "status", "period", "days"):
        return value.replace("_", " ").capitalize()
    if column.endswith("minutes") and value is not None:
        return format_duration(value)
    return show_value(value)


def column_icon(column):
    """Icon that can stand in for a column's name, or None if the name is needed."""
    if column.endswith(("_date", "_on", "_at")) or column == "weekday":
        return "week"
    if column.endswith(("minutes", "_time")):
        return "clock"
    return None


def role_icon(role):
    """Icon for a role pack or for a role made from one."""
    pack = getattr(role, "pack", role)
    return ROLE_ICONS.get(pack.name if pack else "", "star")


def block_icon(block):
    return "clock" if block.kind == "busy" else role_icon(block.user_role)


def sleeps(day, today):
    """Count days the way people picture them."""
    days = (day - today).days
    if days < 0:
        return "Late"
    return {0: "Today", 1: "1 sleep"}.get(days, f"{days} sleeps")


def my_time(value):
    """Saved times are in UTC. Show them on the user's own clock."""
    zone = g.user.profile.timezone if g.user.profile else "UTC"
    return value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def shared_values():
    user = g.get("user")
    unread = 0
    if user:
        unread = db.session.scalar(
            select(func.count()).select_from(Notification).where(
                Notification.user_id == user.id, Notification.is_read.is_(False)
            )
        )
    theme = request.cookies.get("theme")
    return {
        "current_user": user,
        "unread_count": unread,
        "score": rewards.summary(user, local_now(user).date()) if user else None,
        "theme": theme if theme in ("light", "dark") else "auto",
        "resource_groups": grouped_resources(user) if user else {},
        "role_looks": {
            role.name: (role_icon(role), role.color) for role in user.life_roles
        } if user else {},
    }


def register_template_helpers(app):
    app.add_template_filter(role_icon)
    app.add_template_filter(block_icon)
    app.add_template_filter(sleeps)
    app.add_template_filter(my_time)
    app.jinja_env.globals.update(OPTION_ICONS=OPTION_ICONS, RESOURCE_ICONS=RESOURCE_ICONS)
    app.add_template_filter(column_icon)
    app.add_template_filter(show_value, "show")
    app.add_template_filter(cell, "cell")
    app.add_template_filter(format_minute, "clock")
    app.add_template_filter(format_duration, "duration")
    app.context_processor(shared_values)
