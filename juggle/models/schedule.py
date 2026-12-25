"""When a person is free, when they are not, and what is booked."""
from calendar import day_name
from datetime import date

from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key

ROUTINE_DAYS = {"daily": range(7), "weekdays": range(5), "weekends": (5, 6)}


class AvailabilityWindow(db.Model):
    """Overrides the wake-to-sleep hours for one weekday."""

    __table_args__ = (db.CheckConstraint("end_time > start_time"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    weekday = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    user = db.relationship("User", backref=children_of("availability_windows"))


class FixedCommitment(db.Model):
    """A class, shift or meeting at a set time, every week or once."""

    __table_args__ = (db.CheckConstraint("end_time > start_time"),)
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    title = db.Column(db.String(120), nullable=False)
    weekday = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    starts_on = db.Column(db.Date)
    ends_on = db.Column(db.Date)
    location = db.Column(db.String(120))
    user_role = db.relationship("UserRolePack", backref=children_of("commitments"))

    @property
    def happens(self):
        if self.starts_on and self.starts_on == self.ends_on:
            return f"{self.starts_on:%a %d %b %Y}, once"
        return f"Every {day_name[self.weekday]}"

    def occurs_on(self, day):
        return (
            day.weekday() == self.weekday
            and (self.starts_on is None or day >= self.starts_on)
            and (self.ends_on is None or day <= self.ends_on)
        )

    def __str__(self):
        return self.title


class Routine(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    name = db.Column(db.String(80), nullable=False)
    days = db.Column(db.String(10), nullable=False, default="daily")
    start_time = db.Column(db.Time, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    user_role = db.relationship("UserRolePack", backref=children_of("routines"))

    @property
    def total_minutes(self):
        return sum(step.minutes for step in self.steps)

    def occurs_on(self, day):
        return day.weekday() in ROUTINE_DAYS[self.days]

    def __str__(self):
        return self.name


class RoutineStep(db.Model):
    __table_args__ = (db.CheckConstraint("minutes > 0"),)
    id = db.Column(db.Integer, primary_key=True)
    routine_id = foreign_key("routine.id")
    title = db.Column(db.String(120), nullable=False)
    minutes = db.Column(db.Integer, nullable=False, default=10)
    position = db.Column(db.Integer, nullable=False, default=1)
    routine = db.relationship(
        "Routine", backref=children_of("steps", order_by="RoutineStep.position")
    )

    def __str__(self):
        return self.title


class RoutineLog(TimestampMixin, db.Model):
    __table_args__ = (db.UniqueConstraint("routine_id", "logged_on"),)
    id = db.Column(db.Integer, primary_key=True)
    routine_id = foreign_key("routine.id")
    logged_on = db.Column(db.Date, nullable=False, default=date.today)
    note = db.Column(db.String(200))
    routine = db.relationship("Routine", backref=children_of("logs"))


class TimeBlock(db.Model):
    """One booked block. Minutes count from midnight, so 1440 is end of day."""

    __table_args__ = (db.CheckConstraint("end_minute > start_minute"),)
    id = db.Column(db.Integer, primary_key=True)
    plan_version_id = foreign_key("plan_version.id")
    user_role_id = foreign_key("user_role_pack.id", nullable=True)
    task_id = foreign_key("task.id", nullable=True)
    content_item_id = foreign_key("content_item.id", nullable=True)
    title = db.Column(db.String(160), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    day = db.Column(db.Date, nullable=False, index=True)
    start_minute = db.Column(db.Integer, nullable=False)
    end_minute = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(10), nullable=False, default="planned")
    started_at = db.Column(db.DateTime)
    plan_version = db.relationship(
        "PlanVersion",
        backref=children_of("blocks", order_by="TimeBlock.day, TimeBlock.start_minute"),
    )
    user_role = db.relationship("UserRolePack", backref=children_of("time_blocks"))
    task = db.relationship("Task", backref=children_of("time_blocks"))
    content_item = db.relationship("ContentItem", backref=children_of("time_blocks"))

    @property
    def minutes(self):
        return self.end_minute - self.start_minute
