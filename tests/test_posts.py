"""Posts: the next move, ideas, the writing desk and results."""
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from juggle import models as m
from juggle.extensions import db
from juggle.services import content_service, plan_service

WEEK = "/content/2027-01-04"


def posts():
    return db.session.scalars(select(m.PlatformPost).order_by(m.PlatformPost.scheduled_at)).all()


def ideas():
    return db.session.scalars(select(m.ContentIdea).order_by(m.ContentIdea.id)).all()


def save(client, post, words, to="save", **more):
    return client.post(f"/content/posts/{post.id}", data={"caption": words, "to": to, **more})


def creating(user):
    """Minutes still booked for making posts in the newest plan."""
    version = plan_service.current_version(plan_service.get_plan(user, date(2027, 1, 4)))
    return sum(b.minutes for b in version.blocks if b.content_item_id and b.status == "planned")


def test_the_page_leads_from_writing_to_results(client, demo, set_clock):
    first = posts()[0]
    assert "Start writing" in client.get(WEEK).text
    save(client, first, "My words")
    assert "Read it once more" in client.get(WEEK).text
    set_clock(first.scheduled_at + timedelta(minutes=5))
    assert "It&#39;s posted" in client.get(WEEK).text or "It's posted" in client.get(WEEK).text
    answer = client.post(f"/posts/{first.id}/published", data={"next": WEEK})
    assert answer.location == WEEK
    for post in posts():
        post.status = "published"
    db.session.commit()
    set_clock(first.scheduled_at + timedelta(days=1, minutes=5))
    assert "How did" in client.get(WEEK).text


def test_ready_needs_words_and_frees_the_making_time(client, demo):
    item = posts()[0].content_item
    client.get("/today")
    before = creating(demo)
    assert before > 0
    assert "Write a few words first" in save(client, item.posts[0], "  ", "ready").text
    for post in list(item.posts):
        assert item.stage == "draft"
        assert save(client, post, "Words", "ready").status_code == 302
    db.session.expire_all()
    assert item.stage == "ready" and creating(demo) < before
    save(client, item.posts[0], "Words", "reopen")
    db.session.expire_all()
    assert item.stage == "draft" and creating(demo) == before


def test_saving_keeps_a_finished_post_finished(client, demo):
    post = posts()[0]
    post.status = "published"
    db.session.commit()
    save(client, post, "Fixed a typo", "reopen")
    db.session.expire_all()
    assert (post.status, post.caption) == ("published", "Fixed a typo")


def test_words_are_shared_only_where_they_fit(client, demo):
    post, other = posts()[0].content_item.posts
    other.account.platform.caption_limit = 5
    db.session.commit()
    save(client, post, "Too long for that one", everywhere="y")
    db.session.expire_all()
    assert other.caption is None
    save(client, post, "a\r\nbc", everywhere="y")
    db.session.expire_all()
    assert other.caption == "a\nbc"
    assert "at most 5" in save(client, other, "a\r\nbcde").text


def test_a_spark_lands_on_an_empty_day(client, demo):
    topic = db.session.scalar(select(m.ContentPillar))
    for idea in ideas():
        idea.is_used = True
    db.session.delete(posts()[-1])
    db.session.commit()
    page = client.get(WEEK).text
    assert page.count('class="spot"') == 1
    title = content_service.sparks([topic], set())[0][1]
    assert title in page
    assert "goes out" in client.post(
        "/content/ideas", data={"title": title, "pillar_id": topic.id}, follow_redirects=True).text
    assert posts()[-1].content_item.title == title
    assert title not in [each for _topic, each in content_service.sparks([topic], {title}, 0)]


def test_an_idea_gets_a_day_once(client, demo):
    idea = next(idea for idea in ideas() if not idea.is_used)
    before = len(posts())
    client.post(f"/content/ideas/{idea.id}/plan")
    added = len(posts()) - before
    assert added and posts()[-1].scheduled_at >= datetime(2027, 1, 11)
    client.post(f"/content/ideas/{idea.id}/plan")
    assert len(posts()) == before + added


def test_results_are_corrected_not_doubled(client, demo):
    first, second = posts()[:2]
    url = f"/content/posts/{first.id}/results"
    client.post(url, data={"views": "10"})
    assert db.session.scalar(select(m.PostMetric)) is None  # not out yet
    first.status = second.status = "published"
    db.session.commit()
    client.post(url, data={"views": "-1"})
    assert db.session.scalar(select(m.PostMetric)) is None
    client.post(url, data={"views": "10"})
    client.post(url, data={"views": "1200", "likes": "30"})
    client.post(f"/content/posts/{second.id}/results", data={"views": "200"})
    ranked, averages = content_service.results(demo)
    assert [metric.views for metric in ranked] == [1200, 200] and ranked[0].likes == 30
    assert len(averages) == 2 and averages[0][1] == 1200
    page = client.get(WEEK).text
    assert "1,200" in page and "part 2" in page


def test_a_new_account_is_led_to_its_first_post(client, demo):
    for account in db.session.scalars(select(m.PlatformAccount)):
        db.session.delete(account)
    for topic in db.session.scalars(select(m.ContentPillar)):
        db.session.delete(topic)
    db.session.commit()
    assert "Where do you post?" in client.get(WEEK).text
    creator = next(role for role in demo.life_roles if role.name == "Creator")
    platform = db.session.scalar(select(m.Platform).where(m.Platform.name == "TikTok"))
    client.post("/manage/accounts/new", data={
        "user_role_id": creator.id, "platform_id": platform.id, "handle": "@sam"})
    assert "What do you post about?" in client.get(WEEK).text
    client.post("/manage/pillars/new", data={"name": "Tea", "user_role_id": creator.id})
    assert "How often" in client.get(WEEK).text
    account = db.session.scalar(select(m.PlatformAccount))
    for _tap in range(2):
        client.post(f"/content/accounts/{account.id}/times", data={"posts": "3"})
    assert len(db.session.scalars(select(m.PostingSlot)).all()) == 3
    assert "empty spot" in client.get(WEEK).text


@pytest.mark.parametrize("url", ["/content/posts/{post}", "/content/posts/{post}/results",
                                 "/content/ideas/{idea}/plan", "/content/accounts/{account}/times"])
def test_posts_are_private(coach, demo, url):
    ids = {"post": posts()[0].id, "idea": ideas()[0].id, "account": posts()[0].account_id}
    data = {"caption": "Mine now", "views": "1", "posts": "3"}
    assert coach.post(url.format(**ids), data=data).status_code == 404
    assert posts()[0].caption is None


def test_an_idea_needs_your_own_topic(coach, demo):
    topic = db.session.scalar(select(m.ContentPillar))
    before = len(ideas())
    coach.post("/content/ideas", data={"title": "Sneaky", "pillar_id": topic.id})
    assert len(ideas()) == before


def test_yesterdays_post_moves_to_tomorrow(client, demo, set_clock):
    post = posts()[0]
    set_clock(post.scheduled_at + timedelta(days=3))
    assert "Did it go out?" in client.get(WEEK).text
    client.post(f"/posts/{post.id}/tomorrow", data={"next": WEEK})
    db.session.expire_all()
    assert post.scheduled_at.date() == (datetime(2027, 1, 5) + timedelta(days=4)).date()

def test_the_first_idea_gets_a_day_when_this_week_is_over(client, demo, set_clock):
    topic = db.session.scalar(select(m.ContentPillar))
    for record in [*posts(), *ideas()]:
        db.session.delete(record)
    db.session.commit()
    set_clock(datetime(2027, 1, 10, 23, 30))  # Sunday night: no posting time is left
    page = client.get(WEEK).text
    assert "next week" in page and "Your posts are sorted" not in page
    data = {"pillar_id": topic.id, "week": "2027-01-04", "next": WEEK}
    client.post("/content/ideas", data={"title": "First", **data})
    planned = posts()
    assert planned and all(post.scheduled_at >= datetime(2027, 1, 11) for post in planned)
    client.post("/content/ideas", data={"title": "Second", **data})
    assert len(posts()) == len(planned)  # something is coming, so this one waits in the jar


def test_an_idea_fills_the_week_on_screen(client, demo):
    topic = db.session.scalar(select(m.ContentPillar))
    for idea in ideas():
        idea.is_used = True
    db.session.commit()
    before = len(posts())
    page = client.get("/content/2027-01-11").text
    assert 'class="spot"' in page and "out this week" not in page
    data = {"title": "For next week", "pillar_id": topic.id}
    client.post("/content/ideas", data={**data, "week": "9999-12-27"})
    client.post("/content/ideas", data={**data, "week": "nonsense"})
    assert len(posts()) == before
    client.post("/content/ideas", data={**data, "week": "2027-01-11"})
    assert len(posts()) > before and posts()[-1].scheduled_at >= datetime(2027, 1, 11)


def test_waiting_ideas_can_fill_next_week(client, demo, set_clock):
    for post in posts():
        db.session.delete(post)
    db.session.commit()
    set_clock(datetime(2027, 1, 10, 23, 30))
    assert "/content/2027-01-11/fill" in client.get(WEEK).text
    client.post("/content/2027-01-11/fill")
    assert posts()
