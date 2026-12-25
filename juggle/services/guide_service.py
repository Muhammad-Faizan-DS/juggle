"""Decides the one thing to show on Now, so the person never has to choose.

The rules run top to bottom and the first match wins: no plan, work in progress, busy, a task
to confirm, planned work, a post, a routine, a class or shift, free time, end of the day.
"""
from dataclasses import dataclass

from .clock import format_duration, format_minute, to_minutes
from .plan_service import LOW_ENERGY

SUNDAY = 6
SHORT_START = 10
SHORT_BREAK = 20
ROUTINE_WINDOW = 120  # a routine is offered for two hours, then the day moves on
DAY_END = 24 * 60


@dataclass(frozen=True)
class Step:
    """`kind` picks the buttons in plans/_step.html. `until` is when this step is over."""

    kind: str
    title: str
    text: str = ""
    block: object = None
    item: object = None  # the task, post or routine this step is about
    minutes: int = 0
    until: int = DAY_END


def work_blocks(blocks):
    return [block for block in blocks if block.kind == "work"]


def progress(blocks):
    """Today's finished and open work. Skipped blocks leave the count, so a day can be full."""
    done = [block for block in work_blocks(blocks) if block.status == "done"]
    left = [block for block in work_blocks(blocks) if block.status == "planned"]
    return {
        "total": len(done) + len(left), "done": done, "left": left,
        "minutes_done": sum(block.end_minute - block.start_minute for block in done),
        "minutes_left": sum(block.end_minute - block.start_minute for block in left),
    }


def session_minutes(block, minute, check_in):
    """How long to work now. On a tired day ten minutes is enough to begin."""
    full = block.end_minute - max(minute, block.start_minute)
    if check_in and check_in.energy <= LOW_ENERGY:
        return min(full, SHORT_START)
    return full


def next_step(now, version, blocks, routines=(), logged=(), check_in=None, posts=(),
              unsure=None, tomorrow=None):
    minute = to_minutes(now)
    if version is None:
        return Step("plan", "Let's set you up", "A few taps, once. After that I lead.")

    waiting = [block for block in work_blocks(blocks) if block.status == "planned"]
    for block in waiting:
        if block.started_at:
            return Step("doing", block.title, "Only this. I'll tell you when to stop.",
                        block, until=block.end_minute)
    for block in blocks:
        if block.kind == "busy" and block.start_minute <= minute < block.end_minute:
            return Step("busy", "You're busy", "Take your time. I'll have the next thing ready.",
                        block, until=block.end_minute)
    if unsure:
        return Step("confirm", f"Is “{unsure.title}” finished?", "If not, I'll book more time.",
                    item=unsure)
    for block in waiting:
        if block.start_minute <= minute < block.end_minute:
            return current_work(block, minute, check_in)
    for post in posts:
        if post.scheduled_at <= now:
            return Step("post", f"Post “{post.content_item}”",
                        f"It's time to share this on {post.account.platform}.", item=post)
    for routine in routines:
        start = to_minutes(routine.start_time)
        if routine.id not in logged and start <= minute < start + ROUTINE_WINDOW:
            return Step("routine", routine.name, "One small step at a time.", item=routine,
                        until=start + ROUTINE_WINDOW)
    for block in blocks:
        if block.kind == "fixed" and block.start_minute <= minute < block.end_minute:
            return Step("busy", block.title, "Just be there. I'll have the next thing ready.",
                        block, until=block.end_minute)
    ahead = [b for b in blocks if b.status == "planned" and b.start_minute > minute]
    if ahead:
        return free_time(ahead[0], minute, check_in)
    return finished(now, blocks, tomorrow)


def current_work(block, minute, check_in):
    minutes = session_minutes(block, minute, check_in)
    text = f"Give it {format_duration(minutes)}. I'll keep the time."
    if minutes < block.end_minute - minute:
        text = f"Low energy today, so {minutes} minutes is enough."
    return Step("now", block.title, text, block, minutes=minutes, until=block.end_minute)


def free_time(block, minute, check_in):
    """A short gap is a break. A long one is free time, with the option to start early."""
    gap = block.start_minute - minute
    after = f"Next: {block.title}, {format_duration(block.end_minute - block.start_minute)}."
    title = "Take a break" if gap <= SHORT_BREAK else f"Free until {format_minute(block.start_minute)}"
    return Step("next", title, after, block,
                minutes=session_minutes(block, minute, check_in), until=block.start_minute)


def finished(now, blocks, tomorrow):
    after = "Enjoy the rest of your day."
    if tomorrow:
        after = f"Tomorrow starts at {format_minute(tomorrow.start_minute)} with {tomorrow.title}."
    if now.weekday() == SUNDAY and progress(blocks)["done"]:
        return Step("review", "That's the week!", "The next one is on me. Want a quick look back?")
    if progress(blocks)["done"]:
        return Step("done", "All done for today!", after)
    return Step("free", "Nothing left today", after)
