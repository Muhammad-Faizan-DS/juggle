"""Signup: choosing roles, asking the right questions, applying the answers.

A question's `target` decides what its answer changes:
  profile.<field>     a setting on the profile
  role.<field>        a setting on the life role
  task:<title>        a task due on the given date
  goal:<title>        a weekly goal with the given number
  content.<part>      platform, handle, posts per week or main topic
"""
from datetime import time

from sqlalchemy import select

from ..extensions import db
from ..models import (
    Answer,
    ContentPillar,
    Goal,
    GoalTarget,
    IntakeSession,
    PackQuestion,
    Platform,
    PlatformAccount,
    PostingSlot,
    Question,
    Questionnaire,
    RolePack,
    Task,
    UserRolePack,
)

DEADLINE_TASK_MINUTES = 180
POST_TIME = time(18, 0)


def active_questionnaire():
    return db.session.scalar(select(Questionnaire).where(Questionnaire.is_active).limit(1))


def choose_roles(user, pack_ids):
    """Switch packs on or off. Nothing is deleted, so a role can come back."""
    existing = {role.pack_id: role for role in user.life_roles if role.pack_id}
    names = {role.name for role in user.life_roles}
    for pack in db.session.scalars(select(RolePack)):
        wanted = pack.is_personal or pack.id in pack_ids
        if pack.id in existing:
            existing[pack.id].is_active = wanted
        elif wanted:
            name = pack.name if pack.name not in names else f"{pack.name} (pack)"
            db.session.add(
                UserRolePack(
                    user_id=user.id, pack_id=pack.id, name=name, color=pack.color,
                    weekly_hours=pack.default_weekly_hours,
                )
            )
    db.session.commit()


def question_sections(user):
    """Return [(role or None, questions)]: core questions, then each role's."""
    questionnaire = active_questionnaire()
    if questionnaire is None:
        return []
    in_packs = select(PackQuestion.question_id)
    core = db.session.scalars(
        select(Question)
        .where(Question.questionnaire_id == questionnaire.id, Question.id.not_in(in_packs))
        .order_by(Question.position, Question.id)
    ).all()
    sections = [(None, core)]
    roles = db.session.scalars(
        select(UserRolePack)
        .where(
            UserRolePack.user_id == user.id, UserRolePack.is_active, UserRolePack.pack_id.is_not(None)
        )
        .order_by(UserRolePack.id)
    )
    for role in roles:
        questions = db.session.scalars(
            select(Question)
            .join(PackQuestion)
            .where(PackQuestion.pack_id == role.pack_id,
                   Question.questionnaire_id == questionnaire.id)
            .order_by(Question.position, Question.id)
        ).all()
        if questions:
            sections.append((role, questions))
    return sections


def current_value(user, role, question):
    """Prefill: the saved setting if there is one, else the question's default."""
    scope, _, name = question.target.partition(".")
    if scope == "profile" and user.profile:
        return getattr(user.profile, name)
    if scope == "role" and role:
        return getattr(role, name)
    return None


def save_answers(user, answers):
    """`answers` is a list of (role or None, question, value). Blank ones are skipped."""
    session = IntakeSession(user_id=user.id, questionnaire_id=active_questionnaire().id)
    db.session.add(session)
    db.session.flush()
    content = {}
    for role, question, value in answers:
        if value in (None, ""):
            continue
        db.session.add(
            Answer(
                session_id=session.id, question_id=question.id,
                user_role_id=role.id if role else None, value=str(value)[:300],
            )
        )
        if question.target.startswith("content."):
            content.setdefault(role, {})[question.target.partition(".")[2]] = value
        else:
            apply_answer(user, role, question.target, value)
    for role, details in content.items():
        apply_content(role, details)
    db.session.commit()


def apply_answer(user, role, target, value):
    if target.startswith("profile."):
        setattr(user.profile, target.partition(".")[2], value)
    elif target.startswith("role."):
        setattr(role, target.partition(".")[2], value)
    elif target.startswith("task:"):
        save_deadline(role, target.partition(":")[2], value)
    elif target.startswith("goal:"):
        save_goal(role, target.partition(":")[2], value)


def save_deadline(role, title, due_date):
    task = db.session.scalar(
        select(Task).where(
            Task.user_role_id == role.id, Task.title == title, Task.status == "open"
        )
    )
    if task is None:
        task = Task(
            user_role_id=role.id, title=title, priority=4, estimated_minutes=DEADLINE_TASK_MINUTES
        )
        db.session.add(task)
    task.due_date = due_date


def save_goal(role, title, number):
    goal = db.session.scalar(select(Goal).where(Goal.user_role_id == role.id, Goal.title == title))
    if goal is None:
        goal = Goal(user_role_id=role.id, title=title)
        db.session.add(goal)
        db.session.flush()
        db.session.add(GoalTarget(goal_id=goal.id, metric=title, target_value=number))
    elif goal.targets:
        goal.targets[0].target_value = number


def apply_content(role, details):
    """Create the first account, its posting days and a main topic."""
    platform = db.session.scalar(select(Platform).where(Platform.name == details.get("platform")))
    if platform:
        account = db.session.scalar(
            select(PlatformAccount).where(
                PlatformAccount.user_role_id == role.id, PlatformAccount.platform_id == platform.id
            )
        )
        if account is None:
            account = PlatformAccount(
                user_role_id=role.id, platform_id=platform.id,
                handle=details.get("handle") or "my account",
            )
            db.session.add(account)
            db.session.flush()
            posts = min(7, details.get("posts_per_week") or 0)
            for index in range(posts):
                db.session.add(
                    PostingSlot(
                        account_id=account.id, weekday=index * 7 // posts, post_time=POST_TIME
                    )
                )
    topic = details.get("topic")
    if topic and topic not in {pillar.name for pillar in role.content_pillars}:
        db.session.add(ContentPillar(user_role_id=role.id, name=topic))
