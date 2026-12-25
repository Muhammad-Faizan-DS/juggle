"""Teams: a coach or manager can follow the plans of people who agree to it."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..forms import CommentForm, InviteForm, OrganizationForm
from ..models import CoachComment, Membership, Organization, Role, Subscription, User
from ..services import plan_service
from ..services.activity import notify, record
from ..services.clock import local_now, monday_of
from .helpers import flash_errors, login_required

bp = Blueprint("teams", __name__, url_prefix="/teams")
TIER_SEATS = {"trial": 10, "team": 50, "business": 200}


def my_membership(organization_id):
    """The user's active membership, or 404 so other teams stay hidden."""
    return db.first_or_404(
        select(Membership).where(
            Membership.organization_id == organization_id,
            Membership.user_id == g.user.id, Membership.status == "active",
        )
    )


def manager_membership(organization_id):
    membership = my_membership(organization_id)
    if not membership.role.can_manage_members:
        abort(403)
    return membership


def member_for_coach(organization_id, member_id):
    if not my_membership(organization_id).role.can_view_plans:
        abort(403)
    return db.first_or_404(
        select(Membership).where(
            Membership.id == member_id, Membership.organization_id == organization_id,
            Membership.status == "active",
        )
    )


@bp.get("/")
@login_required
def index():
    memberships = db.session.scalars(
        select(Membership)
        .options(joinedload(Membership.organization), joinedload(Membership.role))
        .where(Membership.user_id == g.user.id).order_by(Membership.id)
    ).all()
    return render_template(
        "teams/index.html",
        active=[m for m in memberships if m.status == "active"],
        invites=[m for m in memberships if m.status == "invited"],
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def create():
    form = OrganizationForm()
    if form.validate_on_submit():
        organization = Organization(owner_id=g.user.id)
        form.populate_obj(organization)
        db.session.add(organization)
        db.session.flush()
        owner_role = db.session.scalar(select(Role).where(Role.name == "Owner"))
        db.session.add_all([
            Subscription(organization_id=organization.id),
            Membership(organization_id=organization.id, user_id=g.user.id,
                       role_id=owner_role.id, status="active"),
        ])
        record(g.user, "created", f"team: {organization}")
        db.session.commit()
        return redirect(url_for("teams.detail", organization_id=organization.id))
    return render_template("teams/form.html", form=form, organization=None)


@bp.get("/<int:organization_id>")
@login_required
def detail(organization_id):
    mine = my_membership(organization_id)
    members = db.session.scalars(
        select(Membership).options(joinedload(Membership.user), joinedload(Membership.role))
        .where(Membership.organization_id == organization_id).order_by(Membership.id)
    ).all()
    form = InviteForm()
    form.role_id.choices = invite_roles()
    return render_template(
        "teams/detail.html", organization=mine.organization, mine=mine, members=members,
        form=form, tiers=TIER_SEATS,
    )


def invite_roles():
    roles = db.session.scalars(select(Role).where(Role.name != "Owner").order_by(Role.id.desc()))
    return [(role.id, role.name) for role in roles]


@bp.route("/<int:organization_id>/edit", methods=["GET", "POST"])
@login_required
def edit(organization_id):
    organization = manager_membership(organization_id).organization
    form = OrganizationForm(obj=organization)
    if form.validate_on_submit():
        form.populate_obj(organization)
        db.session.commit()
        flash("Team saved.", "success")
        return redirect(url_for("teams.detail", organization_id=organization_id))
    return render_template("teams/form.html", form=form, organization=organization)


@bp.post("/<int:organization_id>/delete")
@login_required
def delete(organization_id):
    organization = manager_membership(organization_id).organization
    record(g.user, "deleted", f"team: {organization}")
    db.session.delete(organization)
    db.session.commit()
    flash("Team deleted.", "success")
    return redirect(url_for("teams.index"))


@bp.post("/<int:organization_id>/tier")
@login_required
def change_tier(organization_id):
    organization = manager_membership(organization_id).organization
    tier = request.form.get("tier")
    if tier not in TIER_SEATS:
        abort(400)
    if TIER_SEATS[tier] < seats_used(organization_id):
        flash("Your team has more people than that plan allows.", "error")
    else:
        organization.subscription.tier = tier
        organization.subscription.seats = TIER_SEATS[tier]
        db.session.commit()
        flash("Team plan changed.", "success")
    return redirect(url_for("teams.detail", organization_id=organization_id))


def seats_used(organization_id):
    return db.session.scalar(
        select(func.count()).select_from(Membership)
        .where(Membership.organization_id == organization_id)
    )


@bp.post("/<int:organization_id>/invite")
@login_required
def invite(organization_id):
    organization = manager_membership(organization_id).organization
    form = InviteForm()
    form.role_id.choices = invite_roles()
    if form.validate_on_submit():
        problem = send_invite(organization, form.email.data.lower(), form.role_id.data)
        flash(problem or "Invitation sent. They will see it in Juggle.", "error" if problem else "success")
    else:
        flash_errors(form)
    return redirect(url_for("teams.detail", organization_id=organization_id))


def send_invite(organization, email, role_id):
    """Returns the reason it failed, or None."""
    person = db.session.scalar(select(User).where(User.email == email))
    if person is None:
        return "Nobody has signed up with that email yet."
    if person.id in {m.user_id for m in organization.memberships}:
        return f"{person.name} is already on the list."
    if seats_used(organization.id) >= organization.subscription.seats:
        return "All seats are taken. Change the team plan first."
    db.session.add(Membership(organization_id=organization.id, user_id=person.id, role_id=role_id))
    notify(person.id, f"{g.user.name} invited you to {organization}. Open Teams to answer.")
    db.session.commit()
    return None


@bp.post("/invites/<int:member_id>/<any(accept, decline):answer>")
@login_required
def answer_invite(member_id, answer):
    membership = db.first_or_404(
        select(Membership).where(
            Membership.id == member_id, Membership.user_id == g.user.id,
            Membership.status == "invited",
        )
    )
    organization = membership.organization
    if answer == "accept":
        membership.status = "active"
        notify(organization.owner_id, f"{g.user.name} joined {organization}.")
        flash(f"You joined {organization}.", "success")
    else:
        db.session.delete(membership)
        flash("Invitation declined.", "info")
    db.session.commit()
    return redirect(url_for("teams.index"))


@bp.post("/<int:organization_id>/members/<int:member_id>/remove")
@login_required
def remove_member(organization_id, member_id):
    """Managers can remove people, and anyone can leave."""
    mine = my_membership(organization_id)
    membership = db.first_or_404(
        select(Membership).where(
            Membership.id == member_id, Membership.organization_id == organization_id
        )
    )
    leaving = membership.id == mine.id
    if not leaving and not mine.role.can_manage_members:
        abort(403)
    if membership.user_id == mine.organization.owner_id:
        flash("The owner cannot leave. Delete the team instead.", "error")
        return redirect(url_for("teams.detail", organization_id=organization_id))
    db.session.delete(membership)
    db.session.commit()
    flash("You left the team." if leaving else "Person removed.", "success")
    if leaving:
        return redirect(url_for("teams.index"))
    return redirect(url_for("teams.detail", organization_id=organization_id))


@bp.get("/<int:organization_id>/members/<int:member_id>")
@login_required
def member_plan(organization_id, member_id):
    member = member_for_coach(organization_id, member_id)
    week_start = monday_of(local_now(member.user).date())
    plan = plan_service.get_plan(member.user, week_start)
    version = plan_service.current_version(plan)
    comments = plan.comments if plan else []
    return render_template(
        "teams/member.html", organization=member.organization, member=member, version=version,
        week_start=week_start, blocks=plan_service.version_blocks(version), comments=comments,
        completion=[
            row for row in plan_service.completion_by_role(version) if not row["role"].is_personal
        ],
        form=CommentForm(),
    )


@bp.post("/<int:organization_id>/members/<int:member_id>/comments")
@login_required
def add_comment(organization_id, member_id):
    member = member_for_coach(organization_id, member_id)
    plan = plan_service.get_plan(member.user, monday_of(local_now(member.user).date()))
    form = CommentForm()
    if plan is None:
        flash("There is no plan to comment on yet.", "error")
    elif form.validate_on_submit():
        db.session.add(CoachComment(plan_id=plan.id, author_id=g.user.id, body=form.body.data))
        notify(member.user_id, f"{g.user.name} commented on your week.")
        db.session.commit()
        flash("Comment added.", "success")
    else:
        flash_errors(form)
    return redirect(
        url_for("teams.member_plan", organization_id=organization_id, member_id=member_id)
    )


@bp.post("/comments/<int:comment_id>/delete")
@login_required
def delete_comment(comment_id):
    comment = db.first_or_404(
        select(CoachComment).where(
            CoachComment.id == comment_id, CoachComment.author_id == g.user.id
        )
    )
    db.session.delete(comment)
    db.session.commit()
    flash("Comment deleted.", "success")
    return redirect(url_for("teams.index"))
