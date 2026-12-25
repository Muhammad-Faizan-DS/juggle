"""Connects the database to the planning engine."""
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import (
    AvailabilityWindow,
    CheckIn,
    ContentItem,
    FixedCommitment,
    Notification,
    PackTemplate,
    Plan,
    PlanAdjustment,
    PlanningRule,
    PlanVersion,
    Routine,
    Task,
    TemplateItem,
    TimeBlock,
    TimeEntry,
    UserRolePack,
)
from . import planner
from .activity import notify, record, take_turn
from .clock import local_now, monday_of, to_minutes

KEEP_FOCUS = object()
WEAK_COMPLETION = 0.6
LOW_ENERGY = 2
TIRED_DAY_MINUTES = 120  # the most work a tired day asks for, unless more is due
LOW_PRIORITY = 2


def active_roles(user):
    return db.session.scalars(
        select(UserRolePack)
        .where(UserRolePack.user_id == user.id, UserRolePack.is_active)
        .order_by(UserRolePack.priority.desc(), UserRolePack.name)
    ).all()


def get_plan(user, week_start):
    return db.session.scalar(
        select(Plan).where(Plan.user_id == user.id, Plan.week_start == week_start)
    )


def current_version(plan):
    """The newest version, which is the one in use."""
    if plan is None:
        return None
    return db.session.scalar(
        select(PlanVersion)
        .where(PlanVersion.plan_id == plan.id)
        .order_by(PlanVersion.number.desc())
        .limit(1)
    )


def is_tired(user, day):
    energy = db.session.scalar(
        select(CheckIn.energy).where(CheckIn.user_id == user.id, CheckIn.checked_on == day)
    )
    return energy is not None and energy <= LOW_ENERGY


def version_blocks(version, day=None):
    if version is None:
        return []
    query = (
        select(TimeBlock)
        .options(joinedload(TimeBlock.user_role).joinedload(UserRolePack.pack))
        .where(TimeBlock.plan_version_id == version.id)
        .order_by(TimeBlock.day, TimeBlock.start_minute)
    )
    if day:
        query = query.where(TimeBlock.day == day)
    return db.session.scalars(query).all()


class WeekBuilder:
    """Gathers one user's week, runs the engine and saves a new version."""

    def __init__(self, user, plan, previous, unavailable=(), busy=()):
        self.user = user
        self.plan = plan
        self.profile = user.profile
        self.now = local_now(user)
        self.today = self.now.date()
        self.now_minute = to_minutes(self.now)
        self.week = [plan.week_start + timedelta(days=i) for i in range(7)]
        self.roles = active_roles(user)
        self.role_ids = [role.id for role in self.roles]
        self.unavailable = list(unavailable)
        self.warnings = []
        self.kept = [b for b in version_blocks(previous) if self.is_kept(b)]
        for day, start, end in busy:
            self.add_busy(day, start, end)
        self.done_counts = Counter(
            (b.user_role_id, b.task_id, b.title) for b in self.kept if b.status == "done"
        )
        self.rules = db.session.scalars(
            select(PlanningRule).where(PlanningRule.user_id == user.id, PlanningRule.is_active)
        ).all()

    # --- What is already fixed -------------------------------------------------

    def is_kept(self, block):
        """Finished work, work in progress, busy time and the past stay where they are.

        So does moved work, or the next plan would put something back in the same spot.
        """
        started = (block.day, block.start_minute) < (self.today, self.now_minute)
        settled = block.status in ("done", "missed") or block.kind == "busy"
        return settled or bool(block.started_at) or started

    def gives_way(self, block, fixed):
        """Work whose time has begun but nobody started moves when something fixed now needs the spot."""
        waiting = block.kind == "work" and block.status == "planned" and block.started_at is None
        return waiting and block.day == self.today and any(
            other.day == block.day and other.end_minute > self.now_minute
            and other.start_minute < block.end_minute and block.start_minute < other.end_minute
            for other in fixed
        )

    def add_busy(self, day, start, end):
        """Keep busy time as a block, joined with busy time it touches."""
        for block in [b for b in self.kept if b.kind == "busy" and b.day == day]:
            if block.start_minute <= end and start <= block.end_minute:
                start, end = min(start, block.start_minute), max(end, block.end_minute)
                self.kept.remove(block)
        self.kept.append(TimeBlock(
            title="Busy", kind="busy", day=day, start_minute=start, end_minute=end, status="planned",
        ))

    def for_roles(self, model, *conditions):
        query = select(model).where(model.user_role_id.in_(self.role_ids), *conditions)
        return db.session.scalars(query).all()

    def fixed_blocks(self):
        """Commitments and routines for the week, as unsaved blocks."""
        blocks = []
        commitments = self.for_roles(FixedCommitment)
        routines = self.for_roles(Routine, Routine.is_active)
        for day in self.week:
            for item in commitments:
                if item.occurs_on(day):
                    start, end = to_minutes(item.start_time), to_minutes(item.end_time)
                    blocks.append(self.new_block(item, item.title, "fixed", day, start, end))
            for item in routines:
                if item.occurs_on(day) and item.total_minutes:
                    start = to_minutes(item.start_time)
                    end = min(planner.DAY_END, start + item.total_minutes)
                    blocks.append(self.new_block(item, item.name, "routine", day, start, end))
        return blocks

    @staticmethod
    def new_block(item, title, kind, day, start, end):
        return TimeBlock(
            user_role_id=item.user_role_id, title=title, kind=kind, day=day,
            start_minute=start, end_minute=end, status="planned",
        )

    def warn_about_overlaps(self, blocks):
        seen = set()
        for i, first in enumerate(blocks):
            for second in blocks[i + 1:]:
                overlap = (
                    first.day == second.day
                    and first.start_minute < second.end_minute
                    and second.start_minute < first.end_minute
                )
                pair = frozenset((first.title, second.title))
                if overlap and pair not in seen:
                    seen.add(pair)
                    self.warnings.append(
                        f"{first.title} and {second.title} overlap on {first.day:%A}."
                    )

    # --- Free time -------------------------------------------------------------

    def rule_values(self, kind):
        return [int(rule.value) for rule in self.rules if rule.kind == kind]

    def windows_by_weekday(self):
        wake, sleep = to_minutes(self.profile.wake_time), to_minutes(self.profile.sleep_time)
        default = [(wake, sleep if sleep > wake else planner.DAY_END)]
        custom = defaultdict(list)
        for window in db.session.scalars(
            select(AvailabilityWindow).where(AvailabilityWindow.user_id == self.user.id)
        ):
            custom[window.weekday].append(
                (to_minutes(window.start_time), to_minutes(window.end_time))
            )
        return {weekday: custom.get(weekday, default) for weekday in range(7)}

    def free_days(self, fixed, items):
        windows = self.windows_by_weekday()
        rest_days = self.rule_values("rest_day")
        stop_hours = self.rule_values("no_work_after")
        max_hours = self.rule_values("max_daily_hours")
        days = []
        for day in self.week:
            if day < self.today:
                continue
            busy = [
                (b.start_minute, b.end_minute) for b in [*fixed, *self.kept] if b.day == day
            ]
            busy += [(start, end) for lost, start, end in self.unavailable if lost == day]
            if day == self.today:
                busy.append((0, self.now_minute))
            if stop_hours:
                busy.append((min(stop_hours) * 60, planner.DAY_END))
            limits = [hours * 60 for hours in max_hours]
            tired = day == self.today and is_tired(self.user, day)
            if tired:
                due = sum(item.minutes for item in items if planner.is_due(item, day))
                limits.append(max(TIRED_DAY_MINUTES, due))
            limit, easy = None, None
            if limits:
                worked = sum(
                    b.minutes for b in self.kept
                    if b.day == day and b.kind == "work" and b.status != "missed"
                )
                limit = max(0, min(limits) - worked)
                easy = max(0, TIRED_DAY_MINUTES - worked) if tired else None
            day_windows = [] if day.weekday() in rest_days else merge(windows[day.weekday()])
            free = planner.make_day(day, day_windows, busy, self.profile.buffer_percent, limit)
            free.easy = easy
            days.append(free)
        return days

    # --- Work to do ------------------------------------------------------------

    def minutes_logged(self, column):
        rows = db.session.execute(
            select(column, func.sum(TimeEntry.minutes))
            .where(TimeEntry.user_role_id.in_(self.role_ids), column.is_not(None))
            .group_by(column)
        )
        return Counter(dict(rows.all()))

    def minutes_booked_earlier(self, column):
        """Planned work in earlier weeks, so next week does not repeat it."""
        latest = (
            select(func.max(PlanVersion.id))
            .join(Plan)
            .where(
                Plan.user_id == self.user.id,
                Plan.week_start < self.plan.week_start,
                Plan.week_start >= monday_of(self.today),
            )
            .group_by(PlanVersion.plan_id)
        )
        rows = db.session.execute(
            select(column, func.sum(TimeBlock.end_minute - TimeBlock.start_minute))
            .where(
                TimeBlock.plan_version_id.in_(latest),
                TimeBlock.status == "planned",
                TimeBlock.day >= self.today,
                column.is_not(None),
            )
            .group_by(column)
        )
        return Counter(dict(rows.all()))

    def task_items(self):
        used = self.minutes_logged(TimeEntry.task_id)
        used.update(self.minutes_booked_earlier(TimeBlock.task_id))
        logged = self.minutes_logged(TimeEntry.task_id)
        tasks = self.for_roles(Task, Task.status == "open")
        items = []
        for task in sorted(tasks, key=lambda t: -t.priority):
            if task.recurrence:
                items += self.recurring_items(task)
                continue
            remaining = task.estimated_minutes - used[task.id]
            if remaining > 0:
                items.append(
                    planner.WorkItem(
                        task.user_role_id, task.title, remaining, task.due_date, task.id,
                        depends_on=tuple(d.depends_on_id for d in task.dependencies),
                        can_wait=task.priority <= LOW_PRIORITY,
                    )
                )
            elif logged[task.id] >= task.estimated_minutes:
                self.warnings.append(
                    f"'{task.title}' has used all its estimated time. Mark it done or raise the estimate."
                )
        return items

    def recurring_items(self, task):
        rule = task.recurrence
        if rule.until and rule.until < self.week[0]:
            return []
        done = self.done_counts[(task.user_role_id, task.id, task.title)]
        return [
            planner.WorkItem(
                task.user_role_id, task.title, rule.minutes, task_id=task.id,
                can_wait=task.priority <= LOW_PRIORITY,
            )
            for _ in range(rule.times_per_week - done)
        ]

    def content_items(self):
        used = self.minutes_logged(TimeEntry.content_item_id)
        used.update(self.minutes_booked_earlier(TimeBlock.content_item_id))
        items = []
        for content in self.for_roles(ContentItem, ContentItem.stage == "draft"):
            remaining = content.production_minutes - used[content.id]
            if remaining > 0:
                items.append(
                    planner.WorkItem(
                        content.user_role_id, f"Create: {content.title}", remaining,
                        content.due_date, content_item_id=content.id,
                    )
                )
        return items

    def filler_items(self, role, missing_minutes, waiting_minutes):
        """Suggested activities from the role's pack, up to its weekly hours.

        Low priority work waits behind them, so it only takes from the unnamed focus time.
        """
        suggestions = []
        if role.pack_id:
            suggestions = db.session.scalars(
                select(TemplateItem)
                .join(PackTemplate, PackTemplate.template_id == TemplateItem.template_id)
                .where(PackTemplate.pack_id == role.pack_id)
                .order_by(TemplateItem.id)
            ).all()
        items = []
        for suggestion in suggestions:
            done = self.done_counts[(role.id, None, suggestion.title)]
            for _ in range(suggestion.times_per_week - done):
                if missing_minutes < suggestion.minutes:
                    break
                items.append(planner.WorkItem(role.id, suggestion.title, suggestion.minutes))
                missing_minutes -= suggestion.minutes
        focus_minutes = missing_minutes - waiting_minutes
        if focus_minutes >= planner.MIN_SESSION:
            items.append(planner.WorkItem(
                role.id, f"{role.name}: focus time", focus_minutes, can_wait=True
            ))
        return items

    def weekly_request(self, role, fixed_minutes, done_minutes):
        """Hours still wanted this week, after done work and any weekly limit."""
        # A plan first made on Friday asks for three days of work, not a whole week.
        days = (self.week[-1] - self.plan.starts_on).days + 1
        wanted = role.weekly_hours * 60 * days // 7
        if role.weekly_limit_hours is not None:
            allowed = max(0, role.weekly_limit_hours * 60 - fixed_minutes)
            if fixed_minutes > role.weekly_limit_hours * 60:
                self.warnings.append(
                    f"{role.name}: fixed commitments alone pass your "
                    f"{role.weekly_limit_hours}h weekly limit."
                )
            elif wanted > allowed:
                self.warnings.append(
                    f"{role.name} was trimmed to stay inside its {role.weekly_limit_hours}h limit."
                )
            wanted = min(wanted, allowed)
        return max(0, wanted - done_minutes)

    def done_this_week(self):
        rows = db.session.execute(
            select(TimeEntry.user_role_id, func.sum(TimeEntry.minutes))
            .where(
                TimeEntry.user_role_id.in_(self.role_ids),
                TimeEntry.spent_on.between(self.plan.starts_on, self.week[-1]),
            )
            .group_by(TimeEntry.user_role_id)
        )
        return Counter(dict(rows.all()))

    # --- Build and save --------------------------------------------------------

    def build(self, number):
        fixed = self.fixed_blocks()
        self.warn_about_overlaps(fixed)
        self.kept = [b for b in self.kept if not self.gives_way(b, fixed)]
        fixed_minutes = Counter()
        for block in fixed:
            if block.kind == "fixed":
                fixed_minutes[block.user_role_id] += block.minutes

        items = self.task_items() + self.content_items()
        done = self.done_this_week()
        requests = []
        for role in self.roles:
            wanted = self.weekly_request(role, fixed_minutes[role.id], done[role.id])
            known = [item for item in items if item.role_id == role.id]
            waiting = sum(
                item.minutes for item in known
                if item.can_wait and not planner.is_due(item, self.week[-1])
            )
            planned = sum(item.minutes for item in known) - waiting
            items += self.filler_items(role, wanted - planned, waiting)
            requests.append(planner.RoleRequest(role.id, wanted, role.priority))

        result = planner.build_schedule(
            self.free_days(fixed, items), items, requests,
            block_minutes=self.profile.block_minutes,
            peak_energy=self.profile.peak_energy,
            focus_role_id=self.plan.focus_role_id,
        )
        self.warn_about_deadlines(result)
        return self.save(number, fixed, fixed_minutes, items, requests, result)

    def warn_about_deadlines(self, result):
        """One message for each deadline. Later plans update it instead of adding another."""
        sent = db.session.scalars(
            select(Notification).where(Notification.user_id == self.user.id)
        ).all() if result.unplaced else []
        for item, minutes in result.unplaced:
            if item.deadline and item.deadline <= self.week[-1]:
                subject = f"'{item.title}' is due {item.deadline:%a %d %b} but "
                message = f"{subject}{minutes} minutes do not fit."
                self.warnings.append(message)
                earlier = next((n for n in sent if n.message.startswith(subject)), None)
                if earlier:
                    earlier.message = message[:300]
                else:
                    notify(self.user.id, message)

    def save(self, number, fixed, fixed_minutes, items, requests, result):
        summary, requested_total = [], 0
        scheduled = Counter()
        for session in result.sessions:
            scheduled[session.item.role_id] += session.end - session.start
        urgent = Counter()
        for item in items:
            if item.deadline and item.deadline <= self.week[-1]:
                urgent[item.role_id] += item.minutes
        for role, request in zip(self.roles, requests):
            requested = planner.round_up(max(request.minutes, urgent[role.id]))
            requested_total += requested
            summary.append(
                {
                    "role_id": role.id, "name": role.name, "color": role.color,
                    "fixed": fixed_minutes[role.id], "requested": requested,
                    "scheduled": scheduled[role.id],
                    "short": max(0, requested - scheduled[role.id]),
                }
            )
        version = PlanVersion(
            plan_id=self.plan.id, number=number, capacity_minutes=result.capacity,
            requested_minutes=requested_total, scheduled_minutes=sum(scheduled.values()),
            role_summary=summary, warnings=self.warnings,
        )
        db.session.add(version)
        db.session.flush()
        self.save_blocks(version, fixed, result)
        return version

    def save_blocks(self, version, fixed, result):
        kept_keys = set()
        for old in self.kept:
            kept_keys.add((old.day, old.start_minute, old.title))
            copy = TimeBlock(
                plan_version_id=version.id, user_role_id=old.user_role_id, task_id=old.task_id,
                content_item_id=old.content_item_id, title=old.title, kind=old.kind, day=old.day,
                start_minute=old.start_minute, end_minute=old.end_minute, status=old.status,
                started_at=old.started_at,
            )
            db.session.add(copy)
            db.session.flush()
            for entry in old.time_entries:
                entry.time_block_id = copy.id  # logged time follows the live block
        for block in fixed:
            is_over = (block.day, block.end_minute) <= (self.today, self.now_minute)
            if not is_over and (block.day, block.start_minute, block.title) not in kept_keys:
                block.plan_version_id = version.id
                db.session.add(block)
        for session in result.sessions:
            db.session.add(
                TimeBlock(
                    plan_version_id=version.id, user_role_id=session.item.role_id,
                    task_id=session.item.task_id, content_item_id=session.item.content_item_id,
                    title=session.item.title, kind="work", day=session.day,
                    start_minute=session.start, end_minute=session.end, status="planned",
                )
            )


def merge(windows):
    """Join overlapping availability windows so time is not counted twice."""
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def generate_plan(user, week_start, focus_role_id=KEEP_FOCUS, reason=None, unavailable=(), busy=()):
    """Create the next version of a week's plan and commit it.

    `unavailable` only counts for this version. `busy` stays in the plan as blocks.
    """
    take_turn(user.id)
    plan = get_plan(user, week_start)
    if plan is None:
        starts_on = max(week_start, local_now(user).date())
        plan = Plan(user_id=user.id, week_start=week_start, starts_on=starts_on)
        db.session.add(plan)
        db.session.flush()
    if focus_role_id is not KEEP_FOCUS:
        plan.focus_role_id = focus_role_id
    previous = current_version(plan)
    number = previous.number + 1 if previous else 1
    version = WeekBuilder(user, plan, previous, unavailable, busy).build(number)
    if reason:
        lost = sum(end - start for _day, start, end in [*unavailable, *busy])
        db.session.add(
            PlanAdjustment(plan_version_id=version.id, reason=reason, lost_minutes=lost)
        )
    record(user, "planned", f"Week of {week_start:%d %b %Y}, version {number}")
    db.session.commit()
    return version


def set_block_status(block, status, minutes=None):
    """Finishing a block logs its time (all of it unless told); undoing that removes the log."""
    for entry in list(block.time_entries):
        db.session.delete(entry)
    if status == "done" and block.user_role_id:
        db.session.add(
            TimeEntry(
                user_role_id=block.user_role_id, task_id=block.task_id,
                content_item_id=block.content_item_id, time_block_id=block.id,
                spent_on=block.day, minutes=minutes or block.minutes, note=block.title,
            )
        )
    if status != "done":
        block.started_at = None
    block.status = status
    db.session.commit()


def completion_by_role(version):
    """Planned and finished work minutes for each role in a version."""
    totals = {}
    for block in version_blocks(version):
        if block.kind != "work" or block.user_role is None:
            continue
        row = totals.setdefault(
            block.user_role_id, {"role": block.user_role, "planned": 0, "done": 0}
        )
        row["planned"] += block.minutes
        if block.status == "done":
            row["done"] += block.minutes
    return list(totals.values())


def suggested_targets(completion):
    """Offer a smaller weekly target where less than 60% was finished."""
    suggestions = []
    for row in completion:
        hours = row["role"].weekly_hours
        if hours > 1 and row["done"] < row["planned"] * WEAK_COMPLETION:
            suggestions.append((row["role"], max(1, min(hours - 1, round(hours * 0.85)))))
    return suggestions
