"""Content planning across social platforms."""
from ..extensions import db
from .base import TimestampMixin, children_of, foreign_key


class Platform(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(40), nullable=False, unique=True)
    best_format = db.Column(db.String(80), nullable=False)
    caption_limit = db.Column(db.Integer, nullable=False, default=2200)

    def __str__(self):
        return self.name


class PlatformAccount(db.Model):
    __table_args__ = (db.UniqueConstraint("user_role_id", "platform_id", "handle"),)
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    platform_id = foreign_key("platform.id", ondelete="RESTRICT")
    handle = db.Column(db.String(80), nullable=False)
    user_role = db.relationship("UserRolePack", backref=children_of("platform_accounts"))
    platform = db.relationship("Platform", backref=children_of("accounts"))

    def __str__(self):
        return f"{self.platform} ({self.handle})"


class ContentPillar(db.Model):
    """A theme someone keeps coming back to."""

    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(200))
    user_role = db.relationship("UserRolePack", backref=children_of("content_pillars"))

    def __str__(self):
        return self.name


class ContentIdea(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pillar_id = foreign_key("content_pillar.id")
    title = db.Column(db.String(160), nullable=False)
    notes = db.Column(db.Text)
    is_used = db.Column(db.Boolean, nullable=False, default=False)
    pillar = db.relationship("ContentPillar", backref=children_of("ideas"))

    def __str__(self):
        return self.title


class ContentItem(TimestampMixin, db.Model):
    """A piece being made. It can be posted to several platforms."""

    __table_args__ = (db.CheckConstraint("production_minutes > 0"),)
    id = db.Column(db.Integer, primary_key=True)
    user_role_id = foreign_key("user_role_pack.id")
    idea_id = foreign_key("content_idea.id", nullable=True)
    title = db.Column(db.String(160), nullable=False)
    stage = db.Column(db.String(10), nullable=False, default="draft")
    production_minutes = db.Column(db.Integer, nullable=False, default=60)
    due_date = db.Column(db.Date)
    user_role = db.relationship("UserRolePack", backref=children_of("content_items"))
    idea = db.relationship("ContentIdea", backref=children_of("content_items"))

    def __str__(self):
        return self.title


class PostingSlot(db.Model):
    __table_args__ = (db.UniqueConstraint("account_id", "weekday", "post_time"),)
    id = db.Column(db.Integer, primary_key=True)
    account_id = foreign_key("platform_account.id")
    weekday = db.Column(db.Integer, nullable=False)
    post_time = db.Column(db.Time, nullable=False)
    account = db.relationship("PlatformAccount", backref=children_of("posting_slots"))


class PlatformPost(TimestampMixin, db.Model):
    __table_args__ = (db.UniqueConstraint("account_id", "scheduled_at"),)
    id = db.Column(db.Integer, primary_key=True)
    content_item_id = foreign_key("content_item.id")
    account_id = foreign_key("platform_account.id")
    scheduled_at = db.Column(db.DateTime, nullable=False)
    caption = db.Column(db.Text)
    status = db.Column(db.String(10), nullable=False, default="draft")
    content_item = db.relationship("ContentItem", backref=children_of("posts"))
    account = db.relationship("PlatformAccount", backref=children_of("posts"))

    def __str__(self):
        return f"{self.content_item} on {self.account.platform}"


class PostMetric(db.Model):
    __table_args__ = (db.UniqueConstraint("post_id", "measured_on"),)
    id = db.Column(db.Integer, primary_key=True)
    post_id = foreign_key("platform_post.id")
    measured_on = db.Column(db.Date, nullable=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    likes = db.Column(db.Integer, nullable=False, default=0)
    comments = db.Column(db.Integer, nullable=False, default=0)
    post = db.relationship("PlatformPost", backref=children_of("metrics"))
