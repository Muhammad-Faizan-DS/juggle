"""Turns saved ideas into scheduled posts for each platform."""
from datetime import datetime, timedelta

from sqlalchemy import select

from ..extensions import db
from ..models import (
    ContentIdea,
    ContentItem,
    ContentPillar,
    PlatformAccount,
    PlatformPost,
    PostingSlot,
    UserRolePack,
)
from .clock import local_now


def open_slots(user, week_start):
    """Posting slots this week that are still ahead and have no post yet."""
    now = local_now(user)
    slots = db.session.scalars(
        select(PostingSlot)
        .join(PlatformAccount)
        .join(UserRolePack)
        .where(UserRolePack.user_id == user.id, UserRolePack.is_active)
    ).all()
    booked = db.session.execute(
        select(PlatformPost.account_id, PlatformPost.scheduled_at)
        .join(PlatformAccount)
        .join(UserRolePack)
        .where(UserRolePack.user_id == user.id)
    )
    taken = {(account_id, when) for account_id, when in booked}
    result = []
    for slot in slots:
        when = datetime.combine(week_start + timedelta(days=slot.weekday), slot.post_time)
        if when > now and (slot.account_id, when) not in taken:
            result.append((when, slot.account))
    return sorted(result, key=lambda pair: (pair[0], pair[1].id))


def next_idea(role_id):
    return db.session.scalar(
        select(ContentIdea)
        .join(ContentPillar)
        .where(ContentPillar.user_role_id == role_id, ContentIdea.is_used.is_(False))
        .order_by(ContentIdea.id)
        .limit(1)
    )


def fill_week(user, week_start):
    """Fill open slots. Posts on the same day reuse one idea across platforms.

    Returns (posts created, slots left empty because ideas ran out).
    """
    today = local_now(user).date()
    items, created, empty = {}, 0, 0
    for when, account in open_slots(user, week_start):
        key = (account.user_role_id, when.date())
        if key not in items:
            idea = next_idea(account.user_role_id)
            if idea is None:
                empty += 1
                continue
            idea.is_used = True
            items[key] = ContentItem(
                user_role_id=account.user_role_id, idea_id=idea.id, title=idea.title,
                due_date=max(today, when.date() - timedelta(days=1)),
            )
            db.session.add(items[key])
            db.session.flush()
        db.session.add(
            PlatformPost(content_item_id=items[key].id, account_id=account.id, scheduled_at=when)
        )
        created += 1
    db.session.commit()
    return created, empty
