"""Shared test fixtures and factory helpers.

The environment MUST be configured before any usciamo import: config.py reads
env at import time. DATABASE_URL=sqlite:// gives a shared in-memory DB
(StaticPool in engine.py); SESSION_HTTPS_ONLY=false because TestClient talks
plain http and the cookie jar would drop Secure cookies.
"""

import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SESSION_HTTPS_ONLY"] = "false"
os.environ["ADMIN_USERNAME"] = ""
os.environ["ADMIN_PASSWORD"] = ""
os.environ["EXTRA_TEMPLATES_DIRS"] = ""
# Most tests build their invites with the starter, which creators are not offered.
os.environ["OFFER_HIDDEN_TEMPLATES"] = "true"

from datetime import date, datetime, timedelta, timezone  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from usciamo.config import TEMPLATES_DIR  # noqa: E402
from usciamo.database.engine import Base, SessionLocal, engine  # noqa: E402
from usciamo.database.models import InviteResponse, SignupCode, User  # noqa: E402
from usciamo.landing import registry  # noqa: E402
from usciamo.services import invites  # noqa: E402
from usciamo.webapp.app import app  # noqa: E402
from usciamo.webapp.auth import generate_signup_code, hash_password  # noqa: E402

# The day the invite tests live in: the sample dates below come after it.
TODAY = date(2026, 11, 29)


@pytest.fixture(autouse=True)
def clean_db():
    """Fresh tables for every test (the in-memory DB is shared via StaticPool)."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def today(monkeypatch):
    """Pin the invites' idea of today, so sample dates never slide into the past."""
    monkeypatch.setattr(invites, "today_local", lambda: TODAY)
    return TODAY


_is_day_of_rest = invites.is_day_of_rest


@pytest.fixture(autouse=True)
def working_day(monkeypatch):
    """Publishing is refused on Sundays, and TODAY is one: tests publish on any
    day they run or pin, except those that ask for `sunday`."""
    monkeypatch.setattr(invites, "is_day_of_rest", lambda: False)


@pytest.fixture
def sunday(monkeypatch, today):
    """The day of rest as the app sees it, on the pinned day."""
    assert today.weekday() == 6
    monkeypatch.setattr(invites, "is_day_of_rest", _is_day_of_rest)
    return today


def starter_template(**changes):
    """The starter's registry entry (4 dodges, gendered copy), optionally altered."""
    from dataclasses import replace

    return replace(registry.load(TEMPLATES_DIR / "_starter"), **changes)


def make_invite(db, owner, *, published=False, opened=False, answer=None, **who):
    """A complete invite for Giulia: two dates, a place and an activity, the
    starter as template. `answer` stores a response picking the first of each."""
    invite = invites.create_draft(
        db,
        owner,
        recipient_name=who.get("recipient_name", "Giulia"),
        sender_name=who.get("sender_name", "Ale"),
        message=who.get("message", "Ho una domanda per te."),
    )
    invites.set_slots(
        invite,
        [invites.parse_slot("2026-12-04", "20:30", "cena"), invites.parse_slot("2026-12-05")],
        allow_custom=True,
    )
    invites.set_options(
        invite,
        [
            invites.parse_option("place", "Aperitivo in Piazza del Campo", address="Siena"),
            invites.parse_option("activity", "Gelato e passeggiata"),
        ],
        allow_custom=True,
    )
    template = starter_template()
    invites.set_style(invite, template, gag_enabled=True, recipient_gender="f")
    if published or opened or answer:
        invites.publish(invite, template)
    if opened or answer:
        invite.first_opened_at = invite.published_at
    db.flush()
    if answer:
        invite.response = InviteResponse(answer=answer)
        if answer == "yes":
            invite.response.slot_id = invite.slots[0].id
            invite.response.option_id = invite.options[0].id
    db.commit()
    db.refresh(invite)
    return invite


def make_user(db, *, username="alice", password="testpass123", is_admin=False):
    user = User(
        username=username,
        hashed_password=hash_password(password),
        is_admin=is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def make_code(db, *, creator, code=None, age_days=0, revoked=False, used_by=None):
    signup_code = SignupCode(
        code=code or generate_signup_code(),
        created_by=creator.id,
        revoked=revoked,
        used_by=used_by,
        # Stored naive-UTC, matching SQLite's datetime('now') format.
        created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=age_days),
    )
    db.add(signup_code)
    db.commit()
    db.refresh(signup_code)
    return signup_code


def login(client, username, password):
    return client.post(
        "/login", data={"username": username, "password": password}, follow_redirects=False
    )


def signup(client, *, code, username="newuser", password="longenough1", confirm=None):
    return client.post(
        "/signup",
        data={
            "username": username,
            "password": password,
            "confirm_password": confirm if confirm is not None else password,
            "code": code,
        },
        follow_redirects=False,
    )
