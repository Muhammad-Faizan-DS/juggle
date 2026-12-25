"""Everything about posts: finding ideas, planning, writing, posting and what worked."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import (
    ContentIdea,
    ContentItem,
    ContentPillar,
    PlatformAccount,
    PlatformPost,
    PostingSlot,
    PostMetric,
    UserRolePack,
)
from .activity import take_turn
from .clock import local_now, monday_of

POST_TIME = time(18)
SOON = timedelta(days=1)
RESULTS_AFTER = timedelta(days=1)  # give a post a day before asking how it did
LOOK_BACK = timedelta(days=7)
LOOK_AHEAD = timedelta(days=14)
FURTHEST = timedelta(days=90)
SPARKS_SHOWN = 4
SPARKS = (
    "{}: 3 mistakes to skip", "{}: what nobody tells you", "{}: how I started",
    "{}, explained in one minute", "The truth about {}", "{}: my tools and why I use them",
    "A day in my life: {}", "{}: the question I get most", "{}: before and after",
    "What I changed my mind about: {}", "{}: 5 quick tips", "{}: what I'd do starting today",
)
OPENERS = (
    "Most people get this wrong:", "I wish I knew this sooner:", "Nobody talks about this:",
    "Here's what I learned:", "Quick question:",
)
ENDINGS = (
    "What would you add?", "Save this for later.", "Send this to someone who needs it.",
    "Follow for more.",
)
LINKS = {
    "Instagram": "https://www.instagram.com/", "TikTok": "https://www.tiktok.com/",
    "YouTube": "https://studio.youtube.com/", "LinkedIn": "https://www.linkedin.com/feed/",
    "X": "https://x.com/", "Facebook": "https://www.facebook.com/",
}


# --- Planning ideas into posting times -----------------------------------------------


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


def book(idea, spots, today):
    """Turn an idea into one piece with a post in each spot. All spots are on the same day."""
    first, account = spots[0]
    idea.is_used = True
    item = ContentItem(
        user_role_id=account.user_role_id, idea_id=idea.id, title=idea.title,
        due_date=max(today, first.date() - timedelta(days=1)),
    )
    db.session.add(item)
    db.session.flush()
    for when, account in spots:
        db.session.add(PlatformPost(content_item_id=item.id, account_id=account.id, scheduled_at=when))
    db.session.flush()


def fill_week(user, week_start):
    """Fill open slots. Posts on the same day reuse one idea across platforms.

    Returns (posts created, slots left empty because ideas ran out).
    """
    today = local_now(user).date()
    groups, created, empty = {}, 0, 0
    for when, account in open_slots(user, week_start):
        groups.setdefault((account.user_role_id, when.date()), []).append((when, account))
    for (role_id, _day), spots in groups.items():
        idea = next_idea(role_id)
        if idea is None:
            empty += len(spots)
        else:
            book(idea, spots, today)
            created += len(spots)
    db.session.commit()
    return created, empty


def place_idea(user, idea, week=None):
    """Find a new idea a day: this week, the week on screen, or the next free day if nothing is coming.

    True if any post was added. Otherwise the idea waits in the jar.
    """
    now = local_now(user)
    this_week = monday_of(now.date())
    weeks = [this_week]
    if week and this_week < week <= this_week + FURTHEST:
        weeks.append(monday_of(week))
    created = sum(fill_week(user, monday)[0] for monday in weeks)
    if not idea.is_used and not has_upcoming(user, now):
        return plan_idea(user, idea) or created > 0
    return created > 0


def has_upcoming(user, now):
    return db.session.scalar(
        select(PlatformPost.id).join(PlatformAccount).join(UserRolePack)
        .where(UserRolePack.user_id == user.id, UserRolePack.is_active, PlatformPost.scheduled_at > now)
        .limit(1)
    ) is not None


def plan_idea(user, idea):
    """Give one idea the next free posting day, this week or next. False if there is none."""
    take_turn(user.id)
    db.session.refresh(idea)
    today = local_now(user).date()
    for monday in (monday_of(today), monday_of(today) + timedelta(days=7)):
        spots = [
            spot for spot in open_slots(user, monday)
            if spot[1].user_role_id == idea.pillar.user_role_id
        ]
        if spots and not idea.is_used:
            book(idea, [spot for spot in spots if spot[0].date() == spots[0][0].date()], today)
            db.session.commit()
            return True
    db.session.commit()
    return idea.is_used


def add_posting_times(account, posts):
    """Spread a number of posts evenly over the week."""
    for index in range(posts):
        db.session.add(
            PostingSlot(account_id=account.id, weekday=index * 7 // posts, post_time=POST_TIME)
        )


def sparks(topics, used_titles, page=0):
    """A few ready-made ideas about the person's own topics: (topic, title)."""
    fresh = []
    for pattern in SPARKS:
        for topic in topics:
            title = pattern.format(topic.name)
            if title not in used_titles:
                fresh.append((topic, title))
    start = page * SPARKS_SHOWN % len(fresh) if fresh else 0
    return (fresh[start:] + fresh[:start])[:SPARKS_SHOWN]


# --- Writing and posting -------------------------------------------------------------


def caption_problem(account, caption):
    limit = account.platform.caption_limit
    if len(caption or "") > limit:
        return f"{account.platform} captions can have at most {limit} characters."
    return None


def settle_stage(item):
    """A piece is finished once none of its posts is a draft. True if that changes the plan."""
    statuses = {post.status for post in item.posts}
    before = item.stage
    if "draft" not in statuses:
        item.stage = "ready" if "scheduled" in statuses else "published"
    return before == "draft" and item.stage != "draft"


def mark_ready(post):
    post.status = "scheduled"
    return settle_stage(post.content_item)


def mark_published(post):
    post.status = "published"
    return settle_stage(post.content_item)


def reopen(post):
    """Back to writing, so the plan keeps time for it again."""
    post.status = post.content_item.stage = "draft"


def share_caption(post):
    """Copy the words to the same piece on other platforms. Returns the platforms where they fit."""
    copied = []
    for other in post.content_item.posts:
        if other.id != post.id and other.status == "draft":
            if not caption_problem(other.account, post.caption):
                other.caption = post.caption
                copied.append(other.account.platform.name)
    return copied


# --- Results --------------------------------------------------------------------------


def save_results(post, day, numbers):
    """One set of numbers a day. Saving again the same day corrects them."""
    metric = db.session.scalar(
        select(PostMetric).where(PostMetric.post_id == post.id, PostMetric.measured_on == day)
    )
    if metric is None:
        metric = PostMetric(post_id=post.id, measured_on=day)
        db.session.add(metric)
    for name, number in numbers.items():
        setattr(metric, name, number)
    db.session.commit()


def results(user):
    """The newest numbers of each post, most views first, and average views per platform."""
    metrics = db.session.scalars(
        select(PostMetric).join(PlatformPost).join(PlatformAccount).join(UserRolePack)
        .options(joinedload(PostMetric.post))
        .where(UserRolePack.user_id == user.id).order_by(PostMetric.measured_on)
    )
    newest = {metric.post_id: metric for metric in metrics}
    ranked = sorted(newest.values(), key=lambda metric: metric.views, reverse=True)
    views = {}
    for metric in ranked:
        views.setdefault(metric.post.account.platform.name, []).append(metric.views)
    averages = [(name, round(sum(each) / len(each))) for name, each in views.items()]
    return ranked, sorted(averages, key=lambda pair: pair[1], reverse=True)


# --- The one next move ----------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """`kind` picks the buttons in content/_move.html."""

    kind: str
    title: str
    text: str = ""
    post: object = None
    account: object = None
    week: object = None  # the week to fill, if it is not the one on screen


def next_move(user, now, accounts, topics, ideas, spots):
    """What to do for the posts now. The first rule that fits wins, like on the Now page."""
    posts = db.session.scalars(
        select(PlatformPost).join(PlatformAccount).join(UserRolePack)
        .options(joinedload(PlatformPost.content_item), joinedload(PlatformPost.account))
        .where(UserRolePack.user_id == user.id, PlatformPost.scheduled_at >= now - LOOK_BACK,
               PlatformPost.scheduled_at <= now + LOOK_AHEAD)
        .order_by(PlatformPost.scheduled_at, PlatformPost.id)
    ).all()
    for post in posts:
        if post.status != "published" and post.scheduled_at <= now:
            platform = post.account.platform
            text = f"It's time to share this on {platform}."
            if post.scheduled_at.date() < now.date():
                text = f"It was planned for {post.scheduled_at:%A} on {platform}. Did it go out?"
            return Move("due", f"Post “{post.content_item}”", text, post)
    if not topics:
        return Move("topic", "What do you post about?", "One topic is enough. I'll find ideas for it.",
                    account=accounts[0])
    for account in accounts:
        if not account.posting_slots and not any(post.account_id == account.id for post in posts):
            return Move("times", f"How often do you want to post on {account.platform}?",
                        "Times a week. I'll spread them out.", account=account)
    drafts = [post for post in posts if post.status == "draft"]
    unmeasured = [
        post for post in posts
        if post.status == "published" and post.scheduled_at <= now - RESULTS_AFTER and not post.metrics
    ]
    if unmeasured and not (drafts and drafts[0].scheduled_at <= now + SOON):
        post = unmeasured[-1]
        return Move("results", f"How did “{post.content_item}” do?",
                    f"Type in what {post.account.platform} shows and I'll show you what works.", post)
    if drafts:
        post = drafts[0]
        verb = "Check" if post.caption else "Write"
        return Move("write", f"{verb} “{post.content_item}”",
                    f"It goes out {say_when(post.scheduled_at, now)} on {post.account.platform}.", post)
    week = None
    if not spots and not has_upcoming(user, now):  # this week is over, so look at the next one
        week = monday_of(now.date()) + timedelta(days=7)
        spots = open_slots(user, week)
    if spots:
        count = f"{len(spots)} empty {'spot' if len(spots) == 1 else 'spots'}{' next week' if week else ''}"
        if ideas:
            return Move("fill", count, "You have ideas waiting. Shall I match them up?", week=week)
        return Move("ideas", count, "Pick an idea below or type your own. I'll find it a day.")
    ready = [post for post in posts if post.status == "scheduled"]
    text = "Drop in an idea whenever one comes."
    if ready:
        text = f"Next out: “{ready[0].content_item}”, {say_when(ready[0].scheduled_at, now)}."
    return Move("calm", "Your posts are sorted", text)


def say_when(moment, now):
    days = (moment.date() - now.date()).days
    day = {0: "today", 1: "tomorrow"}.get(days) or (
        f"on {moment:%A}" if days < 7 else f"on {moment:%d %B}"
    )
    return f"{day} at {moment:%H:%M}"
