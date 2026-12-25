"""Busy time, tired days, low priority and one-off events."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time
from threading import Barrier

import pytest
from sqlalchemy import select

from juggle import models as m
from juggle.extensions import db
from juggle.services import plan_service
from juggle.services.clock import format_minute, monday_of
from juggle.services.guide_service import next_step

NOW = datetime(2027, 1, 4, 12, 0)
TODAY = NOW.date()


def today(user):
    plan = plan_service.get_plan(user, monday_of(TODAY))
    return plan_service.version_blocks(plan_service.current_version(plan), TODAY)


def work_between(user, start, end):
    return [
        b for b in today(user) if b.kind == "work" and b.status == "planned"
        and b.start_minute < end * 60 and start * 60 < b.end_minute
    ]


def busy(user):
    return [(b.start_minute / 60, b.end_minute / 60) for b in today(user) if b.kind == "busy"]


def be_busy(client, start, end):
    client.post("/day-changed", data={"reason": "Dentist", "start_time": start, "end_time": end})


def finish_a_task(client, user):
    task = db.session.scalars(
        select(m.Task).join(m.UserRolePack).where(m.UserRolePack.user_id == user.id, m.Task.status == "open")
    ).first()
    client.post(f"/tasks/{task.id}/complete")


def test_busy_time_survives_every_later_plan(demo, client, set_clock):
    set_clock(NOW)
    be_busy(client, "14:00", "17:00")
    for change in range(3):
        finish_a_task(client, demo)
        assert busy(demo) == [(14, 17)]
        assert not work_between(demo, 14, 17)
    set_clock(datetime(2027, 1, 4, 15, 0))
    page = client.get("/today").text
    assert "You&#39;re busy" in page or "You're busy" in page
    assert "free again" in page


def test_busy_time_is_joined(demo, client, set_clock):
    set_clock(NOW)
    for start, end in (("14:00", "15:00"), ("14:30", "16:00"), ("18:00", "19:00"), ("14:00", "15:00")):
        be_busy(client, start, end)
    assert busy(demo) == [(14, 16), (18, 19)]


def test_work_already_going_stops_for_busy_time(demo, client, set_clock):
    block = next(b for b in today(demo) if b.kind == "work")
    set_clock(datetime(2027, 1, 4, block.start_minute // 60, block.start_minute % 60 + 5))
    client.post(f"/blocks/{block.id}/start")
    be_busy(client, "08:00", "20:00")
    assert not work_between(demo, 8, 20)


def test_free_again_gives_the_time_back(demo, client, set_clock):
    set_clock(NOW)
    be_busy(client, "12:00", "18:00")
    be_busy(client, "19:00", "20:00")
    assert not work_between(demo, 12, 18)
    set_clock(datetime(2027, 1, 4, 13, 0))
    first = next(b.id for b in today(demo) if b.kind == "busy")
    client.post(f"/blocks/{first}/free")
    assert busy(demo) == [(12, 13), (19, 20)] and work_between(demo, 13, 18)
    assert "already over" in client.post(f"/blocks/{first}/free", follow_redirects=True).text
    later = [b.id for b in today(demo) if b.kind == "busy"][1]
    client.post(f"/blocks/{later}/free")
    assert busy(demo) == [(12, 13)]


def test_nobody_else_can_end_your_busy_time(demo, coach, client, set_clock):
    set_clock(NOW)
    be_busy(client, "14:00", "15:00")
    block = next(b.id for b in today(demo) if b.kind == "busy")
    coach.post(f"/blocks/{block}/free")
    assert busy(demo) == [(14, 15)]


def test_work_moved_away_does_not_come_back_to_the_same_time(demo, client, set_clock):
    block = next(b for b in today(demo) if b.kind == "work")
    start, end = block.start_minute, block.end_minute
    set_clock(datetime(2027, 1, 4, start // 60, start % 60))
    client.post(f"/blocks/{block.id}/later")
    finish_a_task(client, demo)
    assert not work_between(demo, start / 60, end / 60)


def test_a_tired_day_gets_less_work_and_keeps_what_is_due(demo, client, set_clock):
    set_clock(datetime(2027, 1, 4, 7, 0))
    client.post("/day-changed", data={"reason": "Start"})
    def minutes():
        return sum(b.minutes for b in work_between(demo, 0, 24))
    normal = minutes()
    assert normal > 120
    page = client.post("/check-in", data={"energy": "1"}, follow_redirects=True).text
    assert minutes() <= 120 and "of work off today" in page
    client.post("/day-changed", data={"reason": "Shuffle"})
    assert minutes() <= 120
    role = demo.life_roles[0]
    db.session.add(m.Task(user_role_id=role.id, title="Due today", estimated_minutes=180, due_date=TODAY))
    db.session.commit()
    client.post("/day-changed", data={"reason": "Shuffle"})
    assert sum(b.minutes for b in work_between(demo, 0, 24) if b.title == "Due today") == 180
    client.post("/check-in", data={"energy": "4"})
    assert minutes() > 180


@pytest.mark.parametrize("energy, versions", [("3", 0), ("2", 1)])
def test_only_a_tired_day_changes_the_plan(demo, client, energy, versions):
    before = plan_service.current_version(plan_service.get_plan(demo, TODAY)).number
    client.post("/check-in", data={"energy": energy})
    client.post("/check-in", data={"energy": energy})
    assert plan_service.current_version(plan_service.get_plan(demo, TODAY)).number == before + versions


@pytest.mark.parametrize("minutes", [30, 600])
def test_low_priority_work_waits_for_suggestions(demo, client, minutes):
    """The lowest task must not take time that a suggested activity had, however long it is."""
    def exercise():
        plan = plan_service.get_plan(demo, TODAY)
        blocks = plan_service.version_blocks(plan_service.current_version(plan))
        return sum(b.minutes for b in blocks if b.title == "Exercise")
    client.post("/day-changed", data={"reason": "Start"})
    before = exercise()
    assert before
    role = next(r for r in demo.life_roles if r.name == "Personal")
    db.session.add(m.Task(user_role_id=role.id, title="Sort photos", estimated_minutes=minutes, priority=1))
    db.session.commit()
    client.post("/day-changed", data={"reason": "New task"})
    assert exercise() == before


def test_one_off_events(demo, client):
    role = demo.life_roles[0]
    event = {"title": "Wedding", "user_role_id": role.id, "weekday": "5", "start_time": "10:00",
             "end_time": "12:00", "starts_on": "2027-01-09", "ends_on": "2027-01-09"}
    wrong = client.post("/manage/commitments/new", data=event | {"weekday": "2"})
    assert "There is no Wednesday between these dates." in wrong.text
    client.post("/manage/commitments/new", data=event)
    assert "Sat 09 Jan 2027, once" in client.get("/manage/commitments").text
    item = db.session.scalar(select(m.FixedCommitment).filter_by(title="Wedding"))
    assert item.occurs_on(datetime(2027, 1, 9).date()) and not item.occurs_on(datetime(2027, 1, 16).date())


def test_the_guide_puts_busy_first():
    busy_now = m.TimeBlock(kind="busy", title="Busy", status="planned", start_minute=700, end_minute=800)
    assert next_step(NOW, object(), [busy_now], unsure=m.Task(title="Essay")).kind == "busy"


def running(user):
    return next(b for b in today(user) if b.started_at and b.status == "planned")


def start_work(client, user, set_clock):
    """Start the first work of an otherwise empty day at its own time and return it."""
    block = next(b for b in today(user) if b.kind == "work")
    for other in today(user):
        if other.id != block.id:
            db.session.delete(other)
    db.session.commit()
    set_clock(NOW.replace(hour=block.start_minute // 60, minute=block.start_minute % 60))
    client.post(f"/blocks/{block.id}/start")
    return block


def test_starting_work_ends_busy_time(demo, client, set_clock):
    set_clock(NOW)
    be_busy(client, "12:00", "14:00")
    set_clock(NOW.replace(hour=13))
    work = work_between(demo, 14, 24)[0]
    client.post(f"/blocks/{work.id}/start")
    assert busy(demo) == [(12, 13)] and running(demo).start_minute == 13 * 60


def test_more_time_moves_the_next_work(demo, client, set_clock):
    block = start_work(client, demo, set_clock)
    end = block.end_minute
    db.session.add(m.TimeBlock(
        plan_version_id=block.plan_version_id, user_role_id=block.user_role_id, title="Right after",
        kind="work", day=TODAY, start_minute=end, end_minute=end + 30))
    db.session.commit()
    client.post(f"/blocks/{block.id}/extend")
    now_on = running(demo)
    assert now_on.end_minute == end + 10
    assert work_between(demo, end / 60, (end + 10) / 60) == [now_on]


def test_more_time_after_the_next_work_should_have_begun(demo, client, set_clock):
    block = start_work(client, demo, set_clock)
    end = block.end_minute
    waiting = m.TimeBlock(
        plan_version_id=block.plan_version_id, user_role_id=block.user_role_id, title="Right after",
        kind="work", day=TODAY, start_minute=end, end_minute=end + 60)
    db.session.add(waiting)
    db.session.commit()
    set_clock(NOW.replace(hour=(end + 8) // 60, minute=(end + 8) % 60))
    client.post(f"/blocks/{waiting.id}/start")
    assert running(demo).title == block.title
    client.post(f"/blocks/{block.id}/extend")
    assert running(demo).end_minute == end + 18
    assert work_between(demo, end / 60, (end + 18) / 60) == [running(demo)]


def test_more_time_stops_at_a_class(demo, client, set_clock):
    block = start_work(client, demo, set_clock)
    end = block.end_minute
    db.session.add(m.TimeBlock(
        plan_version_id=block.plan_version_id, title="Seminar", kind="fixed", day=TODAY,
        start_minute=end + 4, end_minute=end + 60))
    db.session.commit()
    client.post(f"/blocks/{block.id}/extend")
    assert running(demo).end_minute == end + 4
    page = client.post(f"/blocks/{block.id}/extend", follow_redirects=True).text
    assert "Seminar starts at" in page and running(demo).end_minute == end + 4


def test_a_forgotten_timer_does_not_count_the_gap(demo, client, set_clock):
    block = start_work(client, demo, set_clock)
    minutes = block.minutes
    set_clock(NOW.replace(hour=21))
    client.post(f"/blocks/{block.id}/extend")
    set_clock(NOW.replace(hour=21, minute=10))
    client.post(f"/blocks/{running(demo).id}/done")
    assert db.session.scalars(select(m.TimeEntry.minutes)).all() == [minutes + 10]


def test_a_tired_day_is_not_filled_because_something_big_is_late(demo, client, set_clock):
    set_clock(NOW.replace(hour=7))
    role = demo.life_roles[0]
    db.session.add(m.Task(user_role_id=role.id, title="Late", estimated_minutes=900, due_date=datetime(2027, 1, 2).date()))
    db.session.commit()
    client.post("/check-in", data={"energy": "1"})
    assert sum(b.minutes for b in work_between(demo, 0, 24) if b.title != "Late") <= 120


def overlaps(user):
    blocks = [b for b in today(user) if b.status != "missed"]
    return [(a.title, b.title) for a, b in zip(blocks, blocks[1:]) if b.start_minute < a.end_minute]


def test_finishing_early_gives_the_later_time_back(demo, client, set_clock):
    set_clock(NOW)
    work = work_between(demo, 13, 24)[-1]
    minutes, title = work.minutes, work.title
    client.post(f"/blocks/{work.id}/done")
    finished = next(b for b in today(demo) if b.status == "done")
    assert finished.title == title and finished.end_minute <= 12 * 60
    assert finished.minutes == minutes and not overlaps(demo)
    client.post(f"/blocks/{work.id}/done")
    assert db.session.scalars(select(m.TimeEntry.minutes)).all() == [minutes]


def test_finishing_early_counts_all_the_time_even_without_room_to_show_it(demo, client, set_clock):
    work = work_between(demo, 9, 24)[-1]
    minutes = work.minutes
    set_clock(NOW.replace(hour=0, minute=10))
    client.post(f"/blocks/{work.id}/done")
    finished = next(b for b in today(demo) if b.status == "done")
    assert (finished.start_minute, finished.end_minute) == (0, 10)
    assert db.session.scalars(select(m.TimeEntry.minutes)).all() == [minutes]


def test_starting_clears_work_that_was_finished_ahead(demo, client, set_clock):
    """Plans saved before this rule can still hold finished work at a later time."""
    set_clock(NOW)
    ahead, other = work_between(demo, 13, 24)[:2]
    title = other.title
    ahead.status, ahead.start_minute, ahead.end_minute = "done", 12 * 60 + 10, 12 * 60 + 40
    db.session.commit()
    client.post(f"/blocks/{other.id}/start")
    assert running(demo).title == title and not overlaps(demo)


def test_starting_something_else_moves_what_was_planned_now(demo, client, set_clock):
    current, other = [b for b in today(demo) if b.kind == "work"][:2]
    set_clock(NOW.replace(hour=current.start_minute // 60, minute=current.start_minute % 60))
    title = other.title
    client.post(f"/blocks/{other.id}/start")
    assert running(demo).title == title and not overlaps(demo)


def test_a_new_habit_moves_work_that_was_not_started(demo, client, set_clock):
    set_clock(NOW)
    block = work_between(demo, 13, 24)[0]
    begun = block.start_minute + 5
    set_clock(NOW.replace(hour=begun // 60, minute=begun % 60))
    db.session.add(m.Routine(
        user_role_id=demo.life_roles[0].id, name="Walk", steps=[m.RoutineStep(title="Walk", minutes=20, position=1)],
        start_time=time((begun + 10) // 60, (begun + 10) % 60)))
    db.session.commit()
    client.post("/day-changed", data={"reason": "New habit"})
    assert "Walk" in [b.title for b in today(demo)] and not overlaps(demo)


def test_done_in_many_tabs_counts_once(app, demo, login, set_clock):
    set_clock(NOW)
    address = f"/blocks/{work_between(demo, 13, 24)[0].id}/done"
    db.session.rollback()
    tabs = [login(demo.email) for _ in range(6)]
    db.session.rollback()
    ready = Barrier(len(tabs))

    def press(tab):
        ready.wait()
        return tab.post(address).status_code

    with ThreadPoolExecutor(len(tabs)) as pool:
        assert list(pool.map(press, tabs)) == [302] * len(tabs)
    assert len(db.session.scalars(select(m.TimeEntry.id)).all()) == 1


def test_running_work_goes_on_until_busy_time_begins(demo, client, set_clock):
    block = start_work(client, demo, set_clock)
    middle = block.start_minute + 10
    be_busy(client, format_minute(middle), format_minute(middle + 30))
    assert running(demo).end_minute == middle and not overlaps(demo)
