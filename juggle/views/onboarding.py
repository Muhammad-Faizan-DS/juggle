"""Setup in three steps: choose roles, answer questions, see a plan."""
from flask import Blueprint, flash, g, redirect, render_template, session, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..forms import CustomRoleForm, RolesForm, intake_form, question_field
from ..models import RolePack, UserRolePack
from ..services import autopilot, intake_service
from ..services.activity import record
from ..services.clock import local_now, monday_of
from ..services.plan_service import generate_plan
from .helpers import login_required

bp = Blueprint("onboarding", __name__, url_prefix="/setup")


@bp.route("/roles", methods=["GET", "POST"])
@login_required
def choose_roles():
    packs = db.session.scalars(
        select(RolePack).where(RolePack.is_personal.is_(False)).order_by(RolePack.id)
    ).all()
    active = [role for role in g.user.life_roles if role.is_active]
    chosen = {role.pack_id for role in active if role.pack_id} | set(session.get("picked", []))
    form = RolesForm(packs=sorted(chosen))
    form.packs.choices = [(pack.id, pack.name) for pack in packs]
    if form.validate_on_submit():
        intake_service.choose_roles(g.user, form.packs.data)
        session.pop("picked", None)
        return redirect(url_for("onboarding.questions"))
    custom = [role for role in active if role.pack_id is None]
    return render_template("onboarding/roles.html", form=form, packs=packs, custom=custom)


@bp.route("/custom-role", methods=["GET", "POST"])
@login_required
def custom_role():
    form = CustomRoleForm()
    if form.validate_on_submit():
        role = UserRolePack(user_id=g.user.id)
        form.populate_obj(role)
        db.session.add(role)
        try:
            record(g.user, "created", f"role: {role.name}")
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            form.name.errors = ["You already have a role with this name."]
        else:
            flash(f"{role.name} added.", "success")
            return redirect(url_for("onboarding.role_details", role_id=role.id))
    return render_template("onboarding/custom_role.html", form=form)


@bp.get("/roles/<int:role_id>")
@login_required
def role_details(role_id):
    """What a role is made of, with links to add each building block."""
    role = db.first_or_404(
        select(UserRolePack).where(UserRolePack.id == role_id, UserRolePack.user_id == g.user.id)
    )
    return render_template("onboarding/role.html", role=role)


@bp.route("/questions", methods=["GET", "POST"])
@login_required
def questions():
    sections, fields, asked = [], {}, []
    for role, section_questions in intake_service.question_sections(g.user):
        names = []
        for question in section_questions:
            name = f"q{question.id}_{role.id if role else 0}"
            value = intake_service.current_value(g.user, role, question)
            fields[name] = question_field(question, value)
            names.append(name)
            asked.append((name, role, question))
        sections.append((role, names))
    form = intake_form(fields)
    if form.validate_on_submit():
        if asked:
            answers = [(role, question, form[name].data) for name, role, question in asked]
            intake_service.save_answers(g.user, answers)
        now = local_now(g.user)
        generate_plan(g.user, monday_of(now.date()))
        autopilot.refresh(g.user, now, "New answers")
        flash("That's the setup done. I lead from here.", "party")
        return redirect(url_for("plans.today"))
    return render_template("onboarding/questions.html", form=form, sections=sections)
