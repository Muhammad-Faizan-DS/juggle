"""Create, read, update and delete for every record type in resources.py."""
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..forms import resource_form
from ..resources import count_records, get_resource
from ..services import autopilot, plan_service
from ..services.activity import record
from ..services.clock import local_now
from .helpers import login_required, safe_next

bp = Blueprint("manage", __name__, url_prefix="/manage")
PER_PAGE = 25
AFFECTS_PLAN = {
    "roles", "tasks", "recurring", "dependencies", "commitments", "routines", "steps",
    "availability", "rules", "content", "accounts", "slots", "ideas",
}


def resource_or_404(slug):
    return get_resource(slug, g.user) or abort(404)


def record_or_404(resource, record_id):
    return resource.find(g.user, record_id) or abort(404)


def list_url(resource):
    return url_for("manage.index", slug=resource.slug)


def starting_values(resource):
    """Model defaults, then anything given in the link, such as ?project_id=3."""
    columns = resource.model.__table__.columns
    values = {}
    for field in resource.fields:
        default = columns[field.name].default
        if default is not None and default.is_scalar:
            values[field.name] = default.arg
        elif field.kind == "date" and field.required:
            values[field.name] = local_now(g.user).date()
        elif field.kind == "datetime":
            values[field.name] = local_now(g.user).replace(
                minute=0, second=0, microsecond=0
            ) + timedelta(days=1)
        if field.ref and request.args.get(field.name, "").isdecimal():
            values[field.name] = int(request.args[field.name])
    return values


def is_valid(form, resource, existing):
    """Field checks first, then checks that compare fields."""
    if not form.validate_on_submit():
        return False
    if resource.validate:
        problems = resource.validate(form.data, existing, g.user)
        for name, message in problems.items():
            form[name].errors = [message]
        return not problems
    return True


def save(form, resource, item, action):
    """Store the form. Returns False if a database rule rejects it."""
    for field in resource.fields:
        setattr(item, field.name, form[field.name].data)
    try:
        db.session.add(item)
        db.session.flush()
        record(g.user, action, f"{resource.singular}: {item_name(item)}")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"This {resource.singular} already exists.", "error")
        return False
    flash(f"{resource.singular.capitalize()} saved." + refit_plan(resource), "success")
    return True


def refit_plan(resource):
    """Changes to the setup reach the plan by themselves."""
    if resource.slug not in AFFECTS_PLAN:
        return ""
    autopilot.refresh(g.user, local_now(g.user), f"{resource.singular.capitalize()} changed")
    return " Your plan is up to date."


def item_name(item):
    """Some records have no name of their own, so use their number."""
    has_name = type(item).__str__ is not object.__str__
    return str(item) if has_name else f"#{item.id}"


@bp.get("/")
@login_required
def hub():
    """Every shelf of the person's own things on one page."""
    return render_template(
        "manage/hub.html", roles=plan_service.active_roles(g.user), counts=count_records(g.user)
    )


@bp.get("/<slug>")
@login_required
def index(slug):
    resource = resource_or_404(slug)
    relations = inspect(resource.model).relationships
    loading = [
        joinedload(getattr(resource.model, name)) for name in resource.columns if name in relations
    ]
    page = db.paginate(
        resource.query(g.user).options(*loading).order_by(resource.model.id.desc()),
        per_page=PER_PAGE, max_per_page=PER_PAGE,
    )
    return render_template("manage/index.html", resource=resource, page=page)


@bp.route("/<slug>/new", methods=["GET", "POST"])
@login_required
def create(slug):
    resource = resource_or_404(slug)
    form = resource_form(resource, g.user, data=starting_values(resource))
    if is_valid(form, resource, None):
        item = resource.model()
        if not resource.owner and not resource.is_admin:
            item.user_id = g.user.id
        if save(form, resource, item, "created"):
            return redirect(safe_next(list_url(resource)))
    return render_template("manage/form.html", resource=resource, form=form, item=None)


@bp.route("/<slug>/<int:record_id>/edit", methods=["GET", "POST"])
@login_required
def edit(slug, record_id):
    resource = resource_or_404(slug)
    item = record_or_404(resource, record_id)
    form = resource_form(resource, g.user, obj=item)
    if is_valid(form, resource, item) and save(form, resource, item, "updated"):
        return redirect(safe_next(list_url(resource)))
    return render_template("manage/form.html", resource=resource, form=form, item=item)


@bp.post("/<slug>/<int:record_id>/delete")
@login_required
def delete(slug, record_id):
    resource = resource_or_404(slug)
    item = record_or_404(resource, record_id)
    if getattr(item, "is_personal", False):
        flash("The Personal role protects your own time, so it cannot be deleted.", "error")
        return redirect(list_url(resource))
    record(g.user, "deleted", f"{resource.singular}: {item_name(item)}")
    try:
        db.session.delete(item)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"This {resource.singular} is still in use, so it cannot be deleted.", "error")
    else:
        flash(f"{resource.singular.capitalize()} deleted." + refit_plan(resource), "success")
    return redirect(safe_next(list_url(resource)))
