"""The weekly content plan for each platform."""
from datetime import datetime, time, timedelta

from flask import Blueprint, flash, g, redirect, render_template, url_for
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import ContentIdea, PlatformAccount, PlatformPost
from ..resources import RESOURCES
from ..services import autopilot, content_service
from ..services.clock import local_now, monday_of
from .helpers import login_required

bp = Blueprint("content", __name__, url_prefix="/content")


@bp.get("/")
@login_required
def current():
    return redirect(url_for("content.week", week_start=monday_of(local_now(g.user).date())))


@bp.get("/<date:week_start>")
@login_required
def week(week_start):
    if week_start != monday_of(week_start):
        return redirect(url_for("content.week", week_start=monday_of(week_start)))
    first = datetime.combine(week_start, time())
    accounts = db.session.scalars(
        RESOURCES["accounts"].query(g.user).options(joinedload(PlatformAccount.platform))
        .order_by(PlatformAccount.id)
    ).all()
    posts = db.session.scalars(
        RESOURCES["posts"].query(g.user).options(joinedload(PlatformPost.content_item))
        .where(PlatformPost.scheduled_at >= first, PlatformPost.scheduled_at < first + timedelta(days=7))
        .order_by(PlatformPost.scheduled_at)
    ).all()
    ideas = db.session.scalars(
        RESOURCES["ideas"].query(g.user).where(ContentIdea.is_used.is_(False))
        .order_by(ContentIdea.id)
    ).all()
    by_account = {account.id: [] for account in accounts}
    by_day = {week_start + timedelta(days=i): [] for i in range(7)}
    for post in posts:
        by_account[post.account_id].append(post)
        by_day[post.scheduled_at.date()].append(post)
    return render_template(
        "content/week.html", week_start=week_start, accounts=accounts, by_account=by_account,
        by_day=by_day, today=local_now(g.user).date(),
        ideas=ideas, open_slots=content_service.open_slots(g.user, week_start), timedelta=timedelta,
    )


@bp.post("/<date:week_start>/fill")
@login_required
def fill(week_start):
    created, empty = content_service.fill_week(g.user, monday_of(week_start))
    if created:
        autopilot.refresh(g.user, local_now(g.user), "New posts")
        flash(f"{created} posts drafted. Time to make them is in your plan.", "success")
    if empty:
        flash(f"{empty} posting times are still empty. Add more ideas to fill them.", "info")
    if not created and not empty:
        flash("There are no open posting times left this week.", "info")
    return redirect(url_for("content.week", week_start=week_start))
