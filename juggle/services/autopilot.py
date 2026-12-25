"""Keeps the plan going without asking the person to plan.

It builds each new week, moves missed work to a free spot, refits the plan when
something changes, and times the work that is happening now.
"""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Plan, TimeEntry, UserRolePack
from . import content_service, plan_service, planner
from .activity import record
from .clock import format_minute, monday_of, to_minutes

TOO_LATE = 15  # with fewer minutes left than this, unstarted work moves on
SHORTEST_START = 5
FORGOTTEN = 15  # minutes past the end after which a timer was probably left running
DAY_END = 24 * 60


def follow(user, now):
    """Bring this week's plan up to date. Returns (version, message or None)."""
    try:
        return catch_up(user, now)
    except IntegrityError:  # another open tab did it a moment earlier
        db.session.rollback()
        return plan_service.current_version(
            plan_service.get_plan(user, monday_of(now.date()))
        ), None


def catch_up(user, now):
    monday = monday_of(now.date())
    version = plan_service.current_version(plan_service.get_plan(user, monday))
    if version is None:
        if not user.life_roles:
            return None, None
        content_service.fill_week(user, monday)
        return plan_service.generate_plan(user, monday), None
    missed = [block for block in plan_service.version_blocks(version) if is_missed(block, now)]
    if not missed:
        return version, None
    return move(user, missed, now, "Moved work that was missed")


def is_missed(block, now):
    if block.kind != "work" or block.status != "planned":
        return False
    if block.day != now.date():
        return block.day < now.date()
    left = block.end_minute - to_minutes(now)
    return block.started_at is None and left < min(TOO_LATE, block.minutes)


def move(user, blocks, now, reason, unavailable=()):
    """Take blocks out of their place and let the planner find new ones."""
    titles = {(block.user_role_id, block.title) for block in blocks}
    for block in blocks:
        block.status, block.started_at = "missed", None
    db.session.flush()
    version = plan_service.generate_plan(
        user, monday_of(now.date()), reason=reason, unavailable=unavailable
    )
    return version, describe_move(titles, version, now)


def describe_move(titles, version, now):
    if len(titles) > 1:
        return f"I moved {len(titles)} things you missed to later."
    role_id, title = next(iter(titles))
    here = (now.date(), to_minutes(now))
    for block in plan_service.version_blocks(version):
        same = (block.user_role_id, block.title) == (role_id, title)
        if same and block.status == "planned" and (block.day, block.start_minute) >= here:
            day = "today" if block.day == now.date() else f"{block.day:%A}"
            return f"“{title}” is now {day} at {format_minute(block.start_minute)}."
    return f"“{title}” does not fit this week, so I let it go for now."


def refresh(user, now, reason):
    """Something in the setup changed, so refit this week and later weeks."""
    content_service.fill_week(user, monday_of(now.date()))
    plans = db.session.scalars(
        select(Plan).where(Plan.user_id == user.id, Plan.week_start >= monday_of(now.date()))
        .order_by(Plan.week_start)
    ).all()
    for plan in plans:
        plan_service.generate_plan(user, plan.week_start, reason=reason)


# --- The work happening now ----------------------------------------------------------


def start(user, block, now, minutes):
    """Start a block now, early or late. Returns False if something else is about to begin."""
    minute = to_minutes(now)
    others = [
        other for other in plan_service.version_blocks(block.plan_version, block.day)
        if other.id != block.id and other.status != "missed"
    ]
    later = [
        other.start_minute for other in others
        if other.start_minute > minute and other.status == "planned"
    ]
    end = min([minute + minutes, DAY_END, *later])
    if end - minute < min(SHORTEST_START, minutes):
        return False
    block.start_minute, block.end_minute, block.started_at = minute, end, now
    make_room(user, block, others, now, f"Started {block.title}")
    return True


def end_early(block, minute):
    """Cut a block off at this minute, or remove it when nothing of it is left."""
    if block.start_minute < minute:
        block.end_minute = minute
    else:
        db.session.delete(block)


def make_room(user, block, others, now, reason):
    """Clear the time that running work takes: busy time ends, finished and waiting work moves."""
    minute, replan = to_minutes(now), False
    for other in others:
        if other.end_minute <= block.start_minute or other.start_minute >= block.end_minute:
            continue
        if other.kind == "busy":
            end_early(other, block.start_minute)
        elif other.status == "done":
            settle(other, block.start_minute)
        elif other.kind == "work":
            replan = True
            if other.start_minute <= minute:  # its time has begun, so the planner would leave it there
                other.status = "missed"
    if replan:
        db.session.flush()
        plan_service.generate_plan(user, monday_of(block.day), reason=reason)
    db.session.commit()


def extend(user, block, now, minutes):
    """Add time to running work and move other work out of the way. Returns a message or None."""
    minute = to_minutes(now)
    if block.started_at is None:
        return "Start it first, then I can add time."
    others = [
        other for other in plan_service.version_blocks(block.plan_version, block.day)
        if other.id != block.id and other.status != "missed"
    ]
    start, end = block.start_minute, block.end_minute
    if minute - end > FORGOTTEN:  # the timer was left running, so do not count the gap
        start = minute - (end - start)
    new_end = min(DAY_END, max(end, minute) + minutes)
    for other in others:
        if other.kind != "work" and minute < other.start_minute < new_end:
            new_end = other.start_minute
            if new_end <= max(end, minute):
                return f"{other.title} starts at {format_minute(new_end)}, so there is no room for more."
    block.start_minute, block.end_minute = start, new_end
    make_room(user, block, others, now, f"More time for {block.title}")
    return None


def finish(block, now):
    """Log the time really spent when the block was timed, or else the planned time."""
    if block.status == "done":
        return
    minute, today = to_minutes(now), block.day == now.date()
    if block.started_at and today:
        block.end_minute = max(block.start_minute + 1, min(block.end_minute, minute))
    minutes = block.minutes
    if today:
        settle(block, minute)
    plan_service.set_block_status(block, "done", minutes)


def settle(block, minute):
    """Show finished work in the latest free time before now, so its later slot is free again."""
    taken = [
        (other.start_minute, other.end_minute)
        for other in plan_service.version_blocks(block.plan_version, block.day)
        if other.id != block.id and other.status != "missed"
    ]
    clash = any(start < block.end_minute and block.start_minute < end for start, end in taken)
    if block.end_minute <= minute and (block.started_at or not clash):
        return
    gaps = planner.subtract([(0, minute)], taken)
    if not gaps:
        return
    roomy = [gap for gap in gaps if gap[1] - gap[0] >= block.minutes]
    start, end = roomy[-1] if roomy else max(gaps, key=lambda gap: gap[1] - gap[0])
    block.start_minute, block.end_minute = max(start, end - block.minutes), end


def finish_task(user, task, now):
    task.status = "done"
    record(user, "finished", f"task: {task}")
    db.session.commit()
    refresh(user, now, f"Finished {task.title}")


# --- What is left --------------------------------------------------------------------


def task_to_confirm(blocks, today, still_open):
    """A task worked on today with no time booked after it. Only the person knows if it is done."""
    booked = {b.task_id for b in blocks if b.status == "planned" and b.day >= today}
    for block in blocks:
        task = block.task
        if (
            block.day == today and block.status == "done" and task and task.status == "open"
            and not task.recurrence and task.id not in booked and task.id not in still_open
        ):
            return task
    return None


def add_time(user, task, now, minutes=60):
    """The task needs longer than expected, so ask the planner for more."""
    spent = sum(entry.minutes for entry in task.time_entries)
    task.estimated_minutes = max(task.estimated_minutes, spent) + minutes
    refresh(user, now, f"More time for {task.title}")


def worked_days(user):
    return set(db.session.scalars(
        select(TimeEntry.spent_on).join(UserRolePack).where(UserRolePack.user_id == user.id)
    ))


def streak(user, today):
    """Days in a row with finished work. Today only counts once something is done."""
    days = worked_days(user)
    day = today if today in days else today - timedelta(days=1)
    count = 0
    while day in days:
        count += 1
        day -= timedelta(days=1)
    return count
