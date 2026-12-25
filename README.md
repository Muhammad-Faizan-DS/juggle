# Juggle

A guide for people with several roles, such as a student who also tutors, runs a society
and makes content. You set it up once: choose your roles and answer a few questions.

After that Juggle leads. It shows one thing to do, says how long to spend, keeps the time,
calls the breaks and moves on to the next thing. It plans every week by itself, and when
something is missed it finds a new time without asking.

## Setup (Windows PowerShell)

Needs Python 3.11 or newer.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
flask init-db
flask run
```

Open <http://localhost:5000>. On macOS or Linux, activate with `source .venv/bin/activate`.

| Command | What it does |
|---|---|
| `flask init-db` | Creates the tables and seeds role packs, questions and platforms |
| `flask demo` | Adds an invented person with a full example week, and their coach |
| `flask make-admin EMAIL` | Lets that user edit role packs, questions and platforms |
| `pytest` | Runs the tests |

Demo logins, for local use only: `demo@example.com` and `coach@example.com`, both with
the password `demo-pass-123`. On a public site, set `DEMO_PASSWORD` to a private one first.

## Settings

All optional. Copy `.env.example` to `.env` to change them.

| Variable | Default |
|---|---|
| `SECRET_KEY` | A random key, created once in `instance/secret_key` |
| `DATABASE_URL` | SQLite file at `instance/juggle.db`. Postgres addresses also work |
| `SESSION_COOKIE_SECURE` | `0`. Set to `1` when serving over HTTPS |
| `DEMO_PASSWORD` | The local demo password above |

The app has no migrations yet. After changing a model, delete `instance/juggle.db` and
run `flask init-db` again. This erases local data.

## Online with Vercel and Postgres

The live site runs on Vercel (`vercel.json` tells it that this is a Flask app) with a Neon
Postgres database, whose `DATABASE_URL` Vercel provides.

1. Set `SECRET_KEY`, `SESSION_COOKIE_SECURE=1` and `DATABASE_URL` in the Vercel project.
2. Run `flask init-db` once with the same `DATABASE_URL`. For the example week, also set
   `DEMO_PASSWORD` and run `flask demo`.
3. Push to `main`. Vercel deploys every push to the live site by itself.

Without `DATABASE_URL`, Vercel uses a temporary SQLite file that is lost on every restart.

## Features

- **Role packs:** Student, Freelancer / agency, Creator, Job seeker, Teacher / tutor,
  Volunteer / community leader, Personal (always on), and custom roles
- **Leads the day:** one thing at a time with a length, a timer, breaks and what comes next.
  On a tired day it asks for just 10 minutes
- **Plans itself:** each new week is built on its own. Missed work moves to a free time, and
  a new task, class or setting updates the plan
- **"I can't right now":** one tap moves the work, skips it, or replans after a changed day
- **Asks only what it cannot know:** such as whether a task is finished. If not, it books
  another hour
- **A win after every step:** stars, a streak and new juggling tricks for Dollop. The message
  closes by itself while the next step is already on screen
- **Reminders:** a browser notification when it is time to stop or start, while Juggle is
  open in a tab
- **Week view:** timetable, overload warning, focus role, and what changed
- **Weekly review (optional):** compares planned and done, and suggests smaller targets
- **Posts:** one next move at a time, ideas from your own topics, a writing desk with a live preview and
  length check, and what works best (no automatic posting)
- **Teams:** coaches can view and comment on the plans of people who accept an invitation.
  Personal blocks show only as "Private"
- **Connect your AI:** Claude, ChatGPT and other apps that speak MCP can read the plan and help with it
- **Your data:** JSON export, activity history, account deletion

## How the planner works

`juggle/services/planner.py` is plain Python with fixed rules. It uses no AI.

1. Free time = waking or available hours, minus commitments, routines and the buffer.
2. Work due this week is placed first, earliest deadline first.
3. The time left is shared between roles by priority. The focus role counts triple. Low
   priority tasks without a close due date come after a role's suggested activities.
4. Work is split into blocks and spread over the week, before deadlines, in task order,
   and in the person's best hours where possible.

## How Juggle leads

- Busy time stays in the plan as its own block, so later changes work around it until the
  person says they are free again.
- At energy 1 or 2, today gets at most two hours of work, unless more is due.
- `juggle/services/autopilot.py` keeps the plan current whenever Now or Week is opened. It
  plans the week if there is no plan. Work left unstarted until its last 15 minutes is
  moved. It also starts, extends and finishes the work in progress.
- `juggle/services/guide_service.py` picks the one step to show. The first match wins: no plan
  yet, work in progress, a task to confirm, planned work, a post that is due, a routine,
  a class or shift, free time, or the end of the day.

## Connecting an AI app (MCP)

Juggle is an [MCP](https://modelcontextprotocol.io) server at `/mcp`. A person copies the address
from **Me > Connect your AI**, pastes it in their AI app, logs in to Juggle and says whether the
app may only look or also help. The AI app does the thinking; Juggle itself still uses no AI.

- `services/ai_tools.py` has the 18 tools, such as `get_now`, `add_task` and `replan_today`. New
  records go through the same forms as the website. No tool deletes anything, and "What I did"
  shows what an app added or changed.
- `services/ai_access.py` handles access (OAuth 2.1 with PKCE). The app never sees the password.
  One-time codes last 5 minutes and access keys 1 hour. The database holds only their
  fingerprints. A connection that is not used for 60 days ends.
- `views/ai.py` speaks MCP version 2026-07-28 and the older 2025 versions.
- Web AI apps need a public https address. Apps on the same computer can also use
  `http://localhost:5000/mcp`.
- A database made before this feature needs one new table: run `flask init-db` once. It keeps
  the existing data.

## Stars and tricks

`juggle/services/rewards.py` counts stars from work that is already saved: 10 for finished work,
a finished task or a published post, and 5 for a habit. There is no extra table, so undoing
work also takes its stars back. Dollop learns a new way to juggle at 30, 100, 250, 500, 900,
1500 and 2500 stars. The streak is the number of days in a row with finished work.

## Interface

- The pages are Jinja templates. `app.js` improves them (countdown, live updates, one
  question at a time), but the forms also work without JavaScript.
- Dollop, the small juggler, says the next step in a speech bubble. The scene takes the colour
  of the role in use, Dollop wears that role's hat, and the sky follows the time of day. Each
  ball is one piece of work left today (up to six).
- The day is a trail of stops, and Dollop stands at the current one.
- The row of slots above Dollop is today's work. Each finished piece lands in the next slot.
- Enter presses the main button on Now, so a day can be followed with one key.
- Every page opens with a small scene (`ui.place` in `macros.html`) whose props come from
  `props.svg`. Posts are shown by day, and My setup shows how many records each list has.
- Pages flow into each other with the browser's View Transitions, and `app.js` lets the mouse
  wheel glide. If the device has animations off, Juggle stands still and offers to turn motion on.
- **Me > Sound** turns the short sounds off. `app.js` makes the notes, so there are no sound files.
- **Me > Animation** turns animation on or off. By default it follows the device's
  reduced-motion setting.
- **Me > Theme** sets light or dark. By default it follows the device.

## Structure

```text
app.py                  Entry point
juggle/
  __init__.py           Application factory and commands
  models/               50 SQLAlchemy models in 9 modules
  services/             Planning, autopilot, guide, setup, content and AI access
  views/                8 blueprints
  resources.py          Describes each record type for the shared CRUD pages
  forms.py              Forms and server-side validation
  seed.py               Role packs, questions and demo data
  templates/  static/
tests/
```

## Database: 50 tables

| Module | Models |
|---|---|
| accounts | User, Role, Organization, Membership, Subscription, AuditLog |
| intake | Profile, Questionnaire, Question, QuestionOption, IntakeSession, Answer |
| roles | RolePack, UserRolePack, PackQuestion, PackTemplate |
| planning | LifeArea, Goal, GoalTarget, PlanTemplate, TemplateItem, PlanningRule, Plan, PlanVersion |
| schedule | AvailabilityWindow, FixedCommitment, Routine, RoutineStep, RoutineLog, TimeBlock |
| work | Project, Milestone, Task, TaskDependency, RecurrenceRule, TimeEntry |
| connections | AiConnection |
| content | Platform, PlatformAccount, ContentPillar, ContentIdea, ContentItem, PostingSlot, PlatformPost, PostMetric |
| review | CheckIn, WeeklyReview, PlanAdjustment, CoachComment, Notification |

33 record types have full create, read, update and delete pages. The other tables are
written by the app itself, for example when it builds a plan or logs a change.

## Not included yet

Online payments, email, password reset, login rate limiting, calendar sync, automatic
posting and database migrations.

## Acknowledgement

Built with help from Claude (Anthropic).

| Reused work | Licence | Where |
|---|---|---|
| Flask, Flask-SQLAlchemy, Flask-WTF | BSD | `requirements.txt` |
| Psycopg (Postgres driver) | LGPL | `requirements.txt` |
| Poppins font | SIL Open Font License | `juggle/static/fonts/` |

The sticker style (black outlines, hard shadows, accent colours) was inspired by the
[Fairmark](https://fairmark-app.vercel.app) dashboard. The layout, code, Dollop, hats, scenes
and icons were made for this project.
