"""Stars, streaks and Dollop's juggling tricks.

Everything is counted from work that is already saved, so undoing work also takes its stars back.
"""
from datetime import timedelta

from sqlalchemy import func, select

from ..extensions import db
from ..models import PlatformAccount, PlatformPost, Routine, RoutineLog, Task, TimeEntry, UserRolePack
from . import autopilot

CATCH_STARS = 10  # finished work, a finished task or a published post
HABIT_STARS = 5
# Stars needed, and the trick Dollop learns. The first new one takes three catches.
TRICKS = (
    (0, "First toss"), (30, "The shower"), (100, "Cascade"), (250, "Fountain"),
    (500, "Halo"), (900, "Zigzag"), (1500, "Loop the loop"), (2500, "Infinity"),
)


def count_stars(user):
    def total(model, *conditions, through=()):
        query = select(func.count(model.id))
        for step in through:
            query = query.join(step)
        return query.join(UserRolePack).where(
            UserRolePack.user_id == user.id, *conditions
        ).scalar_subquery()

    catches = (
        total(TimeEntry, TimeEntry.time_block_id.is_not(None))
        + total(Task, Task.status == "done")
        + total(PlatformPost, PlatformPost.status == "published", through=[PlatformAccount])
    )
    habits = total(RoutineLog, through=[Routine])
    return db.session.scalar(select(catches * CATCH_STARS + habits * HABIT_STARS))


def level_for(stars):
    """The highest trick these stars pay for, counting from 1."""
    return sum(stars >= needed for needed, _name in TRICKS)


def summary(user, today):
    """What the header and the win message show."""
    stars = count_stars(user)
    level = level_for(stars)
    start = TRICKS[level - 1][0]
    goal = TRICKS[level][0] if level < len(TRICKS) else None
    return {
        "stars": stars, "level": level, "trick": TRICKS[level - 1][1], "goal": goal,
        "share": (stars - start) / (goal - start) if goal else 1,
        "streak": autopilot.streak(user, today),
    }


def week(user, today):
    """Monday to Sunday: (day, whether work was finished on it)."""
    worked = autopilot.worked_days(user)
    monday = today - timedelta(days=today.weekday())
    days = [monday + timedelta(days=i) for i in range(7)]
    return [(day, day in worked) for day in days]
