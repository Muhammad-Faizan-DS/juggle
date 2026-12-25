"""Check-ins, weekly reviews, feedback and notifications."""
from datetime import date

from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class CheckIn(TimestampMixin, db.Model):
    __table_args__ = (
        db.UniqueConstraint("user_id", "checked_on"),
        db.CheckConstraint("energy BETWEEN 1 AND 5"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    checked_on = db.Column(db.Date, nullable=False, default=date.today)
    energy = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(300))
    user = db.relationship("User", backref=children_of("check_ins"))


class WeeklyReview(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(
        db.Integer, db.ForeignKey("plan.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    wins = db.Column(db.Text)
    blockers = db.Column(db.Text)
    planned_minutes = db.Column(db.Integer, nullable=False, default=0)
    done_minutes = db.Column(db.Integer, nullable=False, default=0)
    plan = db.relationship("Plan", backref=children_of("review", uselist=False))


class PlanAdjustment(TimestampMixin, db.Model):
    """Why a plan changed part-way through the week."""

    id = db.Column(db.Integer, primary_key=True)
    plan_version_id = foreign_key("plan_version.id")
    reason = db.Column(db.String(200), nullable=False)
    lost_minutes = db.Column(db.Integer, nullable=False, default=0)
    plan_version = db.relationship("PlanVersion", backref=children_of("adjustments"))


class CoachComment(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    plan_id = foreign_key("plan.id")
    author_id = foreign_key("user.id")
    body = db.Column(db.String(500), nullable=False)
    plan = db.relationship("Plan", backref=children_of("comments"))
    author = db.relationship("User", backref=children_of("coach_comments"))


class Notification(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    message = db.Column(db.String(300), nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    user = db.relationship("User", backref=children_of("notifications"))
