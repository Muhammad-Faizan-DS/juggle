"""AI apps that a person has connected to their account."""
from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class AiConnection(TimestampMixin, db.Model):
    """One app one person allowed. Codes and keys are kept only as SHA-256 fingerprints."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = foreign_key("user.id")
    app_name = db.Column(db.String(60), nullable=False)
    client_hash = db.Column(db.String(64), nullable=False)
    can_change = db.Column(db.Boolean, nullable=False, default=False)
    # The one-time code, used once to collect the first keys.
    code_hash = db.Column(db.String(64), unique=True)
    code_challenge = db.Column(db.String(64))
    redirect_uri = db.Column(db.Text)
    # The keys. The short one opens Juggle; the long one only fetches a new pair.
    access_hash = db.Column(db.String(64), unique=True)
    refresh_hash = db.Column(db.String(64), unique=True)
    old_refresh_hash = db.Column(db.String(64), index=True)
    expires_at = db.Column(db.DateTime, nullable=False)  # of the code, then of the short key
    last_used_at = db.Column(db.DateTime)
    user = db.relationship("User", backref=children_of("ai_connections"))

    def __str__(self):
        return self.app_name
