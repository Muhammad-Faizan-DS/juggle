"""End-to-end checks through the real routes."""
from datetime import date, datetime

import pytest
from sqlalchemy import select

from juggle import models as m
from juggle.extensions import db
from juggle.resources import ALL_RESOURCES, RESOURCES
from juggle.seed import DEMO_EMAIL, DEMO_PASSWORD
from juggle.services import plan_service

WEEK = date(2027, 1, 4)
USER_SLUGS = [r.slug for r in ALL_RESOURCES if not r.is_admin]
ADMIN_SLUGS = [r.slug for r in ALL_RESOURCES if r.is_admin]


def first(model, **filters):
    return db.session.scalars(select(model).filter_by(**filters)).first()


def latest(user, week=WEEK):
    db.session.expire_all()
    return plan_service.current_version(plan_service.get_plan(user, week))


def form_values(resource, user, item=None):
    """Valid sample input for any record type, built from its description."""
    values = {}
    for field in resource.fields:
        if field.ref:
            records = db.session.scalars(RESOURCES_BY_MODEL[field.ref].query(user)).all()
            values[field.name] = str(records[0].id) if records and field.required else ""
        elif field.kind == "boolean":
            values[field.name] = "y"
        elif field.kind in ("choice", "integer_choice"):
            values[field.name] = field.choices[0][0]
        elif field.kind == "integer":
            values[field.name] = str(max(field.low, 5) if field.high >= 5 else field.low)
        else:
            values[field.name] = {
                "date": "2027-03-09", "time": "10:15", "datetime": "2027-03-09T10:15",
                "color": "#123456",
            }.get(field.kind, "Sample")
    special = {
        "rules": {"value": "20"}, "commitments": {"end_time": "11:15", "starts_on": "", "ends_on": ""},
        "availability": {"end_time": "11:15"}, "questions": {"kind": "text", "target": "goal:Sample"},
        "roles": {"weekly_limit_hours": ""},
    }
    return values | special.get(resource.slug, {})


RESOURCES_BY_MODEL = {r.model: r for r in ALL_RESOURCES}


def prepare_references(user, slug):
    """Link records need unused partners."""
    student = first(m.UserRolePack, user_id=user.id, name="Student")
    if slug in ("recurring", "dependencies"):
        tasks = [m.Task(user_role_id=student.id, title=f"Extra {i}") for i in range(2)]
        db.session.add_all(tasks)
        db.session.commit()
        ids = [str(task.id) for task in tasks]
        return {"task_id": ids[0]} | ({"depends_on_id": ids[1]} if slug == "dependencies" else {})
    if slug == "pack-questions":
        used = select(m.PackQuestion.question_id)
        return {"question_id": str(db.session.scalars(
            select(m.Question.id).where(m.Question.id.not_in(used))).first())}
    if slug == "pack-templates":
        return {"template_id": str(db.session.scalars(
            select(m.PlanTemplate.id).order_by(m.PlanTemplate.id.desc())).first())}
    return {}


# --- Schema and CRUD -------------------------------------------------------------


def test_schema_has_at_least_40_connected_tables(app):
    tables = db.metadata.tables.values()
    referenced = {fk.column.table.name for t in tables for fk in t.foreign_keys}
    assert len(tables) == 50
    assert all(t.foreign_keys or t.name in referenced for t in tables)


@pytest.mark.parametrize("slug", USER_SLUGS + ADMIN_SLUGS)
def test_create_read_update_delete(client, demo, slug):
    demo.is_admin = True
    db.session.commit()
    resource = RESOURCES[slug]
    data = form_values(resource, demo) | prepare_references(demo, slug)
    before = set(db.session.scalars(select(resource.model.id)))

    assert client.get(f"/manage/{slug}/new").status_code == 200
    response = client.post(f"/manage/{slug}/new", data=data)
    assert response.status_code == 302, response.text
    (new_id,) = set(db.session.scalars(select(resource.model.id))) - before

    assert client.get(f"/manage/{slug}").status_code == 200
    assert client.get(f"/manage/{slug}/{new_id}/edit").status_code == 200
    text = next((f.name for f in resource.fields if f.kind == "text" and not f.ref and f.name != "value"), None)
    if text:
        data[text] = "Changed"
    assert client.post(f"/manage/{slug}/{new_id}/edit", data=data).status_code == 302
    db.session.expire_all()
    if text:
        assert getattr(db.session.get(resource.model, new_id), text) == "Changed"

    assert client.get(f"/manage/{slug}/{new_id}/delete").status_code == 405
    assert client.post(f"/manage/{slug}/{new_id}/delete").status_code == 302
    db.session.expire_all()
    assert db.session.get(resource.model, new_id) is None


# --- Privacy and security ----------------------------------------------------------


@pytest.mark.parametrize("slug", USER_SLUGS)
def test_other_people_cannot_reach_my_records(client, coach, demo, slug):
    resource = RESOURCES[slug]
    if db.session.scalars(resource.query(demo)).first() is None:
        client.post(f"/manage/{slug}/new", data=form_values(resource, demo))
    record = db.session.scalars(resource.query(demo)).first()
    assert record is not None
    assert coach.get(f"/manage/{slug}/{record.id}/edit").status_code == 404
    assert coach.post(f"/manage/{slug}/{record.id}/delete").status_code == 404


def test_cannot_attach_records_to_someone_elses_role(coach, demo):
    role = first(m.UserRolePack, user_id=demo.id)
    data = form_values(RESOURCES["tasks"], demo) | {"user_role_id": str(role.id), "title": "Sneaky"}
    assert coach.post("/manage/tasks/new", data=data).status_code == 200
    assert first(m.Task, title="Sneaky") is None


def test_admin_pages_are_hidden(client):
    assert client.get("/manage/packs").status_code == 404


def test_pages_need_login_and_next_stays_local(app, demo):
    client = app.test_client()
    assert "/login?next=/today" in client.get("/today").location
    login = {"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example"):
        browser = app.test_client()
        assert browser.post("/login", data=login, query_string={"next": bad}).location == "/today"
    assert client.post("/login", data=login | {"password": "wrong"}).status_code == 200


def test_csrf_is_enforced(app, demo):
    app.config["WTF_CSRF_ENABLED"] = True
    assert app.test_client().post("/logout").status_code == 400


def test_theme_cookie(client):
    response = client.post("/account/theme", data={"theme": "dark"})
    assert "theme=dark" in response.headers["Set-Cookie"]
    assert 'data-theme="dark"' in client.get("/today").text


# --- Validation ----------------------------------------------------------------------


def test_signup_validation_and_duplicate_email(app, demo):
    client = app.test_client()
    good = {"name": "New", "email": "new@example.com", "password": "long-enough", "confirm": "long-enough"}
    for change in ({"email": "nope"}, {"password": "short", "confirm": "short"}, {"confirm": "other"},
                   {"name": "   "}, {"email": DEMO_EMAIL.upper()}):
        assert client.post("/signup", data=good | change).status_code == 200
    assert client.post("/signup", data=good).status_code == 302


@pytest.mark.parametrize("slug,change", [
    ("tasks", {"title": "   "}), ("tasks", {"estimated_minutes": "-5"}),
    ("tasks", {"estimated_minutes": "abc"}), ("commitments", {"end_time": "09:00"}),
    ("rules", {"value": "99"}), ("rules", {"value": "abc"}), ("roles", {"weekly_limit_hours": "1"}),
    ("roles", {"color": "red;"}), ("steps", {"minutes": "0"}),
])
def test_bad_input_is_rejected(client, demo, slug, change):
    resource = RESOURCES[slug]
    count = len(db.session.scalars(select(resource.model)).all())
    response = client.post(f"/manage/{slug}/new", data=form_values(resource, demo) | change)
    assert response.status_code == 200 and "role=\"alert\"" in response.text
    assert len(db.session.scalars(select(resource.model)).all()) == count


def test_task_order_cannot_loop(client, demo):
    link = first(m.TaskDependency)
    data = {"task_id": link.depends_on_id, "depends_on_id": link.task_id}
    assert "loop" in client.post("/manage/dependencies/new", data=data).text


def test_personal_role_is_protected(client, demo):
    role = first(m.UserRolePack, user_id=demo.id, name="Personal")
    client.post(f"/manage/roles/{role.id}/delete")
    db.session.expire_all()
    assert first(m.UserRolePack, id=role.id)


# --- The whole journey ------------------------------------------------------------------


def test_new_user_gets_a_plan(app):
    client = app.test_client()
    client.post("/signup", data={"name": "Ana", "email": "ana@example.com",
                                 "password": "long-enough", "confirm": "long-enough"})
    packs = {p.name: p.id for p in db.session.scalars(select(m.RolePack))}
    chosen = [packs["Student"], packs["Creator"], packs["Volunteer / community leader"]]
    assert client.post("/setup/roles", data={"packs": chosen}).status_code == 302
    custom = {"name": "Runner", "weekly_hours": "3", "has_goals": "y"}
    assert client.post("/setup/custom-role", data=custom).status_code == 302
    assert "Runner" in client.get("/setup/roles").text

    user = first(m.User, email="ana@example.com")
    page = client.get("/setup/questions")
    assert page.status_code == 200 and "What is your main platform?" in page.text
    from juggle.services.intake_service import question_sections
    replies = {"profile.timezone": "Asia/Tokyo", "profile.wake_time": "06:30",
               "profile.sleep_time": "22:30", "profile.peak_energy": "evening",
               "profile.block_minutes": "45", "profile.buffer_percent": "40",
               "role.weekly_hours": "5", "role.priority": "3", "role.weekly_limit_hours": "7",
               "task:Prepare for next exam": "2027-01-08", "content.platform": "TikTok",
               "content.handle": "@ana", "content.posts_per_week": "3", "content.topic": "Running"}
    data = {f"q{q.id}_{role.id if role else 0}": replies.get(q.target, "")
            for role, questions in question_sections(user) for q in questions}
    for _ in range(2):  # answering again must not create duplicates
        response = client.post("/setup/questions", data=data)
        assert response.status_code == 302, response.text
    db.session.expire_all()
    assert user.profile.timezone == "Asia/Tokyo" and user.profile.block_minutes == 45
    assert len(db.session.scalars(select(m.PlatformAccount)).all()) == 1
    assert len(db.session.scalars(select(m.PostingSlot)).all()) == 3
    exam = first(m.Task, title="Prepare for next exam")
    blocks = [b for b in latest(user).blocks if b.task_id == exam.id]
    assert sum(b.minutes for b in blocks) == exam.estimated_minutes
    assert all(b.day <= exam.due_date for b in blocks)
    assert any(b.title == "Runner: focus time" for b in latest(user).blocks)


@pytest.mark.parametrize("url", [
    "/today", "/week/2027-01-04", "/week/2027-01-11", "/week/2020-01-06", "/day-changed",
    "/week/2027-01-04/review", "/week/2027-01-04/versions/1", "/content/2027-01-04",
    "/setup/roles", "/setup/questions", "/setup/custom-role", "/teams/", "/teams/new",
    "/account/settings", "/account/notifications", "/account/history", "/account/export",
])
def test_pages_open(client, url):
    assert client.get(url).status_code == 200


def test_role_page_and_public_pages(app, client, demo):
    for role in demo.life_roles:
        assert client.get(f"/setup/roles/{role.id}").status_code == 200
    visitor = app.test_client()
    for url in ("/", "/login", "/signup"):
        assert visitor.get(url).status_code == 200
    for url in ("/week/2027-99-99", "/nothing", "/manage/nothing"):
        assert client.get(url).status_code == 404


def test_plan_has_no_overlaps_and_respects_rules(client, demo):
    blocks = latest(demo).blocks
    work = [b for b in blocks if b.kind == "work"]
    assert work and all(b.end_minute <= 21 * 60 for b in work)
    for block in work:
        for other in blocks:
            if other is not block and other.day == block.day:
                assert block.end_minute <= other.start_minute or other.end_minute <= block.start_minute


def test_finish_undo_and_replan(client, demo, set_clock):
    block = next(b for b in latest(demo).blocks if b.kind == "work" and b.day == WEEK)
    title = block.title
    client.post(f"/blocks/{block.id}/done")
    client.post(f"/blocks/{block.id}/done")
    assert len(db.session.scalars(select(m.TimeEntry)).all()) == 1
    client.post(f"/blocks/{block.id}/planned")
    assert db.session.scalars(select(m.TimeEntry)).all() == []
    client.post(f"/blocks/{block.id}/done")

    set_clock(datetime(2027, 1, 4, 15, 0))
    response = client.post("/day-changed", data={
        "reason": "Dentist", "start_time": "15:00", "end_time": "18:00"})
    assert response.status_code == 302
    version = latest(demo)
    assert version.number == 2 and version.adjustments[0].lost_minutes == 180
    kept = [b for b in version.blocks if (b.day, b.status, b.title) == (WEEK, "done", title)]
    assert len(kept) == 1 and kept[0].end_minute <= 8 * 60 and len(kept[0].time_entries) == 1
    fresh = [b for b in version.blocks if b.kind == "work" and b.day == WEEK and b.start_minute >= 900]
    assert all(b.start_minute >= 18 * 60 for b in fresh)
    # A block from the old version can no longer be changed.
    assert client.post(f"/blocks/{block.id}/missed").status_code == 302
    assert len(db.session.scalars(select(m.TimeEntry)).all()) == 1


def test_future_blocks_cannot_be_finished_early(client, demo):
    block = next(b for b in latest(demo).blocks if b.kind == "work" and b.day > WEEK)
    client.post(f"/blocks/{block.id}/done")
    db.session.expire_all()
    assert db.session.get(m.TimeBlock, block.id).status == "planned"


def test_focus_role_gets_more_time_when_overloaded(client, demo):
    roles = [r for r in demo.life_roles if not r.is_personal]
    for role in roles:
        role.weekly_hours = 30
        role.weekly_limit_hours = None
    db.session.commit()

    def hours(role):
        return next(r["scheduled"] for r in latest(demo).role_summary if r["role_id"] == role.id)

    job = next(r for r in roles if r.name == "Job seeker")
    client.post("/week/2027-01-04/generate", data={"focus_role_id": ""})
    balanced = hours(job)
    page = client.get("/week/2027-01-04").text
    assert "too full" in page
    client.post("/week/2027-01-04/generate", data={"focus_role_id": str(job.id)})
    assert hours(job) > balanced
    assert latest(demo).scheduled_minutes <= latest(demo).capacity_minutes


def test_starting_midweek_asks_for_part_of_the_week(client, demo, set_clock):
    db.session.delete(plan_service.get_plan(demo, WEEK))
    db.session.commit()
    student = first(m.UserRolePack, name="Student")
    student.weekly_hours = 14
    db.session.execute(db.delete(m.Task))
    db.session.commit()
    set_clock(datetime(2027, 1, 8, 7, 0))  # Friday: three days left
    for _ in range(2):
        client.post("/week/2027-01-04/generate", data={"focus_role_id": ""})
        row = next(r for r in latest(demo).role_summary if r["role_id"] == student.id)
        assert row["requested"] == 6 * 60


def test_weekly_limit_is_respected(client, demo):
    leader = first(m.UserRolePack, name="Volunteer / community leader")
    leader.weekly_hours, leader.weekly_limit_hours = 6, 6
    db.session.commit()
    client.post("/week/2027-01-04/generate", data={"focus_role_id": ""})
    row = next(r for r in latest(demo).role_summary if r["role_id"] == leader.id)
    assert row["fixed"] + row["scheduled"] <= 6 * 60
    assert any("6h limit" in w for w in latest(demo).warnings)


def test_next_week_does_not_repeat_booked_task(client, demo):
    task = first(m.Task, title="Update CV")
    client.post("/week/2027-01-11/generate", data={"focus_role_id": ""})
    assert not [b for b in latest(demo, date(2027, 1, 11)).blocks if b.task_id == task.id]
    assert client.post("/week/2026-12-28/generate", data={}).status_code == 404


def test_review_lowers_targets_once_and_plans_next_week(client, demo, set_clock):
    set_clock(datetime(2027, 1, 10, 20, 0))
    student = first(m.UserRolePack, name="Student")
    before = student.weekly_hours
    data = {"wins": "Good", "blockers": "", "focus_role_id": str(student.id), "lower_targets": "y"}
    for _ in range(2):
        response = client.post("/week/2027-01-04/review", data=data)
        assert response.location == "/week/2027-01-11"
    db.session.expire_all()
    assert before * 0.8 < student.weekly_hours < before
    assert plan_service.get_plan(demo, date(2027, 1, 11)).focus_role_id == student.id
    assert client.get("/week/2027-01-04/review").status_code == 200


def test_today_actions(client, demo):
    task, routine = first(m.Task, title="Update CV"), first(m.Routine)
    client.post(f"/tasks/{task.id}/complete")
    client.post(f"/routines/{routine.id}/log")
    client.post("/check-in", data={"energy": "4", "note": "Fine"})
    client.post("/check-in", data={"energy": "2", "note": ""})
    db.session.expire_all()
    assert task.status == "done" and first(m.RoutineLog)
    assert [c.energy for c in db.session.scalars(select(m.CheckIn))] == [2]
    client.post(f"/routines/{routine.id}/log")
    assert first(m.RoutineLog) is None


def test_content_fill_reuses_ideas_and_never_duplicates(client, demo):
    posts = db.session.scalars(select(m.PlatformPost)).all()
    tuesday = [p for p in posts if p.scheduled_at.weekday() == 1]
    assert len(tuesday) == 2 and tuesday[0].content_item_id == tuesday[1].content_item_id
    client.post("/content/2027-01-04/fill")
    assert len(db.session.scalars(select(m.PlatformPost)).all()) == len(posts)
    client.post("/content/2027-01-11/fill")
    assert "still empty" in client.get("/content/2027-01-11").text


def test_caption_limit_depends_on_platform(client, demo):
    x = first(m.Platform, name="X")
    creator = first(m.UserRolePack, name="Creator")
    account = m.PlatformAccount(user_role_id=creator.id, platform_id=x.id, handle="@sam")
    db.session.add(account)
    db.session.commit()
    data = {"content_item_id": first(m.ContentItem).id, "account_id": account.id,
            "scheduled_at": "2027-02-01T10:00", "status": "draft", "caption": "a" * 281}
    assert "at most 280" in client.post("/manage/posts/new", data=data).text


# --- Teams ----------------------------------------------------------------------------


def test_team_journey(app, client, coach, demo, login):
    team = first(m.Organization)
    member = first(m.Membership, user_id=demo.id)
    url = f"/teams/{team.id}/members/{member.id}"
    page = coach.get(url).text
    assert "Private" in page and "Morning routine" not in page and "Exercise" not in page
    assert client.get(url).status_code == 403
    assert client.post(f"/teams/{team.id}/delete").status_code == 403
    assert coach.post(f"{url}/comments", data={"body": "Nice"}).status_code == 302
    assert "commented on your week" in client.get("/account/notifications").text
    comment = first(m.CoachComment, body="Nice")
    assert client.post(f"/teams/comments/{comment.id}/delete").status_code == 404
    assert coach.post(f"/teams/comments/{comment.id}/delete").status_code == 302

    client.post(f"{url}/remove")
    assert coach.get(url).status_code == 404
    access = first(m.Role, name="Member").id
    invite = {"email": DEMO_EMAIL, "role_id": access}
    coach.post(f"/teams/{team.id}/invite", data=invite)
    member = first(m.Membership, user_id=demo.id)
    assert member.status == "invited"
    assert coach.get(f"/teams/{team.id}/members/{member.id}").status_code == 404
    assert client.get("/teams/").status_code == 200
    client.post(f"/teams/invites/{member.id}/accept")
    assert coach.get(f"/teams/{team.id}/members/{member.id}").status_code == 200
    assert coach.post(f"/teams/{team.id}/tier", data={"tier": "team"}).status_code == 302
    assert coach.post(f"/teams/{team.id}/tier", data={"tier": "free"}).status_code == 400
    assert coach.get(f"/teams/{team.id}").status_code == 200
    assert coach.post(f"/teams/{team.id}/edit", data={"name": "New name"}).status_code == 302
    assert coach.post(f"/teams/{team.id}/delete").status_code == 302


def test_settings_export_and_account_deletion(client, demo):
    data = client.get("/account/export").json
    assert data["account"]["email"] == DEMO_EMAIL and data["time-blocks"]
    assert "password_hash" not in str(data)
    settings = {"name": "Sam", "timezone": "Europe/Paris", "wake_time": "08:00",
                "sleep_time": "00:30", "peak_energy": "morning", "block_minutes": "45",
                "buffer_percent": "30"}
    assert client.post("/account/settings", data=settings).status_code == 302
    assert client.post("/week/2027-01-04/generate", data={"focus_role_id": ""}).status_code == 302
    user_id = demo.id
    client.post("/account/delete", data={"password": "wrong"})
    assert db.session.get(m.User, user_id)
    client.post("/account/delete", data={"password": DEMO_PASSWORD})
    db.session.expire_all()
    assert db.session.get(m.User, user_id) is None
    assert db.session.scalars(select(m.TimeBlock)).all() == []
    assert client.get("/today").status_code == 302
    newest = max(db.session.scalars(select(m.User.id)), default=0)
    app_client = client.application.test_client()
    app_client.post("/signup", data={"name": "B", "email": "b@example.com",
                                     "password": "long-enough", "confirm": "long-enough"})
    assert first(m.User, email="b@example.com").id > max(newest, user_id)


def test_overlapping_commitments_warn(client, demo):
    student = first(m.UserRolePack, name="Student")
    client.post("/manage/commitments/new", data={
        "title": "Clash", "user_role_id": student.id, "weekday": "2",
        "start_time": "11:00", "end_time": "12:30"})
    client.post("/week/2027-01-04/generate", data={"focus_role_id": ""})
    assert any("Clash" in w and "Wednesday" in w for w in latest(demo).warnings)


def test_strange_addresses_are_not_found(client):
    huge = "9" * 30
    for url in (f"/manage/tasks/{huge}/edit", "/week/9999-12-27", "/content/0001-01-01",
                f"/account/history?page={huge}", f"/manage/tasks?page={huge}"):
        assert client.get(url).status_code == 404
    assert client.post(f"/blocks/{huge}/done").status_code == 404


def test_day_changed_needs_both_times_or_none(client):
    for times in ({"start_time": "10:00"}, {"end_time": "10:00"}):
        page = client.post("/day-changed", data={"reason": "Sick", **times})
        assert page.status_code == 200 and "Fill in both times" in page.text
    late = client.post("/day-changed", data={"reason": "Sick", "start_time": "11:00", "end_time": "10:00"})
    assert "End must be later" in late.text
    assert client.post("/day-changed", data={"reason": "Sick"}).status_code == 302


def test_null_characters_are_removed_from_text(demo, client):
    pillar = db.session.scalars(RESOURCES["pillars"].query(demo)).first()
    client.post("/manage/ideas/new", data={"pillar_id": pillar.id, "title": "Good\0 idea"})
    assert db.session.scalar(select(m.ContentIdea).filter_by(title="Good idea"))


def test_a_clash_between_two_tabs_shows_the_latest(demo, client, monkeypatch):
    client.post("/check-in", data={"energy": "2"})
    monkeypatch.setattr("juggle.services.day_service.check_in_for", lambda user, day: None)  # as a second tab saw it
    answer = client.post("/check-in", data={"energy": "4"})
    assert answer.status_code == 302 and answer.location == "/today"


def test_replanning_sends_one_message_per_deadline(demo, client):
    role = demo.life_roles[0]
    db.session.add(m.Task(user_role_id=role.id, title="Too big", estimated_minutes=9000, due_date=date(2027, 1, 6)))
    db.session.commit()
    for _ in range(3):
        client.post("/week/2027-01-04/generate", data={"focus_role_id": ""})
    messages = db.session.scalars(select(m.Notification).filter_by(user_id=demo.id)).all()
    assert sum(n.message.startswith("'Too big'") for n in messages) == 1


def test_buttons_keep_working_on_a_page_left_open_all_day(app):
    assert app.config["WTF_CSRF_TIME_LIMIT"] is None


def test_every_page_can_offer_motion_and_never_prefetches_the_export(client):
    page = client.get("/account/").text
    assert "data-ask-motion hidden" in page and '"not": {"href_matches": "/account/export"}' in page


def test_every_answer_carries_safety_headers(client):
    for address in ("/today", "/login", "/static/style.css", "/nope"):
        headers = client.get(address).headers
        assert headers["X-Frame-Options"] == "SAMEORIGIN"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "same-origin"
        assert "no-cache" in headers["Cache-Control"] and "public" not in headers["Cache-Control"]


@pytest.mark.parametrize("sent,saved", [("Asia/Karachi", "Asia/Karachi"), ("Mars/Base", "UTC"), (None, "UTC")])
def test_signup_uses_the_time_zone_of_the_browser(app, sent, saved):
    person = {"name": "New", "email": "new@example.com", "password": "long-enough", "confirm": "long-enough"}
    app.test_client().post("/signup", data=person | ({"timezone": sent} if sent else {}))
    assert db.session.scalar(select(m.Profile.timezone)) == saved


def test_one_tap_corrects_the_time_zone(client, demo):
    demo.profile.timezone = "UTC"
    db.session.commit()
    before = latest(demo).number
    assert "data-ask-zone" in client.get("/today").text
    client.post("/account/timezone", data={"timezone": "Mars/Base"})
    db.session.expire_all()
    assert demo.profile.timezone == "UTC"
    client.post("/account/timezone", data={"timezone": "Asia/Karachi"})
    db.session.expire_all()
    assert demo.profile.timezone == "Asia/Karachi" and latest(demo).number == before + 1
    assert "data-ask-zone" not in client.get("/today").text
