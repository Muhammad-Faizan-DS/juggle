"""Activity history and notifications. The caller commits."""
from ..extensions import db
from ..models import AuditLog, Notification


def record(user, action, subject):
    db.session.add(AuditLog(user_id=user.id, action=action, subject=str(subject)[:200]))


def notify(user_id, message):
    db.session.add(Notification(user_id=user_id, message=message[:300]))
