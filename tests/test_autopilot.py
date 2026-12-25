"""After setup, the plan has to look after itself."""
from datetime import date, datetime, timedelta

from sqlalchemy import select

from juggle import models as m
from juggle.extensions import db
from juggle.services import plan_service

WEEK = date(2027, 1, 4)


def first(model, **values):
    return db.session.scalar(select(model).filter_by(**values))


def latest(user, week=WEEK):
    db.session.expire_all()
    return plan_service.current_version(plan_service.get_plan(user, week))


def work_today(user, day=WEEK):
    return [b for b in latest(user).blocks if b.kind == "work" and b.day == day]


def at(minute, day=WEEK):
    return datetime.combine(day, datetime.min.time()) + timedelta(minutes=minute)


def test_a_new_week_plans_itself(client, demo, set_clock):
    third_week = WEEK + timedelta(weeks=2)
    set_clock(at(8 * 60, third_week))
    assert latest(demo, third_week) is None
    assert client.get("/today").status_code == 200
    assert latest(demo, third_week).blocks
    client.get("/today")
    assert latest(demo, third_week).number == 1


def test_missed_work_moves_by_itself(client, demo, set_clock):
    block = work_today(demo)[0]
    title = block.title
    set_clock(at(block.end_minute))
    page = client.get("/today").text
    assert title in page
    version = latest(demo)
    assert version.number == 2
    old = [b for b in version.blocks if (b.day, b.start_minute) == (WEEK, block.start_minute)]
    assert old[0].status == "missed"
    client.get("/today")
    assert latest(demo).number == 2  # nothing left to move


def test_start_times_the_work_and_done_logs_real_minutes(client, demo, set_clock):
    block = work_today(demo)[0]
    late = block.start_minute + 5
    set_clock(at(late))
    client.post(f"/blocks/{block.id}/start")
    assert 'data-step="doing' in client.get("/today").text
    client.post(f"/blocks/{block.id}/extend")
    set_clock(at(late + 12))
    client.post(f"/blocks/{block.id}/done")
    assert first(m.TimeEntry).minutes == 12


def test_running_work_is_never_moved(client, demo, set_clock):
    block = work_today(demo)[0]
    set_clock(at(block.start_minute))
    client.post(f"/blocks/{block.id}/start")
    set_clock(at(block.end_minute + 5))
    assert 'data-step="doing' in client.get("/today").text
    assert latest(demo).number == 1
    student = first(m.UserRolePack, name="Student")
    client.post("/manage/tasks/new", data={"title": "Extra", "user_role_id": student.id,
                                           "estimated_minutes": 30, "priority": 3, "status": "open"})
    assert [b for b in latest(demo).blocks if b.started_at and b.status == "planned"]


def test_starting_early_stops_before_the_next_thing(client, demo, set_clock):
    blocks = [b for b in latest(demo).blocks if b.day == WEEK]
    lecture = next(b for b in blocks if b.title == "Statistics lecture")
    work = next(b for b in blocks if b.kind == "work" and b.start_minute >= lecture.end_minute)
    for block in blocks:  # nothing else before the lecture
        if block.start_minute < lecture.start_minute:
            block.status = "done"
    db.session.commit()
    begins = lecture.start_minute
    set_clock(at(begins - 10))
    client.post(f"/blocks/{work.id}/start")
    db.session.expire_all()
    assert db.session.get(m.TimeBlock, work.id).end_minute == begins


def test_move_it_for_me(client, demo, set_clock):
    block = work_today(demo)[0]
    begin, end = block.start_minute, block.end_minute
    set_clock(at(begin))
    response = client.post(f"/blocks/{block.id}/later", follow_redirects=True)
    assert "is now" in response.text or "does not fit" in response.text
    assert not [b for b in work_today(demo) if b.status == "planned" and b.start_minute < end]


def test_adding_a_task_updates_the_plan(client, demo):
    student = first(m.UserRolePack, name="Student")
    response = client.post("/manage/tasks/new", data={
        "title": "Print the poster", "user_role_id": student.id, "estimated_minutes": 30,
        "priority": 5, "status": "open", "due_date": "2027-01-06"}, follow_redirects=True)
    assert "Your plan is up to date" in response.text
    assert any(b.title == "Print the poster" for b in latest(demo).blocks)


def test_asks_once_if_a_task_is_finished(client, demo):
    task = first(m.Task, title="Update CV")
    db.session.add(m.TimeBlock(
        plan_version_id=latest(demo).id, user_role_id=task.user_role_id, task_id=task.id,
        title=task.title, kind="work", day=WEEK, start_minute=420, end_minute=480, status="done"))
    for block in latest(demo).blocks:
        if block.task_id == task.id and block.status == "planned":
            db.session.delete(block)
    db.session.commit()
    assert "Is “Update CV” finished?" in client.get("/today").text
    before = task.estimated_minutes
    client.post(f"/tasks/{task.id}/more-time")
    db.session.expire_all()
    assert task.estimated_minutes == before + 60
    assert "Is “Update CV” finished?" not in client.get("/today").text


def test_due_post_can_wait_until_tomorrow(client, demo, set_clock):
    post = min(db.session.scalars(select(m.PlatformPost)), key=lambda p: p.scheduled_at)
    was = post.scheduled_at
    client.post(f"/posts/{post.id}/tomorrow")
    db.session.expire_all()
    assert post.scheduled_at == was + timedelta(days=1)
    client.post(f"/posts/{post.id}/published")
    db.session.expire_all()
    assert post.status == "published"


def test_guide_actions_are_private(client, coach, demo):
    block, post = work_today(demo)[0], first(m.PlatformPost)
    task = first(m.Task)
    for url in (f"/blocks/{block.id}/start", f"/posts/{post.id}/published", f"/tasks/{task.id}/more-time"):
        assert coach.post(url).status_code == 404
