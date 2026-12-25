"""Signup questions, the answers people give, and their profile."""
from datetime import time

from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class Profile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    timezone = db.Column(db.String(60), nullable=False, default="UTC")
    wake_time = db.Column(db.Time, nullable=False, default=time(7, 0))
    sleep_time = db.Column(db.Time, nullable=False, default=time(23, 0))
    peak_energy = db.Column(db.String(10), nullable=False, default="morning")
    block_minutes = db.Column(db.Integer, nullable=False, default=60)
    buffer_percent = db.Column(db.Integer, nullable=False, default=40)
    user = db.relationship("User", backref=children_of("profile", uselist=False))


class Questionnaire(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    def __str__(self):
        return self.name


class Question(db.Model):
    """`target` says what an answer changes; see services/intake_service.py."""

    id = db.Column(db.Integer, primary_key=True)
    questionnaire_id = foreign_key("questionnaire.id")
    text = db.Column(db.String(200), nullable=False)
    help_text = db.Column(db.String(200))
    kind = db.Column(db.String(10), nullable=False)
    target = db.Column(db.String(100), nullable=False)
    default_value = db.Column(db.String(60))
    position = db.Column(db.Integer, nullable=False, default=0)
    questionnaire = db.relationship("Questionnaire", backref=children_of("questions"))

    def __str__(self):
        return self.text


class QuestionOption(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    question_id = foreign_key("question.id")
    value = db.Column(db.String(60), nullable=False)
    label = db.Column(db.String(80), nullable=False)
    question = db.relationship(
        "Question", backref=children_of("options", order_by="QuestionOption.id")
    )

    def __str__(self):
        return self.label


class IntakeSession(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    questionnaire_id = foreign_key("questionnaire.id")
    user = db.relationship("User", backref=children_of("intake_sessions"))
    questionnaire = db.relationship("Questionnaire", backref=children_of("sessions"))


class Answer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_id = foreign_key("intake_session.id")
    question_id = foreign_key("question.id")
    user_role_id = foreign_key("user_role_pack.id", nullable=True)
    value = db.Column(db.String(300), nullable=False)
    session = db.relationship("IntakeSession", backref=children_of("answers"))
    question = db.relationship("Question", backref=children_of("answers"))
    user_role = db.relationship("UserRolePack", backref=children_of("answers"))
