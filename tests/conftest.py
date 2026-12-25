import shutil
from datetime import datetime

import pytest

from juggle import create_app
from juggle.extensions import db
from juggle.models import User
from juggle.seed import COACH_EMAIL, DEMO_EMAIL, DEMO_PASSWORD, seed_demo, seed_reference_data
from juggle.services import clock

MONDAY_MORNING = datetime(2027, 1, 4, 8, 0)


@pytest.fixture
def set_clock(monkeypatch):
    def set_to(moment):
        monkeypatch.setattr(clock, "current_time", lambda _zone: moment)

    set_to(MONDAY_MORNING)
    return set_to


def make_app(path):
    return create_app({
        "TESTING": True, "SECRET_KEY": "test", "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path.as_posix()}",
    })


@pytest.fixture(scope="session")
def prepared(tmp_path_factory):
    """Seed two databases once. Every test then gets its own fresh copy."""
    folder = tmp_path_factory.mktemp("prepared")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(clock, "current_time", lambda _zone: MONDAY_MORNING)
        for name in ("empty", "demo"):
            with make_app(folder / f"{name}.db").app_context():
                db.create_all()
                seed_reference_data()
                if name == "demo":
                    seed_demo()
                db.session.remove()
                db.engine.dispose()
    return folder


@pytest.fixture
def app(request, tmp_path, prepared, set_clock):
    name = "demo" if "demo" in request.fixturenames else "empty"
    shutil.copy(prepared / f"{name}.db", tmp_path / "test.db")
    app = make_app(tmp_path / "test.db")
    with app.app_context():
        yield app
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def demo(app):
    return db.session.scalar(db.select(User).filter_by(email=DEMO_EMAIL))


@pytest.fixture
def login(app):
    def as_user(email):
        client = app.test_client()
        response = client.post("/login", data={"email": email, "password": DEMO_PASSWORD})
        assert response.status_code == 302
        return client

    return as_user


@pytest.fixture
def client(demo, login):
    return login(DEMO_EMAIL)


@pytest.fixture
def coach(demo, login):
    return login(COACH_EMAIL)
