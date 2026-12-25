"""Projects, tasks and logged time."""
from datetime import date

from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class Project(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    goal_id = foreign_key("goal.id", nullable=True)
    name = db.Column(db.String(120), nullable=False)
    client = db.Column(db.String(120))
    due_date = db.Column(db.Date)
    status = db.Column(db.String(10), nullable=False, default="active")
    user_role = db.relationship("UserRolePack", backref=children_of("projects"))
    goal = db.relationship("Goal", backref=children_of("projects"))

    def __str__(self):
        return self.name


class Milestone(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = foreign_key("project.id")
    title = db.Column(db.String(120), nullable=False)
    due_date = db.Column(db.Date)
    is_done = db.Column(db.Boolean, nullable=False, default=False)
    project = db.relationship("Project", backref=children_of("milestones"))

    def __str__(self):
        return self.title


class Task(TimestampMixin, db.Model):
    __table_args__ = (
        db.CheckConstraint("estimated_minutes > 0"),
        db.CheckConstraint("priority BETWEEN 1 AND 5"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    project_id = foreign_key("project.id", nullable=True)
    milestone_id = foreign_key("milestone.id", nullable=True)
    title = db.Column(db.String(160), nullable=False)
    notes = db.Column(db.Text)
    due_date = db.Column(db.Date, index=True)
    estimated_minutes = db.Column(db.Integer, nullable=False, default=60)
    priority = db.Column(db.Integer, nullable=False, default=3)
    status = db.Column(db.String(10), nullable=False, default="open")
    user_role = db.relationship("UserRolePack", backref=children_of("tasks"))
    project = db.relationship("Project", backref=children_of("tasks"))
    milestone = db.relationship("Milestone", backref=children_of("tasks"))

    def __str__(self):
        return self.title


class TaskDependency(db.Model):
    """`task` cannot start until `depends_on` is finished."""

    __table_args__ = (
        db.UniqueConstraint("task_id", "depends_on_id"),
        db.CheckConstraint("task_id != depends_on_id"),
    )
    id = db.Column(db.Integer, primary_key=True)
    task_id = foreign_key("task.id")
    depends_on_id = foreign_key("task.id")
    task = db.relationship("Task", foreign_keys=[task_id], backref=children_of("dependencies"))
    depends_on = db.relationship(
        "Task", foreign_keys=[depends_on_id], backref=children_of("dependents")
    )


class RecurrenceRule(db.Model):
    """Repeats a task several times a week until it is closed or the date passes."""

    __table_args__ = (
        db.CheckConstraint("times_per_week BETWEEN 1 AND 14"),
        db.CheckConstraint("minutes > 0"),
    )
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(
        db.Integer, db.ForeignKey("task.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    times_per_week = db.Column(db.Integer, nullable=False, default=1)
    minutes = db.Column(db.Integer, nullable=False, default=60)
    until = db.Column(db.Date)
    task = db.relationship("Task", backref=children_of("recurrence", uselist=False))


class TimeEntry(TimestampMixin, db.Model):
    """Time really spent. Finishing a planned block creates one automatically."""

    __table_args__ = (db.CheckConstraint("minutes > 0"),)
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    task_id = foreign_key("task.id", nullable=True)
    content_item_id = foreign_key("content_item.id", nullable=True)
    time_block_id = foreign_key("time_block.id", nullable=True)
    spent_on = db.Column(db.Date, nullable=False, default=date.today)
    minutes = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(200))
    user_role = db.relationship("UserRolePack", backref=children_of("time_entries"))
    task = db.relationship("Task", backref=children_of("time_entries"))
    content_item = db.relationship("ContentItem", backref=children_of("time_entries"))
    time_block = db.relationship("TimeBlock", backref=children_of("time_entries"))
