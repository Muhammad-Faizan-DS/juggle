"""The planning engine: plain Python, no database, no AI.

1. Work out how much free time each day really has.
2. Add up what every role wants. If it is too much, share the time out fairly:
   deadlines first, then by role priority (the focus role counts triple).
3. Place the work into free gaps, before deadlines and in dependency order.
"""
from dataclasses import dataclass, field
from datetime import date

DAY_END = 24 * 60
STEP = 5  # everything is rounded to 5 minutes
MIN_SESSION = 20
BREAK_MINUTES = 10
FOCUS_MULTIPLIER = 3
PEAK_HOURS = {"morning": (0, 720), "afternoon": (720, 1020), "evening": (1020, DAY_END)}


@dataclass
class DayPlan:
    """One day's free gaps as (start, end) minutes, and its work limit.

    On a tired day `easy` is the most work it gets, apart from what is due.
    """

    day: date
    free: list
    limit: int
    used: int = 0
    titles: list = field(default_factory=list)
    easy: int | None = None


@dataclass
class WorkItem:
    role_id: int
    title: str
    minutes: int
    deadline: date | None = None
    task_id: int | None = None
    content_item_id: int | None = None
    depends_on: tuple = ()
    can_wait: bool = False  # placed last, and the first to go when time is short
    allotted: int = 0


@dataclass
class RoleRequest:
    role_id: int
    minutes: int
    priority: int


@dataclass
class Session:
    item: WorkItem
    day: date
    start: int
    end: int


@dataclass
class Result:
    capacity: int
    sessions: list
    unplaced: list


def is_due(item, day):
    return item.deadline is not None and item.deadline <= day


def round_up(minutes):
    return -(-minutes // STEP) * STEP


def subtract(gaps, busy):
    """Remove busy (start, end) ranges from free gaps."""
    for busy_start, busy_end in busy:
        remaining = []
        for start, end in gaps:
            if busy_end <= start or busy_start >= end:
                remaining.append((start, end))
                continue
            if start < busy_start:
                remaining.append((start, busy_start))
            if busy_end < end:
                remaining.append((busy_end, end))
        gaps = remaining
    return sorted(gaps)


def make_day(day, windows, busy, buffer_percent, max_minutes=None):
    """Build a DayPlan, keeping back a buffer so the day is not packed solid."""
    aligned = [
        (round_up(start), end // STEP * STEP) for start, end in subtract(windows, busy)
    ]
    gaps = [(start, end) for start, end in aligned if end - start >= MIN_SESSION]
    total = sum(end - start for start, end in gaps)
    limit = total * (100 - buffer_percent) // 100
    if max_minutes is not None:
        limit = min(limit, max_minutes)
    return DayPlan(day, gaps, limit // STEP * STEP)


def share_out(capacity, requests, focus_role_id=None):
    """Split capacity between roles by weight, never giving more than was asked."""
    shares = {request.role_id: 0 for request in requests}
    waiting = [request for request in requests if request.minutes > 0]
    remaining = capacity
    while waiting and remaining >= STEP:
        weights = {
            r.role_id: r.priority * (FOCUS_MULTIPLIER if r.role_id == focus_role_id else 1)
            for r in waiting
        }
        total_weight = sum(weights.values())
        pool = remaining
        for request in sorted(waiting, key=lambda r: -weights[r.role_id]):
            fair = max(STEP, pool * weights[request.role_id] // total_weight // STEP * STEP)
            given = min(fair, request.minutes - shares[request.role_id], remaining)
            shares[request.role_id] += given
            remaining -= given
        waiting = [r for r in waiting if shares[r.role_id] < r.minutes]
    return shares


def inherit_deadlines(items):
    """If B is due Friday and needs A, then A is due by Friday too."""
    by_task = {item.task_id: item for item in items if item.task_id}
    for _ in items:
        changed = False
        for item in items:
            for task_id in item.depends_on:
                needed = by_task.get(task_id)
                if needed and item.deadline and (
                    needed.deadline is None or needed.deadline > item.deadline
                ):
                    needed.deadline = item.deadline
                    changed = True
        if not changed:
            return


def dependency_order(items):
    """Keep the given order, but move anything an item needs in front of it."""
    by_task = {item.task_id: item for item in items if item.task_id}
    ordered, visited = [], set()

    def visit(item):
        if id(item) in visited:
            return
        visited.add(id(item))
        for task_id in item.depends_on:
            if task_id in by_task:
                visit(by_task[task_id])
        ordered.append(item)

    for item in items:
        visit(item)
    return ordered


def split_sessions(minutes, block_minutes):
    """Split work into similar-sized sessions: 130 minutes becomes 45 + 45 + 40."""
    units = round_up(minutes) // STEP
    count = -(-units // (block_minutes // STEP))
    base, extra = divmod(units, count)
    return [(base + (index < extra)) * STEP for index in range(count)]


def allot(items, requests, capacity, week_end, focus_role_id):
    """Decide how many minutes each item gets this week."""
    urgent = [item for item in items if is_due(item, week_end)]
    urgent.sort(key=lambda item: item.deadline)
    urgent_by_role = {}
    remaining = capacity
    for item in dependency_order(urgent):
        item.allotted = min(item.minutes, remaining)
        remaining -= item.allotted
        urgent_by_role[item.role_id] = urgent_by_role.get(item.role_id, 0) + item.minutes

    leftovers = [
        RoleRequest(r.role_id, max(0, r.minutes - urgent_by_role.get(r.role_id, 0)), r.priority)
        for r in requests
    ]
    shares = share_out(remaining, leftovers, focus_role_id)
    urgent_ids = {id(item) for item in urgent}
    for item in dependency_order(items):
        if id(item) in urgent_ids:
            continue
        share = shares.get(item.role_id, 0)
        if share < min(MIN_SESSION, item.minutes):
            continue  # too small a slice to be useful
        item.allotted = min(item.minutes, share)
        shares[item.role_id] -= item.allotted


def find_gap(day, minutes, earliest, peak):
    """Earliest gap that fits, preferring the hours with the most energy."""
    options = [
        max(start, earliest)
        for start, end in day.free
        if end - max(start, earliest) >= minutes
    ]
    for start, end in day.free:
        peak_start = max(start, earliest, peak[0])
        if peak_start < peak[1] and end - peak_start >= minutes:
            return peak_start
    return min(options, default=None)


def place(days, item, minutes, not_before, peak):
    """Put one session on the best day, or return None if nothing fits."""
    first_day, first_minute = not_before
    candidates = [
        day
        for day in days
        if day.day >= first_day
        and day.limit - day.used >= minutes
        and (day.easy is None or day.easy >= minutes or is_due(item, day.day))
        and (item.deadline is None or item.deadline < days[0].day or day.day <= item.deadline)
    ]
    # Avoid the deadline day itself, repeats on one day, and already busy days.
    candidates.sort(
        key=lambda day: (
            day.day == item.deadline,
            day.titles.count((item.role_id, item.title)),
            day.used / day.limit,
            day.day,
        )
    )
    for day in candidates:
        earliest = first_minute if day.day == first_day else 0
        start = find_gap(day, minutes, earliest, peak)
        if start is None:
            continue
        end = start + minutes
        day.free = subtract(day.free, [(start - BREAK_MINUTES, end + BREAK_MINUTES)])
        day.used += minutes
        if day.easy is not None:
            day.easy -= minutes
        day.titles.append((item.role_id, item.title))
        return Session(item, day.day, start, end)
    return None


def build_schedule(days, items, requests, *, block_minutes, peak_energy, focus_role_id=None):
    """Main entry point: returns the sessions placed and whatever did not fit."""
    capacity = sum(day.limit for day in days)
    if not days:
        return Result(0, [], [(item, item.minutes) for item in items])
    for item in items:
        item.minutes = round_up(item.minutes)
    inherit_deadlines(items)
    week_end = days[-1].day
    items = sorted(items, key=lambda item: (
        item.can_wait and not is_due(item, week_end), item.deadline or date.max
    ))
    allot(items, requests, capacity, week_end, focus_role_id)

    peak = PEAK_HOURS[peak_energy]
    known_tasks = {item.task_id for item in items if item.task_id}
    finished_at = {}
    sessions, unplaced = [], []
    for item in dependency_order(items):
        needs = [task_id for task_id in item.depends_on if task_id in known_tasks]
        if any(task_id not in finished_at for task_id in needs):
            unplaced.append((item, item.minutes))
            continue
        ready = max((finished_at[task_id] for task_id in needs), default=(days[0].day, 0))
        placed = 0
        if item.allotted:
            queue = split_sessions(item.allotted, block_minutes)
            while queue:
                size = queue.pop(0)
                session = place(days, item, size, ready, peak)
                if session:
                    sessions.append(session)
                    placed += size
                elif size >= MIN_SESSION * 2:
                    half = round_up(size // 2)
                    queue[:0] = [half, size - half]
        if placed >= item.minutes and item.task_id:
            own = [(s.day, s.end) for s in sessions if s.item is item]
            finished_at[item.task_id] = max(own, default=ready)
        if placed < item.minutes:
            unplaced.append((item, item.minutes - placed))
    sessions.sort(key=lambda s: (s.day, s.start))
    return Result(capacity, sessions, unplaced)
