"""Settings, notifications, history, data export and account deletion."""
from datetime import date, datetime, time

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import select, update

from ..extensions import db
from ..forms import DeleteAccountForm, ProfileForm
from ..models import (
    Answer,
    AuditLog,
    IntakeSession,
    Notification,
    Plan,
    PlanVersion,
    TimeBlock,
    WeeklyReview,
)
from ..resources import ALL_RESOURCES
from ..services import autopilot, rewards
from ..services.clock import local_now, timezones
from .helpers import login_required, paginate, safe_next

bp = Blueprint("account", __name__, url_prefix="/account")
YEAR_IN_SECONDS = 365 * 24 * 60 * 60


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    form = ProfileForm(obj=g.user.profile, name=g.user.name)
    if form.validate_on_submit():
        g.user.name = form.name.data
        for field in form:
            if hasattr(g.user.profile, field.name):
                setattr(g.user.profile, field.name, field.data)
        db.session.commit()
        autopilot.refresh(g.user, local_now(g.user), "Your days changed")
        flash("Saved. Your plan is up to date.", "success")
        return redirect(url_for("account.settings"))
    return render_template("account/settings.html", form=form, delete_form=DeleteAccountForm())


@bp.get("/")
@login_required
def me():
    today = local_now(g.user).date()
    return render_template(
        "account/me.html", tricks=rewards.TRICKS, week=rewards.week(g.user, today), today=today
    )


@bp.post("/theme")
def theme():
    """Remember light or dark in a cookie. "auto" follows the device again."""
    chosen = request.form.get("theme")
    response = redirect(safe_next(url_for("plans.home")))
    if chosen in ("light", "dark"):
        response.set_cookie("theme", chosen, max_age=YEAR_IN_SECONDS, samesite="Lax", httponly=True)
    else:
        response.delete_cookie("theme")
    return response


@bp.post("/timezone")
@login_required
def use_device_timezone():
    """Someone who skipped the questions still has the wrong clock. One tap sets it."""
    zone = request.form.get("timezone")
    if zone in timezones():
        g.user.profile.timezone = zone
        db.session.commit()
        autopilot.refresh(g.user, local_now(g.user), "Right time zone")
        flash("Now we have the same time.", "success")
    return redirect(url_for("plans.today"))


@bp.get("/notifications")
@login_required
def notifications():
    page = paginate(
        select(Notification).where(Notification.user_id == g.user.id)
        .order_by(Notification.id.desc())
    )
    return render_template("account/notifications.html", page=page)


@bp.post("/notifications/read")
@login_required
def read_notifications():
    db.session.execute(
        update(Notification).where(Notification.user_id == g.user.id).values(is_read=True)
    )
    db.session.commit()
    return redirect(url_for("account.notifications"))


@bp.post("/notifications/<int:notification_id>/delete")
@login_required
def delete_notification(notification_id):
    notification = db.first_or_404(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == g.user.id
        )
    )
    db.session.delete(notification)
    db.session.commit()
    return redirect(url_for("account.notifications"))


@bp.get("/history")
@login_required
def history():
    page = paginate(
        select(AuditLog).where(AuditLog.user_id == g.user.id).order_by(AuditLog.id.desc())
    )
    return render_template("account/history.html", page=page)


def as_dict(item):
    values = {}
    for column in item.__table__.columns:
        value = getattr(item, column.key)
        values[column.key] = value.isoformat() if isinstance(value, (date, datetime, time)) else value
    return values


@bp.get("/export")
@login_required
def export():
    """Everything the user has entered or generated, as one JSON file."""
    mine = Plan.user_id == g.user.id
    queries = {r.slug: r.query(g.user) for r in ALL_RESOURCES if not r.is_admin}
    queries |= {
        "answers": select(Answer).join(IntakeSession).where(IntakeSession.user_id == g.user.id),
        "plans": select(Plan).where(mine),
        "plan-versions": select(PlanVersion).join(Plan).where(mine),
        "time-blocks": select(TimeBlock).join(PlanVersion).join(Plan).where(mine),
        "reviews": select(WeeklyReview).join(Plan).where(mine),
    }
    data = {name: [as_dict(row) for row in db.session.scalars(q)] for name, q in queries.items()}
    data["account"] = {"name": g.user.name, "email": g.user.email}
    data["profile"] = as_dict(g.user.profile)
    response = jsonify(data)
    response.headers["Content-Disposition"] = "attachment; filename=juggle-data.json"
    return response


@bp.post("/delete")
@login_required
def delete_account():
    form = DeleteAccountForm()
    if not form.validate_on_submit() or not g.user.check_password(form.password.data):
        flash("That password is not correct, so nothing was deleted.", "error")
        return redirect(url_for("account.settings"))
    db.session.delete(g.user)
    db.session.commit()
    session.clear()
    flash("Your account and all its data are deleted.", "info")
    return redirect(url_for("plans.home"))
