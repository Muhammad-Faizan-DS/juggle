"""Connecting an AI app: signing in, the MCP address and the tools."""
import base64
import hashlib
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from juggle import models as m
from juggle.extensions import db
from juggle.models.base import utc_now
from juggle.seed import DEMO_EMAIL
from juggle.services import ai_access, ai_tools
from juggle.views.ai import META, NEW_VERSION

BACK = "https://ai.example/callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


def register(client, back=BACK, name="Helper"):
    return client.post("/oauth/register", json={"client_name": name, "redirect_uris": [back]})


def question(client_id, **changes):
    return {
        "response_type": "code", "client_id": client_id, "redirect_uri": BACK, "state": "s1",
        "code_challenge": CHALLENGE, "code_challenge_method": "S256",
        "scope": "plan:read plan:write", "resource": "http://localhost/mcp",
    } | changes


def allow(client, client_id, answer="help", **changes):
    response = client.post(
        "/oauth/authorize", query_string=question(client_id, **changes), data={"answer": answer}
    )
    assert response.status_code == 302, response.text
    return {k: v[0] for k, v in parse_qs(urlsplit(response.location).query).items()}


def swap(client, client_id, code, **changes):
    return client.post("/oauth/token", data={
        "grant_type": "authorization_code", "client_id": client_id, "code": code,
        "code_verifier": VERIFIER, "redirect_uri": BACK, "resource": "http://localhost/mcp",
    } | changes)


def renew(client, client_id, key):
    return client.post("/oauth/token", data={
        "grant_type": "refresh_token", "client_id": client_id, "refresh_token": key,
    })


@pytest.fixture
def connect(app, client):
    """Connect an app for the demo person. Returns its id, its keys and a way to ask Juggle."""
    def connect_as(answer="help", person=client):
        client_id = register(person).json["client_id"]
        keys = swap(person, client_id, allow(person, client_id, answer)["code"]).json
        visitor = app.test_client()

        def ask(method, params=None, key=keys["access_token"], headers=None, **extra):
            return visitor.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}} | extra,
                headers={"Authorization": f"Bearer {key}"} | (headers or {}),
            )

        def use(tool, **given):
            result = ask("tools/call", {"name": tool, "arguments": given}).json["result"]
            said = result["content"][0]["text"]
            return said if result["isError"] else json.loads(said)

        ask.use, ask.keys, ask.client_id = use, keys, client_id
        return ask

    return connect_as


# --- Signing in ----------------------------------------------------------------------


def test_app_finds_the_way_in(client):
    closed = client.post("/mcp", json={})
    assert closed.status_code == 401
    assert "/.well-known/oauth-protected-resource/mcp" in closed.headers["WWW-Authenticate"]
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json
    assert resource["resource"] == "http://localhost/mcp"
    about = client.get("/.well-known/oauth-authorization-server").json
    assert about["issuer"] in resource["authorization_servers"]
    assert about["code_challenge_methods_supported"] == ["S256"]


@pytest.mark.parametrize("back", [
    "http://evil.example/x", "javascript:alert(1)", "https://good.example@evil.example/",
    "https://a.example/#x", "https://a.example/\nx", "data:text/html,x", "https://[bad", "", 5, None,
])
def test_unsafe_return_addresses_are_refused(client, back):
    assert register(client, back).status_code == 400


def test_person_must_be_logged_in_and_is_asked_first(app, client):
    client_id = register(client, name="<b>Helper</b>").json["client_id"]
    stranger = app.test_client().get("/oauth/authorize", query_string=question(client_id))
    assert stranger.status_code == 302 and stranger.location.startswith("/login?next=")
    page = client.get("/oauth/authorize", query_string=question(client_id))
    assert "&lt;b&gt;Helper" in page.text and "ai.example" in page.text
    assert page.headers["X-Frame-Options"] == "DENY"
    assert db.session.scalar(select(m.AiConnection)) is None
    assert allow(client, client_id, "no") == {"error": "access_denied", "state": "s1", "iss": "http://localhost"}


@pytest.mark.parametrize("change", [
    {"client_id": "made-up"}, {"redirect_uri": "https://evil.example/callback"},
    {"redirect_uri": BACK + "/more"}, {"code_challenge_method": "plain"}, {"code_challenge": "short"},
    {"response_type": "token"}, {"resource": "https://other.example/mcp"},
])
def test_bad_requests_never_leave_juggle(client, change):
    client_id = register(client).json["client_id"]
    for send in (client.get, client.post):
        response = send("/oauth/authorize", query_string=question(client_id) | change)
        assert response.status_code == 400 and "Location" not in response.headers


def test_only_the_port_may_differ_on_this_computer(client):
    client_id = register(client, "http://127.0.0.1:1111/cb").json["client_id"]
    allow(client, client_id, redirect_uri="http://127.0.0.1:2222/cb")
    for wrong in ("http://127.0.0.1:2222/other", "http://localhost:1111/cb"):
        query = question(client_id, redirect_uri=wrong)
        assert client.get("/oauth/authorize", query_string=query).status_code == 400


def test_code_works_once_and_only_for_its_app(client):
    client_id, other = register(client).json["client_id"], register(client, name="Other").json["client_id"]
    code = allow(client, client_id)["code"]
    assert swap(client, other, code).status_code == 400
    assert swap(client, client_id, code, code_verifier="x" * 50).status_code == 400
    assert swap(client, client_id, code, redirect_uri="https://ai.example/x").status_code == 400
    assert swap(client, client_id, code, resource="https://other.example").status_code == 400
    assert swap(client, client_id, code).headers["Cache-Control"] == "no-store"
    assert swap(client, client_id, code).json["error"] == "invalid_grant"


def test_old_code_does_not_work(client):
    client_id = register(client).json["client_id"]
    code = allow(client, client_id)["code"]
    db.session.scalar(select(m.AiConnection)).expires_at = utc_now() - timedelta(seconds=1)
    db.session.commit()
    assert swap(client, client_id, code).status_code == 400


def test_keys_are_stored_as_fingerprints(connect):
    ask = connect()
    link = db.session.scalar(select(m.AiConnection))
    stored = [str(getattr(link, column.key)) for column in link.__table__.columns]
    assert ask.keys["access_token"] not in stored and ask.keys["refresh_token"] not in stored


def test_keys_expire_and_renew(client, connect):
    ask = connect()
    link = db.session.scalar(select(m.AiConnection))
    link.expires_at = utc_now() - timedelta(minutes=10)
    db.session.commit()
    assert ask("ping").status_code == 401
    fresh = renew(client, ask.client_id, ask.keys["refresh_token"]).json
    assert ask("ping", key=fresh["access_token"]).status_code == 200
    assert ask("ping", key=fresh["refresh_token"]).status_code == 401
    # A second try right away is only refused. Much later it means the key was copied.
    assert renew(client, ask.client_id, ask.keys["refresh_token"]).status_code == 400
    assert ask("ping", key=fresh["access_token"]).status_code == 200
    link.expires_at -= timedelta(minutes=10)
    db.session.commit()
    assert renew(client, ask.client_id, ask.keys["refresh_token"]).status_code == 400
    assert ask("ping", key=fresh["access_token"]).status_code == 401


def test_unused_connection_ends(client, connect):
    ask = connect()
    db.session.scalar(select(m.AiConnection)).expires_at = utc_now() - ai_access.UNUSED_LIFE
    db.session.commit()
    assert renew(client, ask.client_id, ask.keys["refresh_token"]).status_code == 400


def test_person_sees_and_stops_their_apps(client, coach, connect):
    ask = connect()
    link = db.session.scalar(select(m.AiConnection))
    assert "Helper" in client.get("/account/connect").text
    assert "Helper" not in coach.get("/account/connect").text
    assert coach.post(f"/account/connect/{link.id}/remove").status_code == 404
    assert client.post(f"/account/connect/{link.id}/remove").status_code == 302
    assert ask("ping").status_code == 401


# --- The MCP address -----------------------------------------------------------------


def new_style(method, name=None, version=NEW_VERSION, **params):
    meta = {META + "protocolVersion": version, META + "clientCapabilities": {}}
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    if name:
        params["name"], headers["Mcp-Name"] = name, name
    return {"params": params | {"_meta": meta}, "headers": headers}


def test_new_and_older_apps_both_work(connect):
    ask = connect()
    begun = ask("initialize", {"protocolVersion": "2025-06-18"}).json["result"]
    assert begun["protocolVersion"] == "2025-06-18"
    assert ask("initialize", {"protocolVersion": "1999-01-01"}).json["result"]["protocolVersion"] == "2025-11-25"
    found = ask("server/discover", **new_style("server/discover")).json["result"]
    assert NEW_VERSION in found["supportedVersions"] and found["resultType"] == "complete"
    result = ask("tools/call", **new_style("tools/call", "get_now", arguments={})).json["result"]
    assert result["resultType"] == "complete" and not result["isError"]


def test_new_requests_are_checked(connect):
    ask = connect()
    good = new_style("tools/list")
    assert ask("tools/list", **good).status_code == 200
    wrong = ask("tools/list", good["params"], headers=good["headers"] | {"Mcp-Method": "tools/call"})
    assert (wrong.status_code, wrong.json["error"]["code"]) == (400, -32020)
    unknown = ask("tools/list", **new_style("tools/list", version="2030-01-01"))
    assert (unknown.status_code, unknown.json["error"]["code"]) == (400, -32022)
    missing = ask("nothing", **new_style("nothing"))
    assert (missing.status_code, missing.json["error"]["code"]) == (404, -32601)


def test_strange_messages(app, connect):
    ask = connect()
    visitor, headers = app.test_client(), {"Authorization": f"Bearer {ask.keys['access_token']}"}
    for body in ("", "{", "[]", "5", '{"id": 1}', '{"id": [], "method": "ping"}', '{"id":1,"method":"ping","params":[1]}'):
        response = visitor.post("/mcp", data=body, headers=headers, content_type="application/json")
        assert response.status_code == 400 and "error" in response.json
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert visitor.post("/mcp", json=note, headers=headers).status_code == 202
    assert visitor.get("/mcp", headers=headers).status_code == 405
    evil = headers | {"Origin": "https://evil.example"}
    assert visitor.post("/mcp", json={}, headers=evil).status_code == 403


def test_cookie_alone_does_not_open_the_address(client):
    assert client.post("/mcp", json={"id": 1, "method": "tools/list"}).status_code == 401


# --- The tools -----------------------------------------------------------------------


def test_looking_only(connect):
    ask = connect("look")
    names = [tool["name"] for tool in ask("tools/list").json["result"]["tools"]]
    assert names == ["get_now", "get_schedule", "list_tasks", "list_roles", "list_posts"]
    before = db.session.query(m.Task).count()
    assert "only look" in ask.use("add_task", title="Essay", role="Student")
    assert db.session.query(m.Task).count() == before


def test_an_ai_writes_a_draft_but_not_a_finished_post(demo, connect):
    ask = connect()
    post = ask.use("list_posts")["posts"][0]
    assert post["words"] is None and post["most_characters"] == 2200
    ask.use("write_post", post_id=post["post_id"], words="Hello")
    assert "at most" in ask.use("write_post", post_id=post["post_id"], words="a" * 2201)
    saved = db.session.get(m.PlatformPost, post["post_id"])
    db.session.refresh(saved)
    assert (saved.caption, saved.status) == ("Hello", "draft")
    saved.status = "scheduled"
    db.session.commit()
    assert "already finished" in ask.use("write_post", post_id=saved.id, words="New")


def test_no_tool_deletes():
    assert not [tool.name for tool in ai_tools.ALL_TOOLS if "delete" in tool.name]


def test_add_change_and_finish_a_task(demo, connect):
    ask = connect()
    task = ask.use("add_task", title="Essay", role="student", due_date="2027-01-08", minutes=120)
    assert task["booked_this_week"], "the planner finds time for it"
    changed = ask.use("change_task", task_id=task["task_id"], minutes=60)
    assert (changed["title"], changed["due_date"], changed["estimated_minutes"]) == ("Essay", "2027-01-08", 60)
    assert ask.use("finish_task", task_id=task["task_id"])["status"] == "done"
    history = db.session.scalars(select(m.AuditLog.subject).where(m.AuditLog.user_id == demo.id)).all()
    assert "task: Essay (by Helper)" in history


@pytest.mark.parametrize("tool, given, hint", [
    ("add_task", {"title": "X"}, "missing"), ("add_task", {"title": "X", "role": "Pilot"}, "There is: "),
    ("add_task", {"title": "X", "role": "Student", "due_date": "Friday"}, "Due date"),
    ("add_task", {"title": "X" * 500, "role": "Student"}, "Task"),
    ("add_task", {"title": "X", "role": "Student", "minutes": "60"}, "must be a whole number"),
    ("add_task", {"title": "X", "role": "Student", "minutes": True}, "must be a whole number"),
    ("add_task", {"title": "X", "role": "Student", "user_id": 2}, "It takes"),
    ("finish_task", {"task_id": 2**40}, "must be from"), ("finish_task", {"task_id": 99999}, "no task"),
    ("get_schedule", {"from_date": "soon"}, "not a date"), ("get_schedule", {"from_date": "9999-12-31"}, "century"),
    ("add_commitment", {"title": "X", "role": "Student", "day": "Monday", "starts": "12:00", "ends": "11:00"}, "later"),
    ("replan_today", {"reason": "X", "busy_from": "12:00"}, "both times"), ("check_in", {"energy": 9}, "from 1 to 5"),
    ("update_work", {"block_id": 99999, "action": "done"}, "no work block"),
    ("save_idea", {"title": "X", "topic": "Nope"}, "topic"),
])
def test_mistakes_are_explained(connect, tool, given, hint):
    answer = connect().use(tool, **given)
    assert isinstance(answer, str) and hint in answer


def test_adding_other_things(demo, connect):
    ask = connect()
    assert ask.use("add_habit", name="Stretch", role="Personal", starts="07:00", minutes=10)["minutes"] == 10
    ask.use("add_commitment", title="Lab", role="Student", day="Tuesday", starts="09:00", ends="10:00")
    blocks = ask.use("get_schedule", days=7)["blocks"]
    assert {"Stretch", "Lab"} <= {block["title"] for block in blocks}
    topic = next(topic for role in ask.use("list_roles")["roles"] for topic in role["topics"])
    assert ask.use("save_idea", title="My desk", topic=topic)["saved"] == "My desk"
    assert ask.use("check_in", energy=1)["energy"] == 1
    assert ask.use("replan_today", reason="Sick", busy_from="09:00", busy_until="20:00")["blocks"]


def test_work_habits_and_posts(demo, connect, set_clock):
    ask = connect()
    block = next(b for b in ask.use("get_schedule")["blocks"] if b["block_id"])
    hour, minute = map(int, block["from"].split(":"))
    set_clock(datetime(2027, 1, 4, hour, minute))
    assert ask.use("update_work", block_id=block["block_id"], action="start")["now"]["step"] == "doing"
    ask.use("update_work", block_id=block["block_id"], action="done")
    ask.use("update_work", block_id=block["block_id"], action="done")
    logged = db.session.scalars(select(m.TimeEntry).where(m.TimeEntry.time_block_id == block["block_id"])).all()
    assert len(logged) == 1
    habit = db.session.scalars(ai_tools.RESOURCES["routines"].query(demo)).first()
    for _ in range(2):
        ask.use("finish_habit", habit_id=habit.id)
    assert db.session.query(m.RoutineLog).filter_by(routine_id=habit.id, logged_on=datetime(2027, 1, 4).date()).count() == 1
    post = db.session.scalars(ai_tools.RESOURCES["posts"].query(demo)).first()
    ask.use("mark_posted", post_id=post.id)
    db.session.refresh(post)
    assert post.status == "published"


def test_apps_only_reach_their_own_person(demo, coach, connect):
    """The coach's app gets the demo person's ids, and none of them work."""
    coach_app = connect("help", coach)
    find = lambda slug: db.session.scalars(ai_tools.RESOURCES[slug].query(demo)).first().id
    block = db.session.scalars(select(m.TimeBlock).join(m.PlanVersion).join(m.Plan).where(
        m.Plan.user_id == demo.id, m.TimeBlock.kind == "work")).first()
    title = db.session.get(m.Task, find("tasks")).title
    for tool, given in [
        ("change_task", {"task_id": find("tasks"), "title": "Mine"}), ("finish_task", {"task_id": find("tasks")}),
        ("finish_habit", {"habit_id": find("routines")}), ("mark_posted", {"post_id": find("posts")}),
        ("update_work", {"block_id": block.id, "action": "done"}),
    ]:
        assert "There is no" in coach_app.use(tool, **given)
    db.session.expire_all()
    assert db.session.get(m.Task, find("tasks")).title == title
    assert title not in json.dumps(coach_app.use("list_tasks"))
    assert DEMO_EMAIL not in json.dumps([coach_app.use("get_now"), coach_app.use("list_roles")])


def test_busy_time_and_one_off_events(demo, connect, set_clock):
    set_clock(datetime(2027, 1, 4, 12, 0))
    ask = connect()
    planned = ask.use("replan_today", reason="Dentist", busy_from="14:00", busy_until="15:30")["blocks"]
    assert [(b["from"], b["to"]) for b in planned if b["kind"] == "busy"] == [("14:00", "15:30")]
    ask.use("add_task", title="Call bank", role="Personal", minutes=30)
    later = ask.use("get_schedule")["blocks"]
    assert not [b for b in later if b["kind"] == "work" and b["status"] == "planned" and "14:00" < b["to"] and b["from"] < "15:30"]
    assert not [b for b in ask.use("end_busy")["blocks"] if b["kind"] == "busy"]
    assert "no busy time" in ask.use("end_busy")
    event = {"title": "Wedding", "role": "Personal", "starts": "10:00", "ends": "12:00", "first_date": "2027-01-09", "last_date": "2027-01-09"}
    assert ask.use("add_commitment", day="Saturday", **event)["once_on"] == "2027-01-09"
    assert "no Monday" in ask.use("add_commitment", day="Monday", **event)
    assert "message" in ask.use("check_in", energy=1)
