"""Reference data (role packs, questions, platforms) and an invented demo person."""
import os
from datetime import time, timedelta

from sqlalchemy import select

from .extensions import db
from .models import (
    AvailabilityWindow,
    CoachComment,
    ContentIdea,
    ContentPillar,
    FixedCommitment,
    Goal,
    GoalTarget,
    LifeArea,
    Membership,
    Milestone,
    Organization,
    PackQuestion,
    PackTemplate,
    PlanTemplate,
    Platform,
    PlatformAccount,
    PostingSlot,
    Profile,
    Project,
    Question,
    Questionnaire,
    QuestionOption,
    PlanningRule,
    RecurrenceRule,
    Role,
    RolePack,
    Routine,
    RoutineStep,
    Subscription,
    Task,
    TaskDependency,
    TemplateItem,
    User,
)
from .services import content_service, intake_service, plan_service
from .services.clock import local_now, monday_of

DEMO_EMAIL = "demo@example.com"
COACH_EMAIL = "coach@example.com"
DEMO_PASSWORD = "demo-pass-123"

LIFE_AREAS = ["Education", "Career", "Money", "Health", "Family", "Community", "Creativity"]

# name, best format, caption limit
PLATFORMS = [
    ("Instagram", "Reels and carousels", 2200),
    ("TikTok", "Short vertical video", 2200),
    ("YouTube", "Long video and Shorts", 5000),
    ("LinkedIn", "Text posts and documents", 3000),
    ("X", "Short posts and threads", 280),
    ("Facebook", "Video and group posts", 5000),
]

PRIORITY = ("How important is this role right now?", "choice", "role.priority", "3",
            [("5", "Top priority"), ("4", "High"), ("3", "Normal"), ("2", "Low"), ("1", "Only if there is time")])


def hours(text, default):
    return (text, "number", "role.weekly_hours", default, [])


# text, kind, target, default, options
CORE_QUESTIONS = [
    ("What is your timezone?", "timezone", "profile.timezone", "UTC", []),
    ("When do you usually wake up?", "time", "profile.wake_time", "07:00", []),
    ("When do you want to be asleep?", "time", "profile.sleep_time", "23:00", []),
    ("When do you focus best?", "choice", "profile.peak_energy", "morning",
     [("morning", "Morning"), ("afternoon", "Afternoon"), ("evening", "Evening")]),
    ("How long can you focus in one go?", "choice", "profile.block_minutes", "60",
     [("30", "30 minutes"), ("45", "45 minutes"), ("60", "1 hour"), ("90", "1.5 hours")]),
    ("How much free time should stay empty?", "choice", "profile.buffer_percent", "40",
     [("20", "A little (20%)"), ("40", "A healthy amount (40%)"), ("60", "A lot (60%)")]),
]

# name: (description, color, life area, weekly hours, questions, suggested weekly activities)
PACKS = {
    "Personal": (
        "Sleep, health and family. Always on, so work cannot take everything.",
        "#3a9159", "Health", 4,
        [hours("How many hours a week do you want for yourself?", "4")],
        [("Exercise", 45, 3), ("Family and friends", 60, 1), ("Plan and tidy up", 30, 1)],
    ),
    "Student": (
        "Classes, assignments, exams and revision.", "#2f6fd6", "Education", 10,
        [hours("How many hours a week do you want to study outside class?", "10"), PRIORITY,
         ("When is your next assignment due?", "date", "task:Finish next assignment", None, []),
         ("When is your next exam?", "date", "task:Prepare for next exam", None, [])],
        [("Review lecture notes", 45, 4), ("Practice problems", 60, 3), ("Reading", 45, 2)],
    ),
    "Freelancer / agency": (
        "Clients, deliverables and revisions.", "#d9562b", "Money", 15,
        [hours("How many hours a week do you spend on client work?", "15"), PRIORITY,
         ("When is your next client delivery?", "date", "task:Finish next client delivery", None, []),
         ("How many new clients do you want to contact each week?", "number",
          "goal:Contact new clients", None, [])],
        [("Client work", 90, 5), ("Find new clients", 45, 2), ("Invoices and admin", 30, 1)],
    ),
    "Creator": (
        "Content ideas, production and posting for each platform.", "#8b4cc2", "Creativity", 6,
        [hours("How many hours a week can you spend on content?", "6"), PRIORITY,
         ("What is your main platform?", "choice", "content.platform", None,
          [(name, name) for name, _format, _limit in PLATFORMS]),
         ("What is your handle there?", "text", "content.handle", None, []),
         ("How many posts a week?", "number", "content.posts_per_week", "3", []),
         ("What is your main topic?", "text", "content.topic", None, [])],
        [("Collect content ideas", 30, 1), ("Batch create content", 90, 2),
         ("Reply to your audience", 30, 3)],
    ),
    "Job seeker": (
        "Applications, follow-ups, interviews and skills.", "#0f8499", "Career", 8,
        [hours("How many hours a week can you spend on your job search?", "8"), PRIORITY,
         ("How many applications do you want to send each week?", "number",
          "goal:Send job applications", "5", []),
         ("When is your next interview?", "date", "task:Prepare for interview", None, [])],
        [("Apply for jobs", 60, 3), ("Practice a key skill", 60, 2),
         ("Follow up on applications", 30, 1), ("Practice interview answers", 45, 1)],
    ),
    "Teacher / tutor": (
        "Lessons, preparation, marking and student follow-up.", "#b8730a", "Career", 8,
        [hours("How many hours a week do you need for preparation and marking?", "8"), PRIORITY,
         ("When is your next exam or report deadline?", "date", "task:Finish marking", None, [])],
        [("Prepare lessons", 60, 3), ("Mark student work", 60, 2), ("Message students", 30, 1)],
    ),
    "Volunteer / community leader": (
        "Meetings, events and a team, with a limit so it does not take over.",
        "#d0386a", "Community", 4,
        [hours("How many hours a week do you want to give, outside meetings?", "4"),
         ("What is the most time it may take, including meetings?", "number",
          "role.weekly_limit_hours", "8", []), PRIORITY,
         ("When is your next event?", "date", "task:Prepare next event", None, [])],
        [("Plan events", 60, 1), ("Check in with the team", 30, 2), ("Messages and admin", 30, 1)],
    ),
}


def seed_reference_data():
    """Safe to run again: it does nothing once the packs exist."""
    if db.session.scalar(select(RolePack).limit(1)):
        return False
    areas = {name: LifeArea(name=name) for name in LIFE_AREAS}
    questionnaire = Questionnaire(name="Signup")
    db.session.add_all([*areas.values(), questionnaire])
    for name, best_format, limit in PLATFORMS:
        db.session.add(Platform(name=name, best_format=best_format, caption_limit=limit))
    db.session.add_all(
        [
            Role(name="Owner", can_view_plans=True, can_manage_members=True),
            Role(name="Coach", can_view_plans=True),
            Role(name="Member"),
        ]
    )
    for position, details in enumerate(CORE_QUESTIONS):
        add_question(questionnaire, position, details)
    for name, (description, color, area, weekly, questions, activities) in PACKS.items():
        pack = RolePack(
            name=name, description=description, color=color, life_area=areas[area],
            default_weekly_hours=weekly, is_personal=name == "Personal",
        )
        template = PlanTemplate(name=f"{name} week", description=f"Suggested week: {name}")
        db.session.add_all([pack, template, PackTemplate(pack=pack, template=template)])
        for title, minutes, times in activities:
            db.session.add(
                TemplateItem(template=template, title=title, minutes=minutes, times_per_week=times)
            )
        for position, details in enumerate(questions):
            question = add_question(questionnaire, position, details)
            db.session.add(PackQuestion(pack=pack, question=question))
    db.session.commit()
    return True


def add_question(questionnaire, position, details):
    text, kind, target, default, options = details
    question = Question(
        questionnaire=questionnaire, text=text, kind=kind, target=target,
        default_value=default, position=position,
    )
    db.session.add(question)
    for value, label in options:
        db.session.add(QuestionOption(question=question, value=value, label=label))
    return question


def add_user(name, email, **profile):
    user = User(name=name, email=email)
    user.set_password(os.getenv("DEMO_PASSWORD") or DEMO_PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(Profile(user_id=user.id, **profile))
    db.session.flush()
    return user


def seed_demo():
    """A student who tutors, leads a society, makes content and is job hunting."""
    if db.session.scalar(select(User).where(User.email == DEMO_EMAIL)):
        return False
    user = add_user("Sam Rivera", DEMO_EMAIL, buffer_percent=40)
    packs = db.session.scalars(select(RolePack)).all()
    intake_service.choose_roles(
        user, [p.id for p in packs if p.name != "Freelancer / agency"]
    )
    roles = {role.name: role for role in user.life_roles}
    student, creator = roles["Student"], roles["Creator"]
    tutor, leader = roles["Teacher / tutor"], roles["Volunteer / community leader"]
    student.priority, student.weekly_hours, leader.weekly_limit_hours = 5, 14, 6
    today = local_now(user).date()

    for title, weekday, start, end, role in [
        ("Statistics lecture", 0, time(9), time(11), student),
        ("Web engineering lab", 1, time(10), time(13), student),
        ("Machine learning lecture", 2, time(9), time(12), student),
        ("Project seminar", 3, time(14), time(16), student),
        ("Tutoring: maths group", 0, time(17), time(19), tutor),
        ("Tutoring: maths group", 2, time(17), time(19), tutor),
        ("Tutoring: exam class", 4, time(16), time(18), tutor),
        ("Society committee", 3, time(18), time(19, 30), leader),
    ]:
        db.session.add(
            FixedCommitment(
                user_role_id=role.id, title=title, weekday=weekday, start_time=start, end_time=end
            )
        )
    add_demo_work(student, leader, roles["Job seeker"], today)
    add_demo_content(creator)
    routine = Routine(user_role_id=roles["Personal"].id, name="Morning routine", start_time=time(7))
    db.session.add(routine)
    db.session.flush()
    for position, (title, minutes) in enumerate([("Stretch", 10), ("Breakfast", 20)], start=1):
        db.session.add(
            RoutineStep(routine_id=routine.id, title=title, minutes=minutes, position=position)
        )
    db.session.add(PlanningRule(user_id=user.id, kind="no_work_after", value="21"))
    db.session.add(
        AvailabilityWindow(user_id=user.id, weekday=6, start_time=time(12), end_time=time(18))
    )
    db.session.commit()

    monday = monday_of(today)
    content_service.fill_week(user, monday)
    for week in (monday, monday + timedelta(weeks=1)):
        plan_service.generate_plan(user, week)
    add_demo_team(user, monday)
    return True


def add_demo_work(student, leader, job_seeker, today):
    goal = Goal(user_role_id=student.id, title="Finish the degree with a strong project")
    db.session.add(goal)
    db.session.flush()
    db.session.add(GoalTarget(goal_id=goal.id, metric="Study sessions", target_value=8))
    project = Project(
        user_role_id=student.id, goal_id=goal.id, name="Final year project",
        due_date=today + timedelta(days=45),
    )
    db.session.add(project)
    db.session.flush()
    milestone = Milestone(
        project_id=project.id, title="First draft", due_date=today + timedelta(days=12)
    )
    db.session.add(milestone)
    db.session.flush()
    research = Task(user_role_id=student.id, project_id=project.id, milestone_id=milestone.id,
                    title="Read five papers", estimated_minutes=180, priority=4)
    draft = Task(user_role_id=student.id, project_id=project.id, milestone_id=milestone.id,
                 title="Write the introduction", estimated_minutes=150, priority=4,
                 due_date=today + timedelta(days=9))
    revision = Task(user_role_id=student.id, title="Statistics revision", estimated_minutes=60)
    db.session.add_all([
        research, draft, revision,
        Task(user_role_id=leader.id, title="Book the hall for the spring event",
             estimated_minutes=30, due_date=today + timedelta(days=3)),
        Task(user_role_id=job_seeker.id, title="Update CV", estimated_minutes=90, priority=4,
             due_date=today + timedelta(days=5)),
    ])
    db.session.flush()
    db.session.add(TaskDependency(task_id=draft.id, depends_on_id=research.id))
    db.session.add(RecurrenceRule(task_id=revision.id, times_per_week=2, minutes=45))


def add_demo_content(creator):
    platforms = {p.name: p for p in db.session.scalars(select(Platform))}
    for name, weekdays in {"Instagram": (1, 4, 6), "LinkedIn": (1, 4)}.items():
        account = PlatformAccount(
            user_role_id=creator.id, platform_id=platforms[name].id, handle="@samstudies"
        )
        db.session.add(account)
        db.session.flush()
        for weekday in weekdays:
            db.session.add(
                PostingSlot(account_id=account.id, weekday=weekday, post_time=time(18))
            )
    pillar = ContentPillar(user_role_id=creator.id, name="Student life with data")
    db.session.add(pillar)
    db.session.flush()
    for title in ["How I plan an exam week", "Three charts everyone misreads",
                  "What tutoring taught me", "My first machine learning mistake"]:
        db.session.add(ContentIdea(pillar_id=pillar.id, title=title))


def add_demo_team(user, monday):
    coach = add_user("Alex Morgan", COACH_EMAIL)
    organization = Organization(owner_id=coach.id, name="Bright Path Coaching")
    db.session.add(organization)
    db.session.flush()
    db.session.add(Subscription(organization_id=organization.id))
    access = {role.name: role.id for role in db.session.scalars(select(Role))}
    for person, role in ((coach, "Owner"), (user, "Member")):
        db.session.add(
            Membership(organization_id=organization.id, user_id=person.id,
                       role_id=access[role], status="active")
        )
    plan = plan_service.get_plan(user, monday)
    db.session.add(
        CoachComment(plan_id=plan.id, author_id=coach.id,
                     body="Good balance this week. Protect your Sunday afternoon.")
    )
    db.session.commit()
