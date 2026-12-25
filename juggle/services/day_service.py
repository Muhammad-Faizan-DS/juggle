"""One person's day, read from the database. Now and connected AI apps both use this."""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from ..extensions import db
from ..models import CheckIn, PlatformPost, Routine, RoutineLog, TimeBlock
from ..resources import RESOURCES
from . import autopilot, guide_service, plan_service
from .clock import format_duration, monday_of, to_minutes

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
        going = next((b for b in blocks_today(user, now) if b.started_at and b.status == "planned"), None)
        if going:
            return f"“{going.title}” is still running. Finish or move it first."
        minutes = guide_service.session_minutes(block, minute, check_in_for(user, block.day))
        if not autopilot.start(user, block, now, max(1, minutes)):
            return "Something else starts in a moment, so wait for that."
    elif action == "extend":
        return autopilot.extend(user, block, now, EXTRA_MINUTES)
    elif action == "later":
        busy = [(block.day, minute, max(block.end_minute, minute + 1))]
        _version, message = autopilot.move(user, [block], now, f"Moved {block.title}", busy)
        return message
    return None


# --- When the day changes ------------------------------------------------------------


def blocks_today(user, now):
    plan = plan_service.get_plan(user, monday_of(now.date()))
    return plan_service.version_blocks(plan_service.current_version(plan), now.date())


def change_day(user, now, reason, start=None, end=None):
    """Refit the week. With times, that part of today stays busy in every later plan too."""
    busy = []
    if start is not None:
        busy = [(now.date(), start, end)]
        for block in blocks_today(user, now):
            begun = block.started_at or block.start_minute < to_minutes(now)
            overlaps = block.start_minute < end and start < block.end_minute
            if block.kind != "work" or block.status != "planned" or not (begun and overlaps):
                continue
            if block.started_at and start > max(to_minutes(now), block.start_minute):
                block.end_minute = start  # keep going until the busy time begins
            else:
                block.status, block.started_at = "missed", None
        db.session.flush()
    plan_service.generate_plan(user, monday_of(now.date()), reason=reason, busy=busy)


def free_again(user, now, block_id=None):
    """End one busy time today, the nearest if none is named, and use the time that comes back.

    Other busy times stay. False if there was nothing to end.
    """
    minute = to_minutes(now)
    block = next((
        b for b in blocks_today(user, now)
        if b.kind == "busy" and b.end_minute > minute and block_id in (None, b.id)
    ), None)
    if block is None:
        return False
    autopilot.end_early(block, minute)
    db.session.flush()
    plan_service.generate_plan(user, monday_of(now.date()), reason="Free again")
    return True


def work_ahead(user, now):
    left = guide_service.progress(blocks_today(user, now))["left"]
    return sum(block.minutes for block in left)


def save_mood(user, now, form):
    """Store how today feels. A tired day gets less work. Returns a message or None."""
    day = now.date()
    mood = check_in_for(user, day) or CheckIn(user_id=user.id, checked_on=day)
    was_tired = plan_service.is_tired(user, day)
    form.populate_obj(mood)
    db.session.add(mood)
    db.session.commit()
    if plan_service.is_tired(user, day) == was_tired or not blocks_today(user, now):
        return None
    before = work_ahead(user, now)
    plan_service.generate_plan(
        user, monday_of(day), reason="More energy" if was_tired else "Low energy"
    )
    change = work_ahead(user, now) - before
    if change < 0 and not was_tired:
        return f"I took {format_duration(-change)} of work off today."
    if change > 0 and was_tired:
        return f"I put {format_duration(change)} of work back into today."
    return None
