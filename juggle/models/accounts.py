"""Users, organizations and access control."""
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class User(TimestampMixin, db.Model):
    # Never reuse a deleted user's id: an old login cookie could match it.
    __table_args__ = {"sqlite_autoincrement": True}
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __str__(self):
        return self.name


class Role(db.Model):
    """What a member may do inside an organization (not a life role)."""

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(30), nullable=False, unique=True)
    can_view_plans = db.Column(db.Boolean, nullable=False, default=False)
    can_manage_members = db.Column(db.Boolean, nullable=False, default=False)

    def __str__(self):
        return self.name


class Organization(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = foreign_key("user.id")
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(300))
    owner = db.relationship("User", backref=children_of("owned_organizations"))

    def __str__(self):
        return self.name


class Membership(TimestampMixin, db.Model):
    __table_args__ = (db.UniqueConstraint("organization_id", "user_id"),)
    id = db.Column(db.Integer, primary_key=True)
    organization_id = foreign_key("organization.id")
    user_id = foreign_key("user.id")
    role_id = foreign_key("role.id", ondelete="RESTRICT")
    status = db.Column(db.String(10), nullable=False, default="invited")
    organization = db.relationship("Organization", backref=children_of("memberships"))
    user = db.relationship("User", backref=children_of("memberships"))
    role = db.relationship("Role", backref=children_of("memberships"))


class Subscription(TimestampMixin, db.Model):
    """The plan an organization is on. No payments are taken in version 1."""

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer, db.ForeignKey("organization.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    tier = db.Column(db.String(20), nullable=False, default="trial")
    seats = db.Column(db.Integer, db.CheckConstraint("seats > 0"), nullable=False, default=10)
    organization = db.relationship(
        "Organization", backref=children_of("subscription", uselist=False)
    )


class AuditLog(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    action = db.Column(db.String(30), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    user = db.relationship("User", backref=children_of("audit_logs"))
