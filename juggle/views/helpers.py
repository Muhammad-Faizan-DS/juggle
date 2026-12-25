"""Small helpers shared by the views."""
from datetime import date
from functools import wraps
from urllib.parse import urlsplit

from flask import flash, g, redirect, request, url_for
from werkzeug.routing import BaseConverter, ValidationError


class DateConverter(BaseConverter):
    """Lets routes use <date:week>, such as /week/2027-01-04."""

    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value):
        try:
            return date.fromisoformat(value)
        except ValueError as error:
            raise ValidationError() from error

    def to_url(self, value):
        return value.isoformat()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in first.", "info")
            target = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("auth.login", next=target))
        return view(*args, **kwargs)

    return wrapped


def safe_next(default):
    """Follow ?next= only inside this site."""
    target = request.values.get("next", "")
    parts = urlsplit(target)
    is_local = target.startswith("/") and not target.startswith(("//", "/\\"))
    return target if is_local and not parts.netloc and not parts.scheme else default


def flash_errors(form):
    """For small forms that have no page of their own."""
    for name, errors in form.errors.items():
        label = form[name].label.text if name in form else "Form"
        flash(f"{label}: {errors[0]}", "error")
