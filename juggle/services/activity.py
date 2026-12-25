"""Activity history and notifications. The caller commits."""
from sqlalchemy import select, update

from ..extensions import db
from ..models import AuditLog, Notification, User


def take_turn(user_id):
    """One change at a time for each person, so a double click or a second tab cannot clash.

    The lock holds until the next commit. SQLite cannot lock a row, but any write makes
    other writers wait, so there we save the person's id over itself.
    """
    if db.session.get_bind().dialect.name == "sqlite":
        lock = update(User).where(User.id == user_id).values(id=User.id)
    else:
        lock = select(User.id).where(User.id == user_id).with_for_update()
    db.session.execute(lock)


def record(user, action, subject):
    db.session.add(AuditLog(user_id=user.id, action=action, subject=str(subject)[:200]))


def notify(user_id, message):
    db.session.add(Notification(user_id=user_id, message=message[:300]))
