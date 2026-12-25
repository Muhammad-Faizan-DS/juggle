"""Small helpers shared by the views."""
from datetime import date
from functools import wraps
from urllib.parse import urlsplit

from flask import flash, g, redirect, request, url_for
from werkzeug.routing import BaseConverter, IntegerConverter, ValidationError

from ..extensions import db

LARGEST_ID = 2**31 - 1  # what an integer column can hold


class IdConverter(IntegerConverter):
    """Numbers too large for the database give "not found" instead of an error."""

    def __init__(self, url_map, *args, **kwargs):
        super().__init__(url_map, *args, **{"max": LARGEST_ID, **kwargs})


class DateConverter(BaseConverter):
    """Lets routes use <date:week>, such as /week/2027-01-04."""

    regex = r"20\d{2}-\d{2}-\d{2}"  # this century only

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


def paginate(query, per_page=25):
    """One page of a list, from ?page= in the address."""
    page = min(request.args.get("page", 1, type=int), LARGEST_ID)
    return db.paginate(query, page=page, per_page=per_page)


def flash_errors(form):
    """For small forms that have no page of their own."""
    for name, errors in form.errors.items():
        label = form[name].label.text if name in form else "Form"
        flash(f"{label}: {errors[0]}", "error")
