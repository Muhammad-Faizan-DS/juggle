"""The engine is plain Python, so these tests need no database."""
from datetime import date, timedelta

import pytest

from juggle.services import planner
from juggle.services.planner import RoleRequest, WorkItem

MONDAY = date(2027, 1, 4)


def make_week(windows=((540, 1020),), busy=(), buffer_percent=0, max_minutes=None):
    return [
        planner.make_day(MONDAY + timedelta(days=i), list(windows), list(busy), buffer_percent, max_minutes)
        for i in range(7)
    ]


def schedule(items, requests, days=None, **options):
    options = {"block_minutes": 60, "peak_energy": "morning"} | options
    return planner.build_schedule(days or make_week(), items, requests, **options)


def total(result, role_id):
    return sum(s.end - s.start for s in result.sessions if s.item.role_id == role_id)


def test_subtract_splits_gaps():
    assert planner.subtract([(0, 100)], [(20, 30), (90, 120)]) == [(0, 20), (30, 90)]


def test_buffer_and_daily_limit():
    assert planner.make_day(MONDAY, [(540, 1140)], [], 20).limit == 480
    assert planner.make_day(MONDAY, [(540, 1140)], [], 20, 120).limit == 120


@pytest.mark.parametrize("minutes,block", [(130, 60), (20, 60), (61, 60), (600, 45), (5, 90)])
def test_split_sessions_adds_up(minutes, block):
    parts = planner.split_sessions(minutes, block)
    assert sum(parts) == planner.round_up(minutes)
    assert max(parts) <= block


def test_share_out_respects_priority_requests_and_capacity():
    requests = [RoleRequest(1, 600, 5), RoleRequest(2, 600, 1), RoleRequest(3, 30, 3)]
    shares = planner.share_out(600, requests)
    assert sum(shares.values()) == 600
    assert shares[1] > shares[2] and shares[3] == 30


def test_focus_role_gets_more():
    requests = [RoleRequest(1, 600, 3), RoleRequest(2, 600, 3)]
    shares = planner.share_out(600, requests, focus_role_id=2)
    assert shares[2] > shares[1]


def test_sessions_never_overlap_or_hit_busy_time():
    days = make_week(busy=[(600, 720)])
    result = schedule([WorkItem(1, "A", 900), WorkItem(2, "B", 600)],
                      [RoleRequest(1, 900, 3), RoleRequest(2, 600, 3)], days)
    assert total(result, 1) == 900 and total(result, 2) == 600
    for day in {s.day for s in result.sessions}:
        today = [s for s in result.sessions if s.day == day]
        assert all(a.end <= b.start for a, b in zip(today, today[1:]))
        assert all(s.end <= 600 or s.start >= 720 for s in today)


def test_deadline_work_wins_and_finishes_in_time():
    due = MONDAY + timedelta(days=1)
    days = make_week(windows=((540, 720),))
    result = schedule([WorkItem(2, "Other", 5000), WorkItem(1, "Essay", 180, deadline=due)],
                      [RoleRequest(1, 0, 1), RoleRequest(2, 5000, 5)], days)
    essay = [s for s in result.sessions if s.item.title == "Essay"]
    assert sum(s.end - s.start for s in essay) == 180
    assert all(s.day <= due for s in essay)


def test_dependency_runs_first_and_inherits_deadline():
    due = MONDAY + timedelta(days=2)
    first = WorkItem(1, "Research", 120, task_id=1)
    second = WorkItem(1, "Write", 60, task_id=2, depends_on=(1,), deadline=due)
    result = schedule([second, first], [RoleRequest(1, 180, 3)])
    research_end = max((s.day, s.end) for s in result.sessions if s.item is first)
    write_start = min((s.day, s.start) for s in result.sessions if s.item is second)
    assert research_end <= write_start


def test_blocked_task_waits_for_unfinished_dependency():
    first = WorkItem(1, "Huge", 9000, task_id=1)
    second = WorkItem(1, "After", 60, task_id=2, depends_on=(1,))
    result = schedule([first, second], [RoleRequest(1, 9060, 3)])
    assert "After" not in {s.item.title for s in result.sessions}


def test_overload_is_reported_and_stays_within_capacity():
    result = schedule([WorkItem(1, "Too much", 9000)], [RoleRequest(1, 9000, 3)])
    placed = total(result, 1)
    assert placed <= result.capacity == 7 * 480
    assert result.unplaced[0][1] == 9000 - placed


def test_peak_energy_is_preferred():
    result = schedule([WorkItem(1, "Deep", 60)], [RoleRequest(1, 60, 3)], peak_energy="afternoon")
    assert result.sessions[0].start >= 720


def test_no_free_time_does_not_crash():
    result = schedule([WorkItem(1, "A", 60)], [RoleRequest(1, 60, 3)], make_week(windows=()))
    assert result.sessions == []
