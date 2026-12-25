"""One person's day, read from the database. Now and connected AI apps both use this."""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from ..extensions import db
from ..models import CheckIn, PlatformPost, Routine, RoutineLog, TimeBlock
from ..resources import RESOURCES
from . import autopilot, guide_service, plan_service
from .clock import to_minutes

EXTRA_MINUTES = 10


@dataclass(frozen=True)
class Day:
    step: guide_service.Step
    version: object
    message: str | None  # what the autopilot just moved
    blocks: list
    tomorrow: list
    routines: list
    logged: set
    posts: list
    check_in: CheckIn | None


def check_in_for(user, day):
    return db.session.scalar(
        select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.checked_on == day)
    )


def posts_due(user, day):
    """Posts for today that are not out yet."""
    rows = db.session.scalars(RESOURCES["posts"].query(user).order_by(PlatformPost.scheduled_at))
    return [p for p in rows if p.scheduled_at.date() == day and p.status != "published"]


def look(user, now, still_open=()):
    """Catch the plan up with the clock, then pick the one next step."""
    day = now.date()
    version, message = autopilot.follow(user, now)
    routines = [
        routine for routine in db.session.scalars(
            RESOURCES["routines"].query(user).where(Routine.is_active)
        ) if routine.occurs_on(day)
    ]
    logged = set(
        db.session.scalars(select(RoutineLog.routine_id).where(
            RoutineLog.logged_on == day, RoutineLog.routine_id.in_([r.id for r in routines])
        ))
    )
    week = plan_service.version_blocks(version)
    blocks = [block for block in week if block.day == day]
    tomorrow = [block for block in week if block.day == day + timedelta(days=1)]
    check_in, posts = check_in_for(user, day), posts_due(user, day)
    step = guide_service.next_step(
        now, version, blocks, routines, logged, check_in, posts,
        unsure=autopilot.task_to_confirm(week, day, still_open),
        tomorrow=tomorrow[0] if tomorrow else None,
    )
    return Day(step, version, message, blocks, tomorrow, routines, logged, posts, check_in)


def find_block(user, block_id, now):
    """The person's own work block and why it cannot change now: (block or None, problem or None)."""
    block = db.session.get(TimeBlock, block_id)
    if block is None or block.plan_version.plan.user_id != user.id or block.kind != "work":
        return None, None
    if plan_service.current_version(block.plan_version.plan).id != block.plan_version_id:
        return block, "Your plan just changed. Here is the latest."
    if block.day > now.date():
        return block, "You can do this once the day arrives."
    return block, None


def steer(user, block, action, now):
    """Start the clock, add ten minutes, or find another time. Returns a message or None."""
    minute = to_minutes(now)
    if action == "start" and block.started_at is None:
        minutes = guide_service.session_minutes(block, minute, check_in_for(user, block.day))
        if not autopilot.start(block, now, max(1, minutes)):
            return "Something else starts in a moment, so wait for that."
    elif action == "extend":
        autopilot.extend(block, now, EXTRA_MINUTES)
    elif action == "later":
        busy = [(block.day, minute, max(block.end_minute, minute + 1))]
        _version, message = autopilot.move(user, [block], now, f"Moved {block.title}", busy)
        return message
    return None
