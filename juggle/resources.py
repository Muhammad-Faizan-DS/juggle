"""Describes every record people can create, read, update and delete.

One set of views (views/manage.py) serves all of these, so adding a record type
means adding a description here, not another copy of four views and templates.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select

from . import models as m
from .extensions import db
from .services.clock import WEEKDAYS

DAY_CHOICES = [(str(i), name) for i, name in enumerate(WEEKDAYS)]
PRIORITY_CHOICES = [("5", "Top"), ("4", "High"), ("3", "Normal"), ("2", "Low"), ("1", "Lowest")]
KIND_CHOICES = [(k, k.title()) for k in ("text", "number", "time", "date", "choice", "timezone")]
RULE_CHOICES = [
    ("no_work_after", "No work after (hour, 1-23)"),
    ("rest_day", "Rest day (0 = Monday, 6 = Sunday)"),
    ("max_daily_hours", "Most planned work per day (hours, 1-16)"),
]
RULE_RANGES = {"no_work_after": (1, 23), "rest_day": (0, 6), "max_daily_hours": (1, 16)}


def options(*values):
    return [(value, value.replace("_", " ").title()) for value in values]


@dataclass(frozen=True)
class Field:
    """One form field. `ref` makes it a dropdown of the user's own records."""

    name: str
    label: str
    kind: str = "text"
    required: bool = True
    choices: tuple | list = ()
    ref: type | None = None
    low: int = 0
    high: int = 100_000
    limit: int = 120
    help: str = ""


@dataclass(frozen=True)
class Resource:
    """`owner` is the chain of relationships from the record to its user."""

    slug: str
    model: type
    singular: str
    plural: str
    group: str
    fields: tuple
    columns: tuple
    owner: tuple = ()
    help: str = ""
    validate: Callable | None = None

    @property
    def is_admin(self):
        return self.group == "Admin"

    def query(self, user):
        """Only this user's records. Every read, edit and delete starts here."""
        query = select(self.model)
        if self.is_admin:
            return query
        model = self.model
        for step in self.owner:
            relation = getattr(model, step)
            query = query.join(relation)
            model = relation.property.mapper.class_
        return query.where(model.user_id == user.id)

    def column_label(self, column):
        for field in self.fields:
            if field.name in (column, f"{column}_id"):
                return field.label
        return column.replace("_", " ").capitalize()

    def find(self, user, record_id):
        return db.session.scalar(self.query(user).where(self.model.id == record_id))


# --- Checks that involve more than one field -----------------------------------
# Each returns {field name: problem}. `data` is the submitted form data.


def check_times(data, _record, _user):
    if data["end_time"] <= data["start_time"]:
        return {"end_time": "End must be later than start. Split anything that passes midnight."}
    if data.get("starts_on") and data.get("ends_on") and data["ends_on"] < data["starts_on"]:
        return {"ends_on": "The last date cannot be before the first date."}
    return {}


def check_commitment(data, record, user):
    problems = check_times(data, record, user)
    first, last = data["starts_on"], data["ends_on"]
    if not problems and first and last:
        if first + timedelta(days=(data["weekday"] - first.weekday()) % 7) > last:
            return {"weekday": f"There is no {WEEKDAYS[data['weekday']]} between these dates."}
    return problems


def check_rule(data, _record, _user):
    low, high = RULE_RANGES[data["kind"]]
    if not data["value"].isdecimal() or not low <= int(data["value"]) <= high:
        return {"value": f"Enter a whole number from {low} to {high}."}
    return {}


def check_dependency(data, record, user):
    """Refuse loops such as A needs B while B needs A."""
    task_id, needed_id = data["task_id"], data["depends_on_id"]
    if task_id == needed_id:
        return {"depends_on_id": "A task cannot wait for itself."}
    for chosen_id in (task_id, needed_id):
        if db.session.get(m.Task, chosen_id).recurrence:
            return {"depends_on_id": "Repeating tasks never finish, so they cannot be linked."}
    links = {}
    for link in db.session.scalars(RESOURCES["dependencies"].query(user)):
        if record is None or link.id != record.id:
            links.setdefault(link.task_id, []).append(link.depends_on_id)
    waiting, seen = [needed_id], set()
    while waiting:
        current = waiting.pop()
        if current == task_id:
            return {"depends_on_id": "This would create a loop: that task already waits for this one."}
        if current not in seen:
            seen.add(current)
            waiting += links.get(current, [])
    return {}


def check_recurrence(data, _record, _user):
    task = db.session.get(m.Task, data["task_id"])
    if task.dependencies or task.dependents:
        return {"task_id": "This task is linked to another one, so it cannot repeat."}
    return {}


def check_role(data, record, _user):
    limit = data["weekly_limit_hours"]
    if limit is not None and limit < data["weekly_hours"]:
        return {"weekly_limit_hours": "The limit cannot be lower than the weekly hours."}
    if record and record.is_personal and not data["is_active"]:
        return {"is_active": "The Personal role stays on to protect your own time."}
    return {}


def check_task(data, _record, _user):
    if data["milestone_id"]:
        milestone = db.session.get(m.Milestone, data["milestone_id"])
        if milestone.project_id != data["project_id"]:
            return {"milestone_id": f"This milestone belongs to {milestone.project}."}
    return {}


def check_post(data, _record, _user):
    account = db.session.get(m.PlatformAccount, data["account_id"])
    if len(data["caption"] or "") > account.platform.caption_limit:
        limit = account.platform.caption_limit
        return {"caption": f"{account.platform} captions can have at most {limit} characters."}
    return {}


ROLE_FIELD = Field("user_role_id", "Role", ref=m.UserRolePack)
WEEKDAY_FIELD = Field("weekday", "Day", "integer_choice", choices=DAY_CHOICES)
PRIORITY_FIELD = Field("priority", "Priority", "integer_choice", choices=PRIORITY_CHOICES)
VIA_ROLE = ("user_role",)

ALL_RESOURCES = [
    # --- Roles and goals
    Resource("roles", m.UserRolePack, "role", "My roles", "Roles", (
        Field("name", "Name", limit=60),
        Field("color", "Color", "color"),
        PRIORITY_FIELD,
        Field("weekly_hours", "Flexible hours a week", "integer", high=100,
              help="Time you choose when to spend. Do not count classes or shifts."),
        Field("weekly_limit_hours", "Weekly limit in hours", "integer", False, high=100,
              help="Optional. Includes fixed commitments."),
        Field("people", "People involved", required=False, limit=200),
        Field("has_fixed_times", "Has fixed times", "boolean"),
        Field("has_deadlines", "Has deadlines", "boolean"),
        Field("has_projects", "Has projects", "boolean"),
        Field("has_repeating_work", "Has repeating work", "boolean"),
        Field("has_goals", "Has goals to measure", "boolean"),
        Field("is_active", "Include in my plans", "boolean"),
    ), ("name", "priority", "weekly_hours", "is_active"), validate=check_role,
        help="Every part of your life that needs time."),
    Resource("goals", m.Goal, "goal", "Goals", "Roles", (
        Field("title", "Goal"), ROLE_FIELD,
        Field("life_area_id", "Life area", required=False, ref=m.LifeArea),
        Field("why", "Why it matters", required=False, limit=300),
        Field("due_date", "Target date", "date", False),
        Field("status", "Status", "choice", choices=options("active", "reached", "dropped")),
    ), ("title", "user_role", "due_date", "status"), VIA_ROLE),
    Resource("targets", m.GoalTarget, "target", "Goal targets", "Roles", (
        Field("goal_id", "Goal", ref=m.Goal), Field("metric", "What you count", limit=80),
        Field("period", "Period", "choice", choices=options("weekly", "monthly", "total")),
        Field("target_value", "Target", "integer", low=1),
        Field("current_value", "Progress so far", "integer"),
    ), ("metric", "goal", "current_value", "target_value", "period"), ("goal", "user_role")),
    # --- Work
    Resource("tasks", m.Task, "task", "Tasks", "Work", (
        Field("title", "Task", limit=160), ROLE_FIELD,
        Field("due_date", "Due date", "date", False),
        Field("estimated_minutes", "Estimated minutes", "integer", low=5, high=6000),
        PRIORITY_FIELD,
        Field("project_id", "Project", required=False, ref=m.Project),
        Field("milestone_id", "Milestone", required=False, ref=m.Milestone),
        Field("status", "Status", "choice", choices=options("open", "done", "canceled")),
        Field("notes", "Notes", "textarea", False, limit=2000),
    ), ("title", "user_role", "due_date", "estimated_minutes", "status"), VIA_ROLE,
        validate=check_task),
    Resource("projects", m.Project, "project", "Projects", "Work", (
        Field("name", "Name"), ROLE_FIELD, Field("client", "Client", required=False),
        Field("goal_id", "Goal", required=False, ref=m.Goal),
        Field("due_date", "Due date", "date", False),
        Field("status", "Status", "choice", choices=options("active", "paused", "finished")),
    ), ("name", "user_role", "client", "due_date", "status"), VIA_ROLE),
    Resource("milestones", m.Milestone, "milestone", "Milestones", "Work", (
        Field("title", "Milestone"), Field("project_id", "Project", ref=m.Project),
        Field("due_date", "Due date", "date", False), Field("is_done", "Done", "boolean"),
    ), ("title", "project", "due_date", "is_done"), ("project", "user_role")),
    Resource("recurring", m.RecurrenceRule, "repeat rule", "Repeating tasks", "Work", (
        Field("task_id", "Task", ref=m.Task),
        Field("times_per_week", "Times a week", "integer", low=1, high=14),
        Field("minutes", "Minutes each time", "integer", low=5, high=480),
        Field("until", "Repeat until", "date", False),
    ), ("task", "times_per_week", "minutes", "until"), ("task", "user_role"),
        validate=check_recurrence),
    Resource("dependencies", m.TaskDependency, "task link", "Task order", "Work", (
        Field("task_id", "This task", ref=m.Task), Field("depends_on_id", "waits for", ref=m.Task),
    ), ("task", "depends_on"), ("task", "user_role"), validate=check_dependency,
        help="Say which task must be finished before another can start."),
    Resource("time-entries", m.TimeEntry, "time entry", "Time spent", "Work", (
        ROLE_FIELD, Field("task_id", "Task", required=False, ref=m.Task),
        Field("spent_on", "Date", "date"),
        Field("minutes", "Minutes", "integer", low=1, high=1440),
        Field("note", "Note", required=False, limit=200),
    ), ("spent_on", "user_role", "note", "minutes"), VIA_ROLE),
    # --- Time
    Resource("commitments", m.FixedCommitment, "commitment", "Fixed commitments", "Time", (
        Field("title", "Name"), ROLE_FIELD, WEEKDAY_FIELD,
        Field("start_time", "Starts", "time"), Field("end_time", "Ends", "time"),
        Field("location", "Place", required=False),
        Field("starts_on", "First date", "date", False), Field("ends_on", "Last date", "date", False),
    ), ("title", "user_role", "happens", "start_time", "end_time"), VIA_ROLE,
        "Classes, shifts and meetings that happen at a set time.", check_commitment),
    Resource("routines", m.Routine, "routine", "Routines", "Time", (
        Field("name", "Name", limit=80), ROLE_FIELD,
        Field("days", "Days", "choice", choices=options("daily", "weekdays", "weekends")),
        Field("start_time", "Starts", "time"), Field("is_active", "Active", "boolean"),
    ), ("name", "days", "start_time", "total_minutes", "is_active"), VIA_ROLE,
        "Add steps to a routine to give it a length."),
    Resource("steps", m.RoutineStep, "routine step", "Routine steps", "Time", (
        Field("routine_id", "Routine", ref=m.Routine), Field("title", "Step"),
        Field("minutes", "Minutes", "integer", low=1, high=240),
        Field("position", "Order", "integer", low=1, high=50),
    ), ("title", "routine", "minutes", "position"), ("routine", "user_role")),
    Resource("routine-logs", m.RoutineLog, "routine log", "Routine history", "Time", (
        Field("routine_id", "Routine", ref=m.Routine), Field("logged_on", "Date", "date"),
        Field("note", "Note", required=False, limit=200),
    ), ("logged_on", "routine", "note"), ("routine", "user_role")),
    Resource("availability", m.AvailabilityWindow, "available time", "Available hours", "Time", (
        WEEKDAY_FIELD, Field("start_time", "From", "time"), Field("end_time", "Until", "time"),
    ), ("weekday", "start_time", "end_time"), validate=check_times,
        help="Days without an entry use your wake and sleep times."),
    Resource("rules", m.PlanningRule, "rule", "Planning rules", "Time", (
        Field("kind", "Rule", "choice", choices=RULE_CHOICES), Field("value", "Number", limit=10),
        Field("is_active", "Active", "boolean"),
    ), ("kind", "value", "is_active"), validate=check_rule),
    Resource("check-ins", m.CheckIn, "check-in", "Check-ins", "Time", (
        Field("checked_on", "Date", "date"),
        Field("energy", "Energy from 1 to 5", "integer", low=1, high=5),
        Field("note", "Note", required=False, limit=300),
    ), ("checked_on", "energy", "note")),
    # --- Content
    Resource("accounts", m.PlatformAccount, "account", "Accounts", "Content", (
        ROLE_FIELD, Field("platform_id", "Platform", ref=m.Platform),
        Field("handle", "Handle", limit=80),
    ), ("platform", "handle", "user_role"), VIA_ROLE),
    Resource("slots", m.PostingSlot, "posting time", "Posting times", "Content", (
        Field("account_id", "Account", ref=m.PlatformAccount), WEEKDAY_FIELD,
        Field("post_time", "Time", "time"),
    ), ("account", "weekday", "post_time"), ("account", "user_role")),
    Resource("pillars", m.ContentPillar, "topic", "Topics", "Content", (
        Field("name", "Topic", limit=80), ROLE_FIELD,
        Field("description", "Description", required=False, limit=200),
    ), ("name", "user_role", "description"), VIA_ROLE),
    Resource("ideas", m.ContentIdea, "idea", "Ideas", "Content", (
        Field("title", "Idea", limit=160), Field("pillar_id", "Topic", ref=m.ContentPillar),
        Field("notes", "Notes", "textarea", False, limit=2000),
        Field("is_used", "Already used", "boolean"),
    ), ("title", "pillar", "is_used"), ("pillar", "user_role")),
    Resource("content", m.ContentItem, "content piece", "Content pieces", "Content", (
        Field("title", "Title", limit=160), ROLE_FIELD,
        Field("idea_id", "From idea", required=False, ref=m.ContentIdea),
        Field("stage", "Stage", "choice", choices=options("draft", "ready", "published")),
        Field("production_minutes", "Minutes to make", "integer", low=5, high=6000),
        Field("due_date", "Ready by", "date", False),
    ), ("title", "stage", "production_minutes", "due_date"), VIA_ROLE),
    Resource("posts", m.PlatformPost, "post", "Posts", "Content", (
        Field("content_item_id", "Content", ref=m.ContentItem),
        Field("account_id", "Account", ref=m.PlatformAccount),
        Field("scheduled_at", "Date and time", "datetime"),
        Field("caption", "Caption", "textarea", False, limit=5000),
        Field("status", "Status", "choice", choices=options("draft", "scheduled", "published")),
    ), ("content_item", "account", "scheduled_at", "status"), ("account", "user_role"),
        "Juggle plans posts. You publish them yourself.", check_post),
    Resource("metrics", m.PostMetric, "result", "Post results", "Content", (
        Field("post_id", "Post", ref=m.PlatformPost), Field("measured_on", "Date", "date"),
        Field("views", "Views", "integer", high=10**9), Field("likes", "Likes", "integer", high=10**9),
        Field("comments", "Comments", "integer", high=10**9),
    ), ("post", "measured_on", "views", "likes", "comments"), ("post", "account", "user_role")),
    # --- Admin: shared reference data
    Resource("packs", m.RolePack, "role pack", "Role packs", "Admin", (
        Field("name", "Name", limit=60), Field("description", "Description", limit=200),
        Field("color", "Color", "color"),
        Field("default_weekly_hours", "Default weekly hours", "integer", high=100),
        Field("life_area_id", "Life area", required=False, ref=m.LifeArea),
    ), ("name", "description", "default_weekly_hours")),
    Resource("questionnaires", m.Questionnaire, "questionnaire", "Questionnaires", "Admin", (
        Field("name", "Name", limit=80), Field("is_active", "Active", "boolean"),
    ), ("name", "is_active")),
    Resource("questions", m.Question, "question", "Questions", "Admin", (
        Field("text", "Question", limit=200),
        Field("questionnaire_id", "Questionnaire", ref=m.Questionnaire),
        Field("help_text", "Help text", required=False, limit=200),
        Field("kind", "Answer type", "choice", choices=KIND_CHOICES),
        Field("target", "Changes", limit=100, help="For example task:Prepare for exam"),
        Field("default_value", "Default answer", required=False, limit=60),
        Field("position", "Order", "integer", high=500),
    ), ("text", "kind", "target")),
    Resource("question-options", m.QuestionOption, "option", "Question options", "Admin", (
        Field("question_id", "Question", ref=m.Question), Field("label", "Label", limit=80),
        Field("value", "Saved value", limit=60),
    ), ("label", "value", "question")),
    Resource("pack-questions", m.PackQuestion, "pack question", "Pack questions", "Admin", (
        Field("pack_id", "Pack", ref=m.RolePack), Field("question_id", "Question", ref=m.Question),
    ), ("pack", "question")),
    Resource("templates", m.PlanTemplate, "template", "Week templates", "Admin", (
        Field("name", "Name", limit=80), Field("description", "Description", required=False, limit=200),
    ), ("name", "description")),
    Resource("template-items", m.TemplateItem, "activity", "Template activities", "Admin", (
        Field("template_id", "Template", ref=m.PlanTemplate), Field("title", "Activity"),
        Field("minutes", "Minutes", "integer", low=5, high=480),
        Field("times_per_week", "Times a week", "integer", low=1, high=14),
    ), ("title", "template", "minutes", "times_per_week")),
    Resource("pack-templates", m.PackTemplate, "pack template", "Pack templates", "Admin", (
        Field("pack_id", "Pack", ref=m.RolePack), Field("template_id", "Template", ref=m.PlanTemplate),
    ), ("pack", "template")),
    Resource("life-areas", m.LifeArea, "life area", "Life areas", "Admin", (
        Field("name", "Name", limit=60),
    ), ("name",)),
    Resource("platforms", m.Platform, "platform", "Platforms", "Admin", (
        Field("name", "Name", limit=40), Field("best_format", "Best format", limit=80),
        Field("caption_limit", "Caption limit", "integer", low=1, high=100_000),
    ), ("name", "best_format", "caption_limit")),
]
RESOURCES = {resource.slug: resource for resource in ALL_RESOURCES}
BY_MODEL = {resource.model: resource for resource in ALL_RESOURCES}


def get_resource(slug, user):
    """Look up a record type, hiding admin ones from everybody else."""
    resource = RESOURCES.get(slug)
    if resource is None or (resource.is_admin and not user.is_admin):
        return None
    return resource


def grouped_resources(user):
    groups = {}
    for resource in ALL_RESOURCES:
        if user.is_admin or not resource.is_admin:
            groups.setdefault(resource.group, []).append(resource)
    return groups


def count_records(user):
    """How many records of each type the user has, counted in one query."""
    resources = [resource for group in grouped_resources(user).values() for resource in group]
    totals = [
        resource.query(user).with_only_columns(
            func.count(resource.model.id), maintain_column_froms=True
        ).scalar_subquery()
        for resource in resources
    ]
    row = db.session.execute(select(*totals)).one()
    return {resource.slug: total for resource, total in zip(resources, row)}
