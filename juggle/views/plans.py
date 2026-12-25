"""Today, the weekly plan, replanning and the weekly review."""
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, session, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..forms import CheckInForm, DayChangedForm, FocusForm, ReviewForm
from ..models import (
    CheckIn,
    CoachComment,
    PlanAdjustment,
    PlanVersion,
    PlatformPost,
    Routine,
    RolePack,
    RoutineLog,
    Task,
    TimeBlock,
    WeeklyReview,
)
from ..resources import RESOURCES
from ..services import autopilot, content_service, guide_service, plan_service, rewards
from ..services.activity import record
from ..services.clock import local_now, monday_of, to_minutes
from .helpers import flash_errors, login_required, safe_next

bp = Blueprint("plans", __name__)
MAX_WEEKS_AHEAD = 8
EXTRA_MINUTES = 10
RECENT_CHANGES = 6


def this_monday():
    return monday_of(local_now(g.user).date())


def fill_focus_choices(form):
    roles = plan_service.active_roles(g.user)
    form.focus_role_id.choices = [("", "Balance everything")] + [
        (str(role.id), role.name) for role in roles
    ]


@bp.get("/")
def home():
    if g.user:
        return redirect(url_for("plans.today"))
    packs = db.session.scalars(
        select(RolePack).where(RolePack.is_personal.is_(False)).order_by(RolePack.id)
    ).all()
    return render_template("home.html", packs=packs)


# --- Today ---------------------------------------------------------------------


def posts_due(day):
    """Posts for today that are not out yet."""
    rows = db.session.scalars(RESOURCES["posts"].query(g.user).order_by(PlatformPost.scheduled_at))
    return [p for p in rows if p.scheduled_at.date() == day and p.status != "published"]


def check_in_for(day):
    return db.session.scalar(
        select(CheckIn).where(CheckIn.user_id == g.user.id, CheckIn.checked_on == day)
    )


@bp.get("/today")
@login_required
def today():
    """The guide. Opening it also catches the plan up with the clock."""
    now = local_now(g.user)
    day = now.date()
    version, message = autopilot.follow(g.user, now)
    if message:
        flash(message, "info")
    deadlines = db.session.scalars(
        RESOURCES["tasks"].query(g.user)
        .options(joinedload(Task.user_role))
        .where(Task.status == "open", Task.due_date <= day + timedelta(days=7))
        .order_by(Task.due_date)
    ).all()
    routines = [
        routine for routine in db.session.scalars(
            RESOURCES["routines"].query(g.user).where(Routine.is_active)
        ) if routine.occurs_on(day)
    ]
    logged = set(
        db.session.scalars(select(RoutineLog.routine_id).where(
            RoutineLog.logged_on == day, RoutineLog.routine_id.in_([r.id for r in routines])
        ))
    )
    week_blocks = plan_service.version_blocks(version)
    blocks = [block for block in week_blocks if block.day == day]
    tomorrow = [block for block in week_blocks if block.day == day + timedelta(days=1)]
    check_in, posts = check_in_for(day), posts_due(day)
    step = guide_service.next_step(
        now, version, blocks, routines, logged, check_in, posts,
        unsure=autopilot.task_to_confirm(week_blocks, day, tasks_still_open(day)),
        tomorrow=tomorrow[0] if tomorrow else None,
    )
    return render_template(
        "plans/today.html", now=now, minute=to_minutes(now), version=version, blocks=blocks,
        tomorrow=tomorrow, deadlines=deadlines, posts=posts, routines=routines, logged=logged, check_in=check_in,
        step=step, seconds_left=step.until * 60 - to_minutes(now) * 60 - now.second,
        progress=guide_service.progress(blocks),
        week=rewards.week(g.user, day) if step.kind in ("done", "review") else [],
    )


def tasks_still_open(day):
    """Tasks the person already said are not finished today, kept in the session."""
    saved = session.get("still_open", {})
    return saved.get("tasks", []) if saved.get("day") == day.isoformat() else []


@bp.post("/check-in")
@login_required
def save_check_in():
    form = CheckInForm()
    if form.validate_on_submit():
        day = local_now(g.user).date()
        check_in = check_in_for(day) or CheckIn(user_id=g.user.id, checked_on=day)
        form.populate_obj(check_in)
        db.session.add(check_in)
        db.session.commit()
    else:
        flash_errors(form)
    return redirect(url_for("plans.today"))


@bp.post("/tasks/<int:task_id>/complete")
@login_required
def complete_task(task_id):
    task = RESOURCES["tasks"].find(g.user, task_id) or abort(404)
    task.status = "done"
    record(g.user, "finished", f"task: {task}")
    db.session.commit()
    autopilot.refresh(g.user, local_now(g.user), f"Finished {task.title}")
    return redirect(safe_next(url_for("plans.today")))


@bp.post("/tasks/<int:task_id>/more-time")
@login_required
def more_time(task_id):
    """The task is not finished yet: book another hour and stop asking for today."""
    task = RESOURCES["tasks"].find(g.user, task_id) or abort(404)
    now = local_now(g.user)
    day = now.date()
    session["still_open"] = {"day": day.isoformat(), "tasks": [*tasks_still_open(day), task.id]}
    autopilot.add_time(g.user, task, now)
    flash(f"I booked another hour for “{task.title}”.", "success")
    return redirect(url_for("plans.today"))


@bp.post("/posts/<int:post_id>/<any(published, tomorrow):answer>")
@login_required
def answer_post(post_id, answer):
    post = RESOURCES["posts"].find(g.user, post_id) or abort(404)
    if answer == "published":
        post.status = "published"
    else:
        post.scheduled_at += timedelta(days=1)
    try:
        db.session.commit()
    except IntegrityError:  # another post already has that time
        db.session.rollback()
        flash("Tomorrow already has a post at that time.", "error")
        return redirect(url_for("manage.edit", slug="posts", record_id=post_id))
    return redirect(url_for("plans.today"))


@bp.post("/routines/<int:routine_id>/log")
@login_required
def log_routine(routine_id):
    """Tick a routine for today, or untick it."""
    routine = RESOURCES["routines"].find(g.user, routine_id) or abort(404)
    day = local_now(g.user).date()
    existing = db.session.scalar(
        select(RoutineLog).where(RoutineLog.routine_id == routine.id, RoutineLog.logged_on == day)
    )
    if existing:
        db.session.delete(existing)
    else:
        db.session.add(RoutineLog(routine_id=routine.id, logged_on=day))
    db.session.commit()
    return redirect(url_for("plans.today"))


def live_block_or_none(block_id):
    """The person's own work block, or None (with a message) if it cannot change now."""
    block = db.session.get(TimeBlock, block_id)
    if block is None or block.plan_version.plan.user_id != g.user.id or block.kind != "work":
        abort(404)
    if plan_service.current_version(block.plan_version.plan).id != block.plan_version_id:
        flash("Your plan just changed. Here is the latest.", "info")
    elif block.day > local_now(g.user).date():
        flash("You can do this once the day arrives.", "info")
    else:
        return block
    return None


@bp.post("/blocks/<int:block_id>/<any(planned, done, missed):status>")
@login_required
def update_block(block_id, status):
    block = live_block_or_none(block_id)
    if block and status == "done":
        autopilot.finish(block, local_now(g.user))
    elif block:
        plan_service.set_block_status(block, status)
    return redirect(safe_next(url_for("plans.today")))


@bp.post("/blocks/<int:block_id>/<any(start, extend, later):action>")
@login_required
def steer_block(block_id, action):
    """Start the clock, add ten minutes, or let the planner find another time."""
    block, now = live_block_or_none(block_id), local_now(g.user)
    if block is None or block.status != "planned" or block.day != now.date():
        return redirect(url_for("plans.today"))
    minute = to_minutes(now)
    if action == "start" and block.started_at is None:
        minutes = guide_service.session_minutes(block, minute, check_in_for(block.day))
        if not autopilot.start(block, now, max(1, minutes)):
            flash("Something else starts in a moment, so wait for that.", "info")
    elif action == "extend":
        autopilot.extend(block, now, EXTRA_MINUTES)
    elif action == "later":
        busy = [(block.day, minute, max(block.end_minute, minute + 1))]
        _version, message = autopilot.move(g.user, [block], now, f"Moved {block.title}", busy)
        flash(message, "info")
    return redirect(url_for("plans.today"))


@bp.route("/day-changed", methods=["GET", "POST"])
@login_required
def day_changed():
    """Rebuild the rest of the week after something unexpected."""
    form = DayChangedForm()
    if form.validate_on_submit():
        day = local_now(g.user).date()
        lost = []
        if form.start_time.data:
            lost = [(day, to_minutes(form.start_time.data), to_minutes(form.end_time.data))]
        plan_service.generate_plan(
            g.user, monday_of(day), reason=form.reason.data, unavailable=lost
        )
        flash("All moved. Here is what to do now.", "success")
        return redirect(url_for("plans.today"))
    return render_template("plans/day_changed.html", form=form, now=local_now(g.user))


# --- Week ----------------------------------------------------------------------


@bp.get("/week")
@login_required
def week_now():
    now = local_now(g.user)
    _version, message = autopilot.follow(g.user, now)
    if message:
        flash(message, "info")
    return redirect(url_for("plans.week", week_start=monday_of(now.date())))


@bp.get("/week/<date:week_start>")
@bp.get("/week/<date:week_start>/versions/<int:number>")
@login_required
def week(week_start, number=None):
    if week_start != monday_of(week_start):
        return redirect(url_for("plans.week", week_start=monday_of(week_start)))
    plan = plan_service.get_plan(g.user, week_start)
    latest = plan_service.current_version(plan)
    version = latest
    if number is not None:
        version = db.first_or_404(
            select(PlanVersion).where(
                PlanVersion.plan_id == (plan.id if plan else 0), PlanVersion.number == number
            )
        )
    form = FocusForm(focus_role_id=plan.focus_role_id if plan else None)
    fill_focus_choices(form)
    comments, adjustments = [], []
    if plan:
        comments = db.session.scalars(
            select(CoachComment).options(joinedload(CoachComment.author))
            .where(CoachComment.plan_id == plan.id).order_by(CoachComment.id.desc())
        ).all()
        adjustments = db.session.scalars(
            select(PlanAdjustment).join(PlanVersion).options(joinedload(PlanAdjustment.plan_version))
            .where(PlanVersion.plan_id == plan.id).order_by(PlanAdjustment.id.desc())
            .limit(RECENT_CHANGES)
        ).all()
    return render_template(
        "plans/week.html", plan=plan, version=version, latest=latest, form=form,
        week_start=week_start, days=[week_start + timedelta(days=i) for i in range(7)],
        grid=make_grid(plan_service.version_blocks(version)), comments=comments,
        adjustments=adjustments, today=local_now(g.user).date(), now=local_now(g.user),
        can_plan=can_plan(week_start), timedelta=timedelta,
        roles=plan_service.active_roles(g.user),
    )


def can_plan(week_start):
    first = this_monday()
    return first <= week_start <= first + timedelta(weeks=MAX_WEEKS_AHEAD)


def make_grid(blocks):
    """Hour range that covers every block, for the timetable."""
    first = min((b.start_minute for b in blocks), default=480) // 60
    last = -(-max((b.end_minute for b in blocks), default=1200) // 60)
    by_day = {}
    for block in blocks:
        by_day.setdefault(block.day, []).append(block)
    return {"first": first, "last": last, "minutes": (last - first) * 60, "by_day": by_day}


@bp.post("/week/<date:week_start>/generate")
@login_required
def generate(week_start):
    if week_start != monday_of(week_start) or not can_plan(week_start):
        abort(404)
    form = FocusForm()
    fill_focus_choices(form)
    if form.validate_on_submit():
        plan_service.generate_plan(g.user, week_start, focus_role_id=form.focus_role_id.data)
    else:
        flash_errors(form)
    return redirect(safe_next(url_for("plans.week", week_start=week_start)))


@bp.route("/week/<date:week_start>/review", methods=["GET", "POST"])
@login_required
def review(week_start):
    plan = plan_service.get_plan(g.user, week_start)
    version = plan_service.current_version(plan)
    if version is None or week_start > this_monday():
        abort(404)
    completion = plan_service.completion_by_role(version)
    # Targets are lowered once per review, not every time it is edited.
    suggestions = [] if plan.review else plan_service.suggested_targets(completion)
    form = ReviewForm(obj=plan.review)
    fill_focus_choices(form)
    if form.validate_on_submit():
        saved = plan.review or WeeklyReview(plan_id=plan.id)
        saved.wins, saved.blockers = form.wins.data, form.blockers.data
        saved.planned_minutes = sum(row["planned"] for row in completion)
        saved.done_minutes = sum(row["done"] for row in completion)
        db.session.add(saved)
        if form.lower_targets.data:
            for role, hours in suggestions:
                role.weekly_hours = hours
        record(g.user, "reviewed", f"Week of {week_start:%d %b %Y}")
        db.session.commit()
        next_week = max(week_start + timedelta(weeks=1), this_monday())
        content_service.fill_week(g.user, next_week)
        plan_service.generate_plan(g.user, next_week, focus_role_id=form.focus_role_id.data)
        flash("Review saved. This plan includes your unfinished work.", "success")
        return redirect(url_for("plans.week", week_start=next_week))
    return render_template(
        "plans/review.html", form=form, week_start=week_start,
        completion=completion, suggestions=suggestions,
    )
