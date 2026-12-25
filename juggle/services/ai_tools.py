"""What a connected AI app can do in Juggle.

Each tool is a function with a description the AI reads. New records go through the same forms
as the website, so an AI has to follow the same rules as a person. No tool deletes anything.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict

from ..extensions import db
from ..forms import CheckInForm, DayChangedForm, resource_form
from ..models import (
    ContentPillar,
    PlatformPost,
    Routine,
    RoutineLog,
    RoutineStep,
    Task,
)
from ..resources import RESOURCES
from . import autopilot, content_service, day_service, guide_service, plan_service
from .activity import record, take_turn
from .clock import WEEKDAYS, format_minute, local_now, monday_of

LARGEST_ID = 2**31 - 1
MOST_TASKS = 50
MOST_DAYS = 7
MOST_POSTS = 40
STEP_ITEMS = {"task": Task, "habit": Routine, "post": PlatformPost}
JSON_TYPES = {"string": str, "integer": int}
JSON_NAMES = {"string": "text", "integer": "a whole number"}


class ToolError(Exception):
    """A problem the AI can read and fix."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    text: str
    run: Callable
    fields: dict = field(default_factory=dict)
    needed: tuple = ()
    changes: bool = True

    def describe(self):
        """The shape MCP asks for."""
        return {
            "name": self.name, "title": self.title, "description": self.text,
            "inputSchema": {
                "type": "object", "properties": self.fields, "required": list(self.needed),
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": not self.changes, "destructiveHint": False, "openWorldHint": False,
            },
        }

    def check(self, given):
        """Check the arguments against the description before anything runs."""
        for name in given:
            if name not in self.fields:
                raise ToolError(f"{self.name} has no “{name}”. It takes: {', '.join(self.fields) or 'nothing'}.")
        for name in self.needed:
            if given.get(name) in (None, ""):
                raise ToolError(f"“{name}” is missing.")
        for name, value in given.items():
            check_value(name, value, self.fields[name])


def check_value(name, value, rule):
    if not isinstance(value, JSON_TYPES[rule["type"]]) or isinstance(value, bool):
        raise ToolError(f"“{name}” must be {JSON_NAMES[rule['type']]}.")
    if "enum" in rule and value not in rule["enum"]:
        raise ToolError(f"“{name}” must be one of: {', '.join(rule['enum'])}.")
    if rule["type"] == "integer" and not rule["minimum"] <= value <= rule["maximum"]:
        raise ToolError(f"“{name}” must be from {rule['minimum']} to {rule['maximum']}.")


# --- Small helpers -------------------------------------------------------------------


def text(description, *choices):
    return {"type": "string", "description": description} | ({"enum": list(choices)} if choices else {})


def number(description, low, high):
    return {"type": "integer", "description": description, "minimum": low, "maximum": high}


def read_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"“{value}” is not a date. Write it like 2027-01-31.") from None


def by_name(items, name, what):
    """Find something by its name, or say which names exist."""
    for item in items:
        if str(item).casefold() == name.strip().casefold():
            return item
    names = ", ".join(str(item) for item in items) or "none yet, so it has to be added in Juggle first"
    raise ToolError(f"There is no {what} called “{name}”. There is: {names}.")


def find_task(user, task_id):
    task = RESOURCES["tasks"].find(user, task_id)
    if task is None:
        raise ToolError("There is no task with that id. Use list_tasks to see them.")
    return task


def check_form(form):
    if not form.validate():
        name, errors = next(iter(form.errors.items()))
        raise ToolError(f"{form[name].label.text}: {errors[0]}")


def save(link, slug, values, item=None):
    """Fill in the website's own form for this record and store it. The caller commits."""
    resource, action = RESOURCES[slug], "updated" if item else "created"
    filled = MultiDict({name: str(value) for name, value in values.items() if value is not None})
    form = resource_form(resource, link.user, formdata=filled, meta={"csrf": False})
    check_form(form)
    problems = resource.validate(form.data, item, link.user) if resource.validate else {}
    if problems:
        raise ToolError(next(iter(problems.values())))
    item = item or resource.model()
    for described in resource.fields:
        setattr(item, described.name, form[described.name].data)
    db.session.add(item)
    db.session.flush()
    record(link.user, action, f"{resource.singular}: {item} (by {link.app_name})")
    return item


def show_block(block):
    return {
        "block_id": block.id if block.kind == "work" else None, "day": block.day.isoformat(),
        "from": format_minute(block.start_minute), "to": format_minute(block.end_minute),
        "title": block.title, "kind": block.kind, "status": block.status,
        "role": block.user_role.name if block.user_role else None,
    }


def show_task(task):
    return {
        "task_id": task.id, "title": task.title, "role": task.user_role.name,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "estimated_minutes": task.estimated_minutes, "priority": task.priority,
        "status": task.status, "notes": task.notes,
    }


def with_plan(user, task):
    """A task and when the planner booked it this week."""
    now = local_now(user)
    version = plan_service.current_version(plan_service.get_plan(user, monday_of(now.date())))
    booked = [
        show_block(block) for block in plan_service.version_blocks(version)
        if block.task_id == task.id and block.status == "planned"
    ]
    return show_task(task) | {"booked_this_week": booked}


# --- Looking -------------------------------------------------------------------------


def what_now(link):
    now = local_now(link.user)
    today = day_service.look(link.user, now)
    step, done = today.step, guide_service.progress(today.blocks)
    return {
        "time_now": now.strftime("%A %Y-%m-%d %H:%M"), "step": step.kind, "title": step.title,
        "say": step.text, "until": format_minute(step.until),
        "block_id": step.block.id if step.block is not None and step.block.kind == "work" else None,
        **{f"{kind}_id": step.item.id for kind, model in STEP_ITEMS.items() if isinstance(step.item, model)},
        "just_moved": today.message, "work_done": len(done["done"]), "work_left": len(done["left"]),
        "energy": today.check_in.energy if today.check_in else None,
    }


def schedule(link, from_date=None, days=1):
    now = local_now(link.user)
    first = read_date(from_date) if from_date else now.date()
    if not 2000 <= first.year < 2100:
        raise ToolError("Choose a date in this century.")
    autopilot.follow(link.user, now)
    wanted = [first + timedelta(days=i) for i in range(days)]
    blocks = []
    for monday in sorted({monday_of(day) for day in wanted}):
        version = plan_service.current_version(plan_service.get_plan(link.user, monday))
        blocks += [b for b in plan_service.version_blocks(version) if b.day in wanted]
    return {
        "time_now": now.strftime("%A %Y-%m-%d %H:%M"), "blocks": [show_block(b) for b in blocks],
        "note": None if blocks else "Nothing is planned here. Later weeks are planned when they begin.",
    }


def list_tasks(link, status="open"):
    query = RESOURCES["tasks"].query(link.user).where(Task.status == status)
    order = Task.due_date.is_(None), Task.due_date, Task.id
    tasks = db.session.scalars(query.order_by(*order).limit(MOST_TASKS + 1)).all()
    return {"tasks": [show_task(t) for t in tasks[:MOST_TASKS]], "more": len(tasks) > MOST_TASKS}


def list_roles(link):
    topics = {}
    for pillar in db.session.scalars(RESOURCES["pillars"].query(link.user)):
        topics.setdefault(pillar.user_role_id, []).append(pillar.name)
    return {"roles": [
        {
            "name": role.name, "hours_a_week": role.weekly_hours, "priority": role.priority,
            "topics": topics.get(role.id, []),
        } for role in plan_service.active_roles(link.user)
    ]}


# --- Changing ------------------------------------------------------------------------


def find_role(user, name):
    return by_name(plan_service.active_roles(user), name, "role").id


def add_task(link, title, role, due_date=None, minutes=60, priority=3, notes=None):
    task = save(link, "tasks", {
        "title": title, "user_role_id": find_role(link.user, role), "due_date": due_date,
        "estimated_minutes": minutes, "priority": priority, "notes": notes, "status": "open",
    })
    db.session.commit()
    autopilot.refresh(link.user, local_now(link.user), "Task changed")
    return with_plan(link.user, task)


def change_task(link, task_id, title=None, due_date=None, minutes=None, priority=None, notes=None):
    task = find_task(link.user, task_id)
    new = {
        "title": title, "due_date": due_date, "estimated_minutes": minutes,
        "priority": priority, "notes": notes,
    }
    values = {f.name: getattr(task, f.name) for f in RESOURCES["tasks"].fields}
    save(link, "tasks", values | {k: v for k, v in new.items() if v is not None}, task)
    db.session.commit()
    autopilot.refresh(link.user, local_now(link.user), "Task changed")
    return with_plan(link.user, task)


def finish_task(link, task_id):
    task = find_task(link.user, task_id)
    if task.status == "open":
        autopilot.finish_task(link.user, task, local_now(link.user))
    return show_task(task)


def add_commitment(link, title, role, day, starts, ends, place=None, first_date=None, last_date=None):
    item = save(link, "commitments", {
        "title": title, "user_role_id": find_role(link.user, role), "weekday": WEEKDAYS.index(day),
        "start_time": starts, "end_time": ends, "location": place,
        "starts_on": first_date, "ends_on": last_date,
    })
    db.session.commit()
    autopilot.refresh(link.user, local_now(link.user), "Commitment changed")
    once = item.starts_on is not None and item.starts_on == item.ends_on
    when = {"once_on": item.starts_on.isoformat()} if once else {
        "every": day, "first_date": first_date, "last_date": last_date,
    }
    return {"added": item.title, **when, "from": starts, "to": ends}


def add_habit(link, name, role, starts, minutes, days="daily"):
    habit = save(link, "routines", {
        "name": name, "user_role_id": find_role(link.user, role), "days": days,
        "start_time": starts, "is_active": "y",
    })
    db.session.add(RoutineStep(routine_id=habit.id, title=habit.name, minutes=minutes))
    db.session.commit()
    autopilot.refresh(link.user, local_now(link.user), "Routine changed")
    return {"added": habit.name, "days": days, "from": starts, "minutes": minutes}


def save_idea(link, title, topic, notes=None):
    topics = db.session.scalars(RESOURCES["pillars"].query(link.user).order_by(ContentPillar.name)).all()
    idea = save(link, "ideas", {
        "title": title, "pillar_id": by_name(topics, topic, "topic").id, "notes": notes,
    })
    db.session.commit()
    autopilot.refresh(link.user, local_now(link.user), "Idea changed")
    return {"saved": idea.title, "topic": topic}


def update_work(link, block_id, action):
    now = local_now(link.user)
    block, problem = day_service.find_block(link.user, block_id, now)
    if block is None:
        raise ToolError("There is no work block with that id. Use get_now to see the current one.")
    if problem:
        raise ToolError(f"{problem} Use get_now again.")
    title, message = block.title, None
    if action == "done":
        if block.status != "done":
            autopilot.finish(block, now)
    elif block.status != "planned" or block.day != now.date():
        raise ToolError("Only work that is still open today can be started, extended or moved.")
    else:
        steps = {"start": "start", "ten_more_minutes": "extend", "move_to_later": "later"}
        message = day_service.steer(link.user, block, steps[action], now)
    record(link.user, "updated", f"work: {title}, {action.replace('_', ' ')} (by {link.app_name})")
    db.session.commit()
    return {"message": message, "now": what_now(link)}


def finish_habit(link, habit_id):
    habit = RESOURCES["routines"].find(link.user, habit_id)
    if habit is None:
        raise ToolError("There is no habit with that id. Use get_now to see the current one.")
    day = local_now(link.user).date()
    logged = select(RoutineLog.id).where(RoutineLog.routine_id == habit.id, RoutineLog.logged_on == day)
    if db.session.scalar(logged) is None:
        db.session.add(RoutineLog(routine_id=habit.id, logged_on=day))
        db.session.commit()
    return what_now(link)


def mark_posted(link, post_id):
    post = RESOURCES["posts"].find(link.user, post_id)
    if post is None:
        raise ToolError("There is no post with that id. Use get_now to see the current one.")
    finished = content_service.mark_published(post)
    db.session.commit()
    if finished:
        autopilot.refresh(link.user, local_now(link.user), "A post is out")
    return what_now(link)


def list_posts(link):
    """Posts from the last week and all that are still ahead."""
    since = local_now(link.user) - content_service.LOOK_BACK
    posts = db.session.scalars(
        RESOURCES["posts"].query(link.user).where(PlatformPost.scheduled_at >= since)
        .order_by(PlatformPost.scheduled_at).limit(MOST_POSTS)
    )
    return {"posts": [{
        "post_id": post.id, "title": post.content_item.title, "platform": post.account.platform.name,
        "goes_out": f"{post.scheduled_at:%Y-%m-%d %H:%M}", "status": post.status,
        "words": post.caption, "most_characters": post.account.platform.caption_limit,
        "works_best": post.account.platform.best_format,
    } for post in posts]}


def write_post(link, post_id, words):
    post = RESOURCES["posts"].find(link.user, post_id)
    if post is None:
        raise ToolError("There is no post with that id. Use list_posts to see them.")
    if post.status != "draft":
        raise ToolError("This post is already finished, so its words stay as they are.")
    problem = content_service.caption_problem(post.account, words)
    if problem:
        raise ToolError(problem)
    post.caption = words
    record(link.user, "updated", f"post: {post} (by {link.app_name})")
    db.session.commit()
    return {"saved": str(post), "next": "The person reads it in Posts and marks it ready."}


def replan_today(link, reason, busy_from=None, busy_until=None):
    form = DayChangedForm(formdata=MultiDict({
        "reason": reason, "start_time": busy_from or "", "end_time": busy_until or "",
    }), meta={"csrf": False})
    check_form(form)
    day_service.change_day(link.user, local_now(link.user), form.reason.data, *form.busy_minutes())
    return schedule(link)


def end_busy(link):
    if not day_service.free_again(link.user, local_now(link.user)):
        raise ToolError("There is no busy time left today.")
    return schedule(link)


def check_in(link, energy, note=None):
    form = CheckInForm(
        formdata=MultiDict({"energy": str(energy), "note": note or ""}), meta={"csrf": False}
    )
    check_form(form)
    message = day_service.save_mood(link.user, local_now(link.user), form)
    return {"message": message, **what_now(link)}


# --- The list the AI sees ------------------------------------------------------------

TASK_ID = number("The task_id from list_tasks", 1, LARGEST_ID)
ROLE = text("The name of one of the person's roles, from list_roles")
MINUTES = number("How many minutes it takes in total", 5, 6000)
PRIORITY = number("5 is top, 3 is normal, 1 is lowest", 1, 5)
DUE = text("The last day to finish it, like 2027-01-31")

ALL_TOOLS = [
    Tool("get_now", "What to do now", "The one thing the person should do right now, until when, and "
         "how much work is left today. Start here when they ask what to do.", what_now, changes=False),
    Tool("get_schedule", "See the plan", "The planned blocks for one or more days.", schedule, {
        "from_date": text("The first day, like 2027-01-31. Today if left out"),
        "days": number("How many days to show", 1, MOST_DAYS),
    }, changes=False),
    Tool("list_tasks", "See tasks", "The person's tasks, soonest due date first.", list_tasks, {
        "status": text("Open if left out", "open", "done", "canceled"),
    }, changes=False),
    Tool("list_roles", "See roles", "The person's roles, such as Student or Creator, with the content "
         "topics of each. Use it to pick a role before adding something.", list_roles, changes=False),
    Tool("list_posts", "See posts", "Planned social posts with their words, platform, length limit and "
         "status. Start here before writing one.", list_posts, changes=False),
    Tool("add_task", "Add a task", "Add something that has to be finished. Juggle finds the time for it "
         "and replies when it is booked. Priority 1 or 2 without a close due date only gets time that is left over.", add_task, {
        "title": text("A short name"), "role": ROLE, "due_date": DUE, "minutes": MINUTES,
        "priority": PRIORITY, "notes": text("Anything worth remembering"),
    }, ("title", "role")),
    Tool("change_task", "Change a task", "Change parts of a task. What you leave out stays the same.",
         change_task, {
        "task_id": TASK_ID, "title": text("A new name"), "due_date": DUE, "minutes": MINUTES,
        "priority": PRIORITY, "notes": text("Replaces the old notes"),
    }, ("task_id",)),
    Tool("finish_task", "Finish a task", "Mark a whole task as finished. Only when the person says so.",
         finish_task, {"task_id": TASK_ID}, ("task_id",)),
    Tool("add_commitment", "Add a class or shift", "Add something that happens every week at a set time. "
         "For something that happens once, set first_date and last_date to the same day.",
         add_commitment, {
        "title": text("A short name"), "role": ROLE, "day": text("The day of the week", *WEEKDAYS),
        "starts": text("Like 09:30"), "ends": text("Like 11:00, later the same day"),
        "place": text("Where it is"), "first_date": text("Like 2027-01-31"),
        "last_date": text("Like 2027-01-31"),
    }, ("title", "role", "day", "starts", "ends")),
    Tool("add_habit", "Add a habit", "Add a small routine that comes back often.", add_habit, {
        "name": text("A short name"), "role": ROLE, "starts": text("Like 07:00"),
        "minutes": number("How long it takes", 1, 240),
        "days": text("Daily if left out", "daily", "weekdays", "weekends"),
    }, ("name", "role", "starts", "minutes")),
    Tool("save_idea", "Save a post idea", "Keep an idea for a post. Topics are in list_roles.", save_idea, {
        "title": text("The idea in one line"), "topic": text("One of the person's topics"),
        "notes": text("More about the idea"),
    }, ("title", "topic")),
    Tool("update_work", "Start, finish or move work", "Change one work block. Only mark it done when the "
         "person says they did it.", update_work, {
        "block_id": number("The block_id from get_now or get_schedule", 1, LARGEST_ID),
        "action": text("What happens to it", "start", "done", "ten_more_minutes", "move_to_later"),
    }, ("block_id", "action")),
    Tool("finish_habit", "Tick a habit", "Mark a habit as done today. Only when the person says so.",
         finish_habit, {"habit_id": number("The habit_id from get_now", 1, LARGEST_ID)}, ("habit_id",)),
    Tool("write_post", "Write a post", "Save the words of a post that is still a draft. It replaces the words "
         "that are there, so ask first if there are any. The person checks it before it goes out.",
         write_post, {
        "post_id": number("The post_id from list_posts", 1, LARGEST_ID),
        "words": text("The full text of the post"),
    }, ("post_id", "words")),
    Tool("mark_posted", "Mark a post as out", "Say that a post is published. Juggle does not post it.",
         mark_posted, {"post_id": number("The post_id from get_now", 1, LARGEST_ID)}, ("post_id",)),
    Tool("replan_today", "The day changed", "Rebuild the rest of the week when something came up. Give "
         "both times if the person is busy for part of today. Juggle keeps that time free of work until "
         "end_busy.", replan_today, {
        "reason": text("What happened, in a few words"),
        "busy_from": text("Like 14:00"), "busy_until": text("Like 16:30"),
    }, ("reason",)),
    Tool("end_busy", "Free again", "End the current busy time early, or cancel the next one today. "
         "Juggle then uses the time for work again.",
         end_busy),
    Tool("check_in", "Say how today feels", "Save the person's energy. At 1 or 2 Juggle moves work off today, "
         "except what is due, and asks for ten minutes at a time.",
         check_in, {
        "energy": number("1 is empty, 3 is okay, 5 is great", 1, 5), "note": text("A short note"),
    }, ("energy",)),
]
TOOLS = {tool.name: tool for tool in ALL_TOOLS}


def tools_for(link):
    return [tool for tool in ALL_TOOLS if link.can_change or not tool.changes]


def run(link, tool, given):
    """Run one tool. Raises ToolError with a message the AI can act on."""
    if tool.changes and not link.can_change:
        raise ToolError("This connection may only look. The person can connect again and allow changes.")
    tool.check(given)
    if tool.changes:
        take_turn(link.user_id)
    try:
        return tool.run(link, **given)
    except IntegrityError:
        raise ToolError("That was already saved, or it clashes with something that exists.") from None
