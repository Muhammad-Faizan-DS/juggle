"""Ready-made role packs and the life roles each user holds."""
from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class RolePack(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False, unique=True)
    description = db.Column(db.String(200), nullable=False)
    color = db.Column(db.String(7), nullable=False, default="#4f6bed")
    default_weekly_hours = db.Column(db.Integer, nullable=False, default=5)
    is_personal = db.Column(db.Boolean, nullable=False, default=False)
    life_area_id = foreign_key("life_area.id", nullable=True)
    life_area = db.relationship("LifeArea", backref=children_of("role_packs"))

    def __str__(self):
        return self.name


class UserRolePack(TimestampMixin, db.Model):
    """A role in someone's life. `pack` is empty for roles they made themselves."""

    __table_args__ = (
        db.UniqueConstraint("user_id", "name"),
        db.CheckConstraint("priority BETWEEN 1 AND 5"),
        db.CheckConstraint("weekly_hours BETWEEN 0 AND 100"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    pack_id = foreign_key("role_pack.id", nullable=True)
    name = db.Column(db.String(60), nullable=False)
    color = db.Column(db.String(7), nullable=False, default="#4f6bed")
    priority = db.Column(db.Integer, nullable=False, default=3)
    weekly_hours = db.Column(db.Integer, nullable=False, default=5)
    weekly_limit_hours = db.Column(db.Integer)
    people = db.Column(db.String(200))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    has_fixed_times = db.Column(db.Boolean, nullable=False, default=True)
    has_deadlines = db.Column(db.Boolean, nullable=False, default=True)
    has_projects = db.Column(db.Boolean, nullable=False, default=True)
    has_repeating_work = db.Column(db.Boolean, nullable=False, default=True)
    has_goals = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User", backref=children_of("life_roles"))
    pack = db.relationship("RolePack", backref=children_of("user_roles"))

    @property
    def is_personal(self):
        return bool(self.pack and self.pack.is_personal)

    def __str__(self):
        return self.name


class PackQuestion(db.Model):
    __table_args__ = (db.UniqueConstraint("pack_id", "question_id"),)
    id = db.Column(db.Integer, primary_key=True)
    pack_id = foreign_key("role_pack.id")
    question_id = foreign_key("question.id")
    pack = db.relationship("RolePack", backref=children_of("pack_questions"))
    question = db.relationship("Question", backref=children_of("pack_questions"))


class PackTemplate(db.Model):
    __table_args__ = (db.UniqueConstraint("pack_id", "template_id"),)
    id = db.Column(db.Integer, primary_key=True)
    pack_id = foreign_key("role_pack.id")
    template_id = foreign_key("plan_template.id")
    pack = db.relationship("RolePack", backref=children_of("pack_templates"))
    template = db.relationship("PlanTemplate", backref=children_of("pack_templates"))
