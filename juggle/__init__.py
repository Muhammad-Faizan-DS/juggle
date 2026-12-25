"""Juggle: one realistic weekly plan for people with several roles."""
import os
import secrets
import tempfile
from pathlib import Path

import click
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import InternalServerError
from werkzeug.middleware.proxy_fix import ProxyFix

from .extensions import csrf, db


def create_app(config=None):
    """Application factory. Tests pass their own config."""
    load_dotenv()
    on_vercel = bool(os.getenv("VERCEL"))
    # Vercel's project folder is read-only, so the preview keeps its files in the temp folder.
    home = Path(tempfile.gettempdir()) / "juggle" if on_vercel else Path(__file__).resolve().parent.parent
    app = Flask(__name__, instance_path=str(home / "instance"))
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=database_uri(),
        WTF_CSRF_TIME_LIMIT=None,  # Now stays open all day, so its buttons must keep working
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE") == "1",
    )
    app.config.update(config or {})
    if app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql"):
        # Hosted databases drop idle connections, and their poolers dislike prepared statements.
        app.config.setdefault("SQLALCHEMY_ENGINE_OPTIONS", {
            "pool_pre_ping": True, "pool_recycle": 300, "connect_args": {"prepare_threshold": None},
        })
    app.config["SECRET_KEY"] = (
        app.config.get("SECRET_KEY") or os.getenv("SECRET_KEY") or local_secret_key(app)
    )

    if on_vercel:  # Vercel ends HTTPS before us, so read the real scheme from its header
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1)
    db.init_app(app)
    csrf.init_app(app)

    from . import models  # noqa: F401  (registers every table)
    from .template_helpers import register_template_helpers
    from .views.helpers import DateConverter, IdConverter
    from .views import account, ai, auth, content, manage, onboarding, plans, teams

    app.url_map.converters.update(date=DateConverter, int=IdConverter)
    for module in (auth, onboarding, plans, content, manage, teams, account, ai):
        app.register_blueprint(module.bp)
    register_template_helpers(app)
    register_error_pages(app)
    app.after_request(add_safety_headers)
    register_commands(app)
    if on_vercel and not os.getenv("DATABASE_URL"):
        prepare_preview(app)
    return app


def add_safety_headers(response):
    """Rules for the browser. A page that sets its own, stricter rule keeps it."""
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")  # no other site may show Juggle inside its own
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Cache-Control", "private, no-cache")  # pages are personal
    return response


def database_uri():
    """Use DATABASE_URL when it is set, with the installed Postgres driver, or a local SQLite file."""
    uri = os.getenv("DATABASE_URL") or "sqlite:///juggle.db"
    for prefix in ("postgres://", "postgresql://"):
        if uri.startswith(prefix):
            return "postgresql+psycopg://" + uri.removeprefix(prefix)
    return uri


def prepare_preview(app):
    """Fill the temporary database of a preview. It is lost when the server restarts."""
    from .seed import seed_demo, seed_reference_data

    with app.app_context():
        db.create_all()
        seed_reference_data()
        if os.getenv("DEMO_PASSWORD"):
            seed_demo()


def local_secret_key(app):
    """Create a random key once, so local sessions survive a restart."""
    path = Path(app.instance_path) / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def register_error_pages(app):
    messages = {
        400: "That request was not valid. Go back, refresh the page and try again.",
        403: "You do not have access to this page.",
        404: "We could not find that page.",
        500: "Something went wrong on our side. Please try again.",
    }

    def show(error):
        code = getattr(error, "code", 500)
        if code == 500:  # the failed query would break the error page too
            db.session.rollback()
        return render_template("error.html", code=code, message=messages[code]), code

    def already_saved(error):
        """The same button was pressed twice, or in two tabs. The first press has done the work."""
        db.session.rollback()
        app.logger.warning("Two changes clashed: %s", error.orig)
        if request.method != "POST":
            return show(InternalServerError())
        flash("That was already saved. Here is the latest.", "info")
        return redirect(url_for("plans.today"))

    app.register_error_handler(IntegrityError, already_saved)
    for code in messages:
        app.register_error_handler(code, show)


def register_commands(app):
    from .models import User
    from .seed import seed_demo, seed_reference_data

    @app.cli.command("init-db")
    def init_db():
        """Create the tables and the role packs."""
        db.create_all()
        created = seed_reference_data()
        click.echo("Database ready." if created else "Database was already set up.")

    @app.cli.command("demo")
    def demo():
        """Add an invented person with a full example week."""
        db.create_all()
        seed_reference_data()
        click.echo("Demo added." if seed_demo() else "The demo is already there.")

    @app.cli.command("make-admin")
    @click.argument("email")
    def make_admin(email):
        """Let a user edit role packs, questions and platforms."""
        user = db.session.scalar(db.select(User).filter_by(email=email.lower()))
        if user is None:
            raise click.ClickException("No user has that email.")
        user.is_admin = True
        db.session.commit()
        click.echo(f"{user.name} is now an admin.")

