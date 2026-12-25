"""Goals, templates, rules and the generated weekly plans."""
from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class LifeArea(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False, unique=True)

    def __str__(self):
        return self.name


class Goal(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    life_area_id = foreign_key("life_area.id", nullable=True)
    title = db.Column(db.String(120), nullable=False)
    why = db.Column(db.String(300))
    due_date = db.Column(db.Date)
    status = db.Column(db.String(10), nullable=False, default="active")
    user_role = db.relationship("UserRolePack", backref=children_of("goals"))
    life_area = db.relationship("LifeArea", backref=children_of("goals"))

    def __str__(self):
        return self.title


class GoalTarget(db.Model):
    __table_args__ = (db.CheckConstraint("target_value > 0"),)
    id = db.Column(db.Integer, primary_key=True)
    goal_id = foreign_key("goal.id")
    metric = db.Column(db.String(80), nullable=False)
    period = db.Column(db.String(10), nullable=False, default="weekly")
    target_value = db.Column(db.Integer, nullable=False)
    current_value = db.Column(db.Integer, nullable=False, default=0)
    goal = db.relationship("Goal", backref=children_of("targets"))

    def __str__(self):
        return self.metric


class PlanTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    description = db.Column(db.String(200))

    def __str__(self):
        return self.name


class TemplateItem(db.Model):
    __table_args__ = (db.CheckConstraint("minutes > 0"), db.CheckConstraint("times_per_week > 0"))
    id = db.Column(db.Integer, primary_key=True)
    template_id = foreign_key("plan_template.id")
    title = db.Column(db.String(120), nullable=False)
    minutes = db.Column(db.Integer, nullable=False, default=60)
    times_per_week = db.Column(db.Integer, nullable=False, default=1)
    template = db.relationship(
        "PlanTemplate", backref=children_of("items", order_by="TemplateItem.id")
    )

    def __str__(self):
        return self.title


class PlanningRule(db.Model):
    """A personal limit the planner must respect."""

    __table_args__ = (db.UniqueConstraint("user_id", "kind", "value"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    kind = db.Column(db.String(20), nullable=False)
    value = db.Column(db.String(10), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User", backref=children_of("planning_rules"))

    def __str__(self):
        return f"{self.kind.replace('_', ' ')}: {self.value}"


class Plan(TimestampMixin, db.Model):
    """One user's plan for one week. Its content lives in versions."""

    __table_args__ = (db.UniqueConstraint("user_id", "week_start"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    week_start = db.Column(db.Date, nullable=False)
    starts_on = db.Column(db.Date, nullable=False)  # later than Monday if planned mid-week
    focus_role_id = foreign_key("user_role_pack.id", nullable=True)
    user = db.relationship("User", backref=children_of("plans"))
    focus_role = db.relationship("UserRolePack", backref=children_of("focus_plans"))


class PlanVersion(TimestampMixin, db.Model):
    __table_args__ = (db.UniqueConstraint("plan_id", "number"),)
    id = db.Column(db.Integer, primary_key=True)
    plan_id = foreign_key("plan.id")
    number = db.Column(db.Integer, nullable=False)
    capacity_minutes = db.Column(db.Integer, nullable=False, default=0)
    requested_minutes = db.Column(db.Integer, nullable=False, default=0)
    scheduled_minutes = db.Column(db.Integer, nullable=False, default=0)
    role_summary = db.Column(db.JSON, nullable=False, default=list)
    warnings = db.Column(db.JSON, nullable=False, default=list)
    plan = db.relationship(
        "Plan", backref=children_of("versions", order_by="PlanVersion.number.desc()")
    )
