"""Sign up, log in and log out, using Flask's signed session cookie."""
from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..forms import LoginForm, SignupForm
from ..models import Profile, User
from ..services.activity import record, take_turn
from ..services.clock import timezones
from .helpers import safe_next

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_user():
    user_id = session.get("user_id")
    if user_id and request.method == "POST":
        take_turn(user_id)
    user = db.session.get(User, user_id) if user_id else None
    # After a database reset the same id can belong to someone else, so the email must match too.
    g.user = user if user and user.email == session.get("email") else None


def start_session(user):
    session.clear()
    session["user_id"] = user.id
    session["email"] = user.email


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(url_for("plans.today"))
    if "with" in request.args:  # roles tried out on the home page
        session["picked"] = request.args.getlist("with", type=int)
    form = SignupForm()
    if form.validate_on_submit():
        user = User(name=form.name.data, email=form.email.data.lower())
        user.set_password(form.password.data)
        db.session.add(user)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            form.email.errors = ["An account with this email already exists."]
        else:
            zone = request.form.get("timezone")  # the browser fills this in
            profile = Profile(user_id=user.id, timezone=zone if zone in timezones() else "UTC")
            db.session.add(profile)
            record(user, "signed up", user.name)
            db.session.commit()
            picked = session.get("picked", [])
            start_session(user)
            session["picked"] = picked
            return redirect(url_for("onboarding.choose_roles"))
    return render_template("auth/signup.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("plans.today"))
    form = LoginForm()
    if form.validate_on_submit():
        user = db.session.scalar(select(User).where(User.email == form.email.data.lower()))
        if user and user.check_password(form.password.data):
            start_session(user)
            record(user, "logged in", user.name)
            db.session.commit()
            return redirect(safe_next(url_for("plans.today")))
        flash("That email and password do not match.", "error")
    return render_template("auth/login.html", form=form)


@bp.post("/logout")
def logout():
    session.clear()
    flash("You are logged out.", "info")
    return redirect(url_for("auth.login"))
