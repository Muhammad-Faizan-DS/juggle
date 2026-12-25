"""Activity history and notifications. The caller commits."""
from sqlalchemy import select

from ..extensions import db
from ..models import AuditLog, Notification, User


def take_turn(user_id):
    """One change at a time for each person, so a double click or a second tab cannot clash.

    Postgres holds the lock until the next commit. SQLite ignores it.
    """
    db.session.execute(select(User.id).where(User.id == user_id).with_for_update())


def record(user, action, subject):
    db.session.add(AuditLog(user_id=user.id, action=action, subject=str(subject)[:200]))


def notify(user_id, message):
    db.session.add(Notification(user_id=user_id, message=message[:300]))
