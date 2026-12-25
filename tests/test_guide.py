"""The guide must always offer exactly one sensible next step."""
from datetime import datetime, time
from types import SimpleNamespace as Fake

import pytest

from juggle.services.guide_service import next_step, progress

MONDAY = datetime(2027, 1, 4, 10, 0)
SUNDAY = datetime(2027, 1, 10, 20, 0)
VERSION = object()
TIRED = Fake(energy=2)


def block(start, end, status="planned", kind="work", title="Write essay", started_at=None):
    return Fake(start_minute=start * 60, end_minute=end * 60, status=status, kind=kind,
                title=title, started_at=started_at)


def step(now=MONDAY, version=VERSION, blocks=(), **more):
    return next_step(now, version, list(blocks), **more)


ROUTINE = Fake(id=1, name="Morning routine", start_time=time(9, 0))
POST = Fake(scheduled_at=MONDAY, content_item="Hello", account=Fake(platform="X"))


@pytest.mark.parametrize("expected, situation", [
    ("plan", {"version": None}),
    ("doing", {"blocks": [block(8, 9, started_at=MONDAY), block(10, 11)]}),
    ("confirm", {"unsure": Fake(title="Essay"), "blocks": [block(10, 11)]}),
    ("now", {"blocks": [block(10, 11)]}),
    ("post", {"posts": [POST], "routines": [ROUTINE]}),
    ("routine", {"routines": [ROUTINE], "blocks": [block(12, 13)]}),
    ("next", {"routines": [ROUTINE], "logged": [1], "blocks": [block(12, 13)]}),
    ("busy", {"blocks": [block(9, 11, kind="fixed"), block(12, 13)]}),
    ("done", {"blocks": [block(8, 9, "done")]}),
    ("free", {}),
    ("free", {"blocks": [block(8, 9, "missed")]}),
    ("review", {"now": SUNDAY, "blocks": [block(8, 9, "done")]}),
])
def test_picks_one_step(expected, situation):
    assert step(**situation).kind == expected


def test_low_energy_asks_for_ten_minutes():
    work = [block(10, 11)]
    assert step(blocks=work).minutes == 60
    assert step(blocks=work, check_in=TIRED).minutes == 10


def test_nearly_finished_block_never_asks_for_more_time_than_is_left():
    almost_over = MONDAY.replace(minute=55)
    assert step(now=almost_over, blocks=[block(10, 11)], check_in=TIRED).minutes == 5


def test_short_gap_is_a_break_and_long_gap_is_free_time():
    later = [block(10, 11)]
    assert step(now=MONDAY.replace(hour=9, minute=45), blocks=later).title == "Take a break"
    assert step(now=MONDAY.replace(hour=8), blocks=later).title == "Free until 10:00"


def test_progress_ignores_skipped_and_fixed_blocks():
    count = progress([
        block(8, 9, "done"), block(9, 10, "missed"), block(10, 11), block(11, 12, kind="fixed"),
    ])
    assert (count["total"], len(count["done"]), len(count["left"])) == (2, 1, 1)


def test_roles_tapped_on_the_home_page_are_ticked_after_signup(app):
    browser = app.test_client()
    browser.get("/signup?with=2&with=3")
    response = browser.post("/signup", data={
        "name": "New Person", "email": "new@example.com", "password": "a-long-passphrase",
        "confirm": "a-long-passphrase",
    }, follow_redirects=True)
    assert response.request.path == "/setup/roles"
    assert response.data.count(b" checked") == 2


@pytest.mark.parametrize("choice, expected", [
    ("dark", b'data-theme="dark"'), ("auto", b'data-theme="auto"'),
])
def test_theme_choice(client, choice, expected):
    client.post("/account/theme", data={"theme": choice})
    assert expected in client.get("/today").data


@pytest.mark.parametrize("path", ["/manage/", "/account/"])
def test_menu_pages_open(client, path):
    assert client.get(path).status_code == 200
