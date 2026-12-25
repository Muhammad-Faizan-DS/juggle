"""Small helpers shared by every model."""
from datetime import datetime, timezone

from ..extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


def foreign_key(target, nullable=False, ondelete=None):
    """Indexed foreign key. Required parents cascade; optional ones become NULL."""
    ondelete = ondelete or ("SET NULL" if nullable else "CASCADE")
    return db.Column(
        db.Integer, db.ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True
    )


def children_of(name, **options):
    """Backref for the 'many' side; the database handles deletes."""
    return db.backref(name, passive_deletes="all", **options)
