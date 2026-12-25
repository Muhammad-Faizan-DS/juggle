"""Stars, tricks and the streak. All of them are counted from finished work."""
import re
from datetime import datetime, timedelta

from juggle.extensions import db
from juggle.models import AuditLog, RoutineLog, Task, User
from juggle.resources import count_records, get_resource
from juggle.seed import COACH_EMAIL
from juggle.services import autopilot, plan_service, rewards
from juggle.services.clock import local_now, monday_of


def todays_work(user):
    now = local_now(user)
    version, _message = autopilot.follow(user, now)
    return [b for b in plan_service.version_blocks(version, now.date()) if b.kind == "work"]


def test_finished_work_earns_stars_and_undo_takes_them_back(demo, client):
    block = todays_work(demo)[0]
    before = rewards.count_stars(demo)
    client.post(f"/blocks/{block.id}/done")
    client.post(f"/blocks/{block.id}/done")  # a double tap pays once
    assert rewards.count_stars(demo) == before + rewards.CATCH_STARS
    client.post(f"/blocks/{block.id}/planned")
    assert rewards.count_stars(demo) == before


def test_habits_tasks_and_posts_earn_stars_too(demo, client):
    start = rewards.count_stars(demo)
    routine = next(r for role in demo.life_roles for r in role.routines)
    db.session.add(RoutineLog(routine_id=routine.id, logged_on=local_now(demo).date()))
    task = next(t for role in demo.life_roles for t in role.tasks if t.status == "open")
    task.status = "done"
    post = next(p for role in demo.life_roles for item in role.content_items for p in item.posts)
    post.status = "published"
    db.session.commit()
    assert rewards.count_stars(demo) == start + rewards.HABIT_STARS + 2 * rewards.CATCH_STARS


def test_stars_belong_to_one_person(demo, client):
    client.post(f"/blocks/{todays_work(demo)[0].id}/done")
    coach = db.session.scalar(db.select(User).filter_by(email=COACH_EMAIL))
    assert rewards.count_stars(coach) == 0


def test_each_trick_starts_exactly_at_its_stars():
    for number, (needed, _name) in enumerate(rewards.TRICKS, start=1):
        assert rewards.level_for(needed) == number
        assert needed == 0 or rewards.level_for(needed - 1) == number - 1


def test_summary_covers_the_first_and_the_last_trick(demo, monkeypatch):
    today = local_now(demo).date()
    monkeypatch.setattr(rewards, "count_stars", lambda _user: 15)
    assert rewards.summary(demo, today) == {
        "stars": 15, "level": 1, "trick": "First toss", "goal": 30, "share": 0.5, "streak": 0,
    }
    monkeypatch.setattr(rewards, "count_stars", lambda _user: 99999)
    last = rewards.summary(demo, today)
    assert (last["level"], last["goal"], last["share"]) == (len(rewards.TRICKS), None, 1)


def test_week_marks_only_days_with_finished_work(demo, client):
    client.post(f"/blocks/{todays_work(demo)[0].id}/done")
    today = local_now(demo).date()
    week = rewards.week(demo, today)
    assert [day for day, _worked in week] == [monday_of(today) + timedelta(days=i) for i in range(7)]
    assert [day for day, worked in week if worked] == [today]


def test_now_shows_the_next_free_slot_and_the_prize(demo, client):
    blocks = todays_work(demo)
    client.post(f"/blocks/{blocks[0].id}/done")
    page = client.get("/today").text
    assert 'data-caught="1"' in page and page.count(" data-jar") == 1
    assert re.search(r'data-region="score" data-stars="\d+"', page)


def test_finished_day_sums_itself_up(demo, client, set_clock):
    for block in todays_work(demo):
        client.post(f"/blocks/{block.id}/done")
    set_clock(local_now(demo).replace(hour=23, minute=50))
    for role in demo.life_roles:
        for item in role.content_items:
            for post in item.posts:
                post.status = "published"
    for task in db.session.scalars(db.select(Task)):
        task.status = "done"
    db.session.commit()
    page = client.get("/today").text
    assert "All done for today!" in page and "Focus time" in page and "1 day<" in page


def test_me_shows_learned_and_locked_tricks(client):
    page = client.get("/account/").text
    assert page.count('class="known') == 1 and page.count('class="locked') == len(rewards.TRICKS) - 1
    assert 'data-sound="off"' in page


def test_setup_counts_only_my_records(demo, client):
    mine = len(db.session.scalars(get_resource("tasks", demo).query(demo)).all())
    assert mine and count_records(demo)["tasks"] == mine
    coach = db.session.scalar(db.select(User).filter_by(email=COACH_EMAIL))
    assert count_records(coach)["tasks"] == 0
    assert f"<span>Tasks</span><b>{mine}</b>" in client.get("/manage/").text


def test_finishing_from_the_task_list_stays_on_the_list(demo, client):
    task = next(t for role in demo.life_roles for t in role.tasks if t.status == "open")
    answer = client.post(f"/tasks/{task.id}/complete", data={"next": "/manage/tasks"})
    assert answer.location == "/manage/tasks"
    page = client.get("/manage/tasks").text
    assert "is-finished" in page and f'"/tasks/{task.id}/complete"' not in page


def test_posts_show_on_their_day(demo, client):
    page = client.get("/content/", follow_redirects=True).text
    assert page.count('class="stage-day') == 7 and page.count("stage-day today") == 1
    assert 'class="show ' in page


def test_history_uses_the_persons_own_clock(demo, client):
    demo.profile.timezone = "Asia/Karachi"
    db.session.add(AuditLog(
        user_id=demo.id, action="created", subject="task: Late one", created_at=datetime(2027, 1, 3, 21, 30)
    ))
    db.session.commit()
    page = client.get("/account/history").text
    assert "Monday 04 January" in page and "02:30" in page
