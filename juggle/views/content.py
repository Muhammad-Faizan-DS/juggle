"""Posts: the week, the writing desk, ideas and results."""
from datetime import datetime, time, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..forms import CaptionForm, IdeaForm, PostingTimesForm, ResultForm
from ..models import ContentIdea, ContentPillar, Platform, PlatformAccount, PlatformPost
from ..resources import RESOURCES
from ..services import autopilot, content_service
from ..services.activity import record, take_turn
from ..services.clock import local_now, monday_of
from .helpers import flash_errors, login_required, safe_next

bp = Blueprint("content", __name__, url_prefix="/content")


def find_or_404(slug, record_id):
    return RESOURCES[slug].find(g.user, record_id) or abort(404)


def this_week():
    return url_for("content.week", week_start=monday_of(local_now(g.user).date()))


def replan(reason):
    autopilot.refresh(g.user, local_now(g.user), reason)


@bp.get("/")
@login_required
def current():
    return redirect(this_week())


@bp.get("/<date:week_start>")
@login_required
def week(week_start):
    if week_start != monday_of(week_start):
        return redirect(url_for("content.week", week_start=monday_of(week_start)))
    now, first = local_now(g.user), datetime.combine(week_start, time())
    accounts = db.session.scalars(
        RESOURCES["accounts"].query(g.user).options(joinedload(PlatformAccount.platform))
        .order_by(PlatformAccount.id)
    ).all()
    if not accounts:
        return render_template(
            "content/start.html", platforms=db.session.scalars(select(Platform).order_by(Platform.id))
        )
    posts = db.session.scalars(
        RESOURCES["posts"].query(g.user).options(joinedload(PlatformPost.content_item))
        .where(PlatformPost.scheduled_at >= first, PlatformPost.scheduled_at < first + timedelta(days=7))
        .order_by(PlatformPost.scheduled_at)
    ).all()
    topics = db.session.scalars(RESOURCES["pillars"].query(g.user).order_by(ContentPillar.id)).all()
    every_idea = db.session.scalars(
        RESOURCES["ideas"].query(g.user).order_by(ContentIdea.id)
    ).all()
    ideas = [idea for idea in every_idea if not idea.is_used]
    spots = content_service.open_slots(g.user, week_start)
    days = [week_start + timedelta(days=i) for i in range(7)]
    page = max(0, min(request.args.get("more", 0, type=int), 1000))
    ranked, averages = content_service.results(g.user)
    return render_template(
        "content/week.html", week_start=week_start, accounts=accounts, topics=topics, ideas=ideas,
        by_day={day: [post for post in posts if post.scheduled_at.date() == day] for day in days},
        spots_by_day={day: [spot for spot in spots if spot[0].date() == day] for day in days},
        planned=len(posts), out=sum(post.status == "published" for post in posts),
        move=content_service.next_move(g.user, now, accounts, topics, ideas, spots),
        sparks=content_service.sparks(topics, {idea.title for idea in every_idea}, page),
        page=page, ranked=ranked[:5], averages=averages, now=now, today=now.date(), timedelta=timedelta,
    )


@bp.post("/<date:week_start>/fill")
@login_required
def fill(week_start):
    created, empty = content_service.fill_week(g.user, monday_of(week_start))
    if created:
        replan("New posts")
        flash(f"{created} posts drafted. Time to make them is in your plan.", "success")
    if empty:
        flash(f"{empty} posting times are still empty. Add more ideas to fill them.", "info")
    if not created and not empty:
        flash("There are no open posting times left this week.", "info")
    return redirect(url_for("content.week", week_start=week_start))


@bp.post("/accounts/<int:account_id>/times")
@login_required
def posting_times(account_id):
    account = find_or_404("accounts", account_id)
    form = PostingTimesForm()
    if not form.validate_on_submit():
        flash_errors(form)
    else:
        take_turn(g.user.id)
        db.session.refresh(account)
        if not account.posting_slots:  # a second tap changes nothing
            content_service.add_posting_times(account, form.posts.data)
            db.session.commit()
            replan("New posting times")
        flash(f"Done. {form.posts.data} a week on {account.platform}.", "success")
    return redirect(safe_next(this_week()))


# --- Ideas ----------------------------------------------------------------------------


@bp.post("/ideas")
@login_required
def add_idea():
    """Save an idea in one tap. If a posting time is empty it goes straight into it."""
    form = IdeaForm()
    form.pillar_id.choices = [
        (topic.id, topic.name) for topic in db.session.scalars(RESOURCES["pillars"].query(g.user))
    ]
    if form.validate_on_submit():
        idea = ContentIdea(title=form.title.data, pillar_id=form.pillar_id.data)
        db.session.add(idea)
        record(g.user, "created", f"idea: {idea.title}")
        db.session.commit()
        created, _empty = content_service.fill_week(g.user, monday_of(local_now(g.user).date()))
        if created:
            replan("New posts")
        flash(where_it_went(idea), "success")
    else:
        flash_errors(form)
    return redirect(safe_next(this_week()))


def where_it_went(idea):
    if not idea.is_used:
        return "It's in the jar."
    post = idea.content_items[-1].posts[0]
    when = content_service.say_when(post.scheduled_at, local_now(g.user))
    return f"“{idea.title}” goes out {when}. I made time for it."


@bp.post("/ideas/<int:idea_id>/plan")
@login_required
def plan_idea(idea_id):
    idea = find_or_404("ideas", idea_id)
    if content_service.plan_idea(g.user, idea):
        replan("New posts")
        flash(where_it_went(idea), "success")
    else:
        flash("Every posting time in the next two weeks is taken. Add one and I'll use it.", "info")
    return redirect(safe_next(this_week()))


# --- One post -------------------------------------------------------------------------


@bp.route("/posts/<int:post_id>", methods=["GET", "POST"])
@login_required
def write(post_id):
    """The writing desk: the words, a preview and the way out."""
    post = find_or_404("posts", post_id)
    form = CaptionForm(obj=post)
    if form.validate_on_submit():
        action = request.form.get("to")
        problem = content_service.caption_problem(post.account, form.caption.data)
        if action == "ready" and not form.caption.data:
            problem = "Write a few words first."
        if problem:
            form.caption.errors = [problem]
        else:
            return save_words(post, form, action)
    siblings = sorted(post.content_item.posts, key=lambda other: (other.scheduled_at, other.id))
    return render_template(
        "content/write.html", post=post, form=form, siblings=siblings, now=local_now(g.user),
        openers=content_service.OPENERS, endings=content_service.ENDINGS,
        link=content_service.LINKS.get(post.account.platform.name),
        result=max(post.metrics, key=lambda metric: metric.measured_on, default=None),
    )


def save_words(post, form, action):
    post.caption = form.caption.data
    copied = content_service.share_caption(post) if form.everywhere.data else []
    changed = False
    if action == "ready" and post.status == "draft":
        changed = content_service.mark_ready(post)
    elif action == "reopen" and post.status == "scheduled":
        content_service.reopen(post)
        changed = True
    db.session.commit()
    if changed:
        replan("A post changed")
    if copied:
        flash(f"Also copied to {' and '.join(copied)}.", "info")
    if action == "ready":
        flash("Ready! I'll tell you when it's time to post.", "party")
        return redirect(url_for("content.week", week_start=monday_of(post.scheduled_at.date())))
    flash("Open for changes again." if action == "reopen" else "Saved.", "success")
    return redirect(url_for("content.write", post_id=post.id))


@bp.post("/posts/<int:post_id>/results")
@login_required
def save_results(post_id):
    post = find_or_404("posts", post_id)
    form = ResultForm()
    if post.status != "published":
        flash("Post it first. Then tell me how it did.", "info")
    elif form.validate_on_submit():
        numbers = {name: form[name].data or 0 for name in ("views", "likes", "comments")}
        content_service.save_results(post, local_now(g.user).date(), numbers)
        flash("Got it. Look at What works to compare.", "success")
    else:
        flash_errors(form)
    return redirect(safe_next(this_week()))
