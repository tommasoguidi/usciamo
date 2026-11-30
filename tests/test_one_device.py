"""One device per invite: the first browser whose page reports on an invite
holds it, any other gets a notice and none of the invite, and the creator can
untie it for the next browser that comes."""

import base64
import datetime as dt
import hashlib
import re

import pytest
from conftest import login, make_invite, make_user
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from usciamo.database import engine as db_engine
from usciamo.database.models import Invite
from usciamo.landing import routes
from usciamo.services import invites
from usciamo.webapp.app import app

pytestmark = pytest.mark.usefixtures("today")

COOKIE = "usciamo_device"


@pytest.fixture
def other():
    """A second browser, with none of the first one's cookies."""
    with TestClient(app) as browser:
        yield browser


@pytest.fixture
def invite(db):
    return make_invite(db, make_user(db), published=True)


def fresh(db, invite) -> Invite:
    db.expire_all()
    return db.get(Invite, invite.id)


def yes(invite) -> dict:
    return {"answer": "yes", "slot_id": f"s{invite.slots[0].id}", "option_id": f"o{invite.options[0].id}"}


def key_left(resp) -> str | None:
    """The key a response leaves in the browser, if it leaves one."""
    found = re.match(rf"{COOKIE}=([^;]+)", resp.headers.get("set-cookie", ""))
    return found.group(1) if found else None


# --- The first browser ---


def test_opening_the_link_ties_nothing_the_pages_report_does(client, db, invite):
    link = f"/i/{invite.token}"
    # What a link preview does, and a page that never got to draw.
    for resp in (client.get(link), client.get(f"{link}/data")):
        assert resp.status_code == 200 and "set-cookie" not in resp.headers
    assert not fresh(db, invite).is_tied

    resp = client.post(f"{link}/seen")
    key = key_left(resp)
    assert resp.status_code == 204 and key and len(key) >= 40
    cookie = resp.headers["set-cookie"]
    # For this invite's addresses only, out of reach of scripts, for as long as browsers keep one.
    assert f"Path={link};" in cookie + ";" and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert f"Max-Age={400 * 24 * 3600}" in cookie
    # The app keeps a print of the key, not the key.
    stored = fresh(db, invite).device_key_hash
    assert stored == hashlib.sha256(key.encode()).hexdigest() and key not in stored


def test_the_browser_that_holds_the_invite_keeps_opening_it(client, db, invite):
    link = f"/i/{invite.token}"
    key = key_left(client.post(f"{link}/seen"))
    shell = client.get(link)
    # Coming back renews the same key.
    assert shell.status_code == 200 and key_left(shell) == key
    assert client.get(f"{link}/data").json()["mode"] == "live"
    for resp in (
        client.post(f"{link}/seen"),
        client.post(f"{link}/dodge", json={"count": 1}),
        client.post(f"{link}/answer", json=yes(invite)),
    ):
        assert resp.status_code == 204 and "set-cookie" not in resp.headers
    assert fresh(db, invite).status == "yes"


@pytest.mark.parametrize("report", ["dodge", "answer"])
def test_any_report_ties_an_invite_whose_seen_was_lost(client, other, db, invite, report):
    body = {"count": 1} if report == "dodge" else yes(invite)
    resp = client.post(f"/i/{invite.token}/{report}", json=body)
    assert resp.status_code == 204 and key_left(resp)
    assert fresh(db, invite).is_tied
    assert other.get(f"/i/{invite.token}").status_code == 403


# --- Any other browser ---


def test_another_browser_gets_a_notice_and_none_of_the_invite(client, other, db, invite):
    link = f"/i/{invite.token}"
    client.post(f"{link}/seen")

    resp = other.get(link)
    assert resp.status_code == 403
    page = resp.text
    assert "Pussa via!" in page and "Questo invito non è per te." in page
    # Nothing of the invite, not even where its template lives.
    for spoiler in ("Giulia", "Ale", "/t/", "starter", "data-go", "og:", "description"):
        assert spoiler not in page, spoiler
    assert "<title></title>" in page and "Torna a usciamo" not in page
    assert resp.headers["cache-control"] == "no-store" and "set-cookie" not in resp.headers
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"

    refused = (
        other.get(f"{link}/data"),
        other.post(f"{link}/seen"),
        other.post(f"{link}/dodge", json={"count": 3}),
        other.post(f"{link}/answer", json=yes(invite)),
    )
    for resp in refused:
        assert (resp.status_code, resp.json()) == (403, {"error": "not_yours"}), resp.request.url
        assert "set-cookie" not in resp.headers
    stored = fresh(db, invite)
    assert stored.status == "seen" and stored.no_attempts == 0 and stored.response is None


@pytest.mark.parametrize("guess", ["", "guess", "a" * 43])
def test_a_key_that_is_not_the_invites_opens_nothing(client, other, invite, guess):
    client.post(f"/i/{invite.token}/seen")
    assert other.get(f"/i/{invite.token}", headers={"cookie": f"{COOKIE}={guess}"}).status_code == 403


def test_the_key_of_one_invite_does_not_open_another(client, other, db):
    owner = make_user(db)
    first, second = make_invite(db, owner, published=True), make_invite(db, owner, published=True)
    key = key_left(client.post(f"/i/{first.token}/seen"))
    other.post(f"/i/{second.token}/seen")
    assert client.get(f"/i/{second.token}", headers={"cookie": f"{COOKIE}={key}"}).status_code == 403


def test_the_notices_policy_allows_exactly_its_own_script(client, other, invite):
    client.post(f"/i/{invite.token}/seen")
    resp = other.get(f"/i/{invite.token}")
    script = re.search(r"<script>(.*?)</script>", resp.text, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = resp.headers["content-security-policy"]
    assert policy == routes.STRANGER_CSP
    assert f"script-src 'sha256-{digest}'" in policy and "default-src 'none'" in policy
    assert "connect-src 'self'" in policy and "img-src data:" in policy
    # The script posts to the address the server wrote next to it, once on screen.
    assert f'data-knock="/i/{invite.token}/knock"' in resp.text
    assert "document.body.dataset.knock" in script and "visibilityState" in script


def test_a_creator_who_is_kept_out_still_has_the_way_back_to_the_app(client, other, db, invite):
    client.post(f"/i/{invite.token}/seen")
    make_user(db, username="bob", password="testpass123")
    login(other, "bob", "testpass123")
    resp = other.get(f"/i/{invite.token}")
    assert resp.status_code == 403 and "Pussa via!" in resp.text and "Torna a usciamo" in resp.text


# --- The creator's own visits ---


def test_the_owners_preview_neither_takes_the_invite_nor_is_kept_out(client, other, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    login(client, "alice", "testpass123")
    link = f"/i/{invite.token}"
    for resp in (
        client.post(f"{link}/seen"),
        client.post(f"{link}/dodge", json={"count": 1}),
        client.post(f"{link}/answer", json=yes(invite)),
    ):
        assert resp.status_code == 204 and not key_left(resp)
    assert not fresh(db, invite).is_tied

    assert key_left(other.post(f"{link}/seen"))
    assert client.get(link).status_code == 200
    assert client.get(f"{link}/data").json()["mode"] == "preview"
    assert client.post(f"{link}/knock").status_code == 204
    assert fresh(db, invite).turned_away_at is None


# --- The knock ---


def test_a_knock_is_noted_only_from_a_browser_that_is_kept_out(client, other, db, invite):
    link = f"/i/{invite.token}"
    # Nobody holds the invite yet: nobody is kept out of it.
    assert other.post(f"{link}/knock").status_code == 204
    client.post(f"{link}/seen")
    # The browser that holds it does not knock.
    assert client.post(f"{link}/knock").status_code == 204
    assert fresh(db, invite).turned_away_at is None

    resp = other.post(f"{link}/knock")
    assert resp.status_code == 204 and resp.content == b"" and resp.headers["cache-control"] == "no-store"
    assert fresh(db, invite).turned_away_at is not None
    # The same answer where there is no invite: a knock tells nothing apart.
    assert other.post("/i/abcdefghijklmnop1234/knock").status_code == 204
    assert other.post("/i/x/knock").status_code == 204


def test_being_turned_away_is_news_once_in_a_while(db, invite):
    key = invites.tie_to_device(invite)
    assert key and invites.tie_to_device(invite) is None
    assert invites.admits(invite, key) and not invites.admits(invite, None) and not invites.admits(invite, "")
    assert invites.turn_away(invite) is True
    assert invites.turn_away(invite) is False
    invite.turned_away_at -= invites.TURNED_AWAY_QUIET
    assert invites.turn_away(invite) is True


# --- Untying ---


def test_the_creator_unties_the_invite_for_the_next_browser(client, other, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    link = f"/i/{invite.token}"
    with TestClient(app) as panel:
        login(panel, "alice", "testpass123")
        page = panel.get(f"/invites/{invite.id}").text
        # Not opened yet: the rule is told next to the link.
        assert 'id="device"' not in page and "Si apre da un dispositivo solo: il primo che lo apre." in page

        client.post(f"{link}/seen")
        page = panel.get(f"/invites/{invite.id}").text
        assert 'id="device"' in page and "legato al dispositivo che l'ha aperto per primo" in page
        assert "Qualcun altro ha provato" not in page and "Sblocca per un altro dispositivo" in page

        other.post(f"{link}/knock")
        page = panel.get(f"/invites/{invite.id}").text
        assert "Qualcun altro ha provato ad aprirlo." in page and "Se era Giulia" in page

        resp = panel.post(f"/invites/{invite.id}/untie", follow_redirects=False)
        assert (resp.status_code, resp.headers["location"]) == (303, f"/invites/{invite.id}")
        stored = fresh(db, invite)
        assert not stored.is_tied and stored.turned_away_at is None
        page = panel.get(f"/invites/{invite.id}").text
        assert 'id="device"' not in page and "Si apre da un dispositivo solo: il prossimo che lo apre." in page

    # The next browser to report takes it, and the one that held it is out.
    assert other.get(link).status_code == 200
    assert key_left(other.post(f"{link}/seen"))
    assert client.get(link).status_code == 403
    assert client.post(f"{link}/answer", json=yes(invite)).json() == {"error": "not_yours"}
    assert other.post(f"{link}/answer", json=yes(invite)).status_code == 204
    assert fresh(db, invite).status == "yes"


def test_only_the_owner_unties(client, other, db, invite):
    client.post(f"/i/{invite.token}/seen")
    make_user(db, username="bob", password="testpass123")
    login(other, "bob", "testpass123")
    assert other.post(f"/invites/{invite.id}/untie", follow_redirects=False).status_code == 404
    with TestClient(app) as nobody:
        assert nobody.post(f"/invites/{invite.id}/untie", follow_redirects=False).status_code in (303, 401)
    assert fresh(db, invite).is_tied


def test_a_duplicate_starts_with_no_device(db, invite):
    invites.tie_to_device(invite)
    invites.turn_away(invite)
    copy = invites.duplicate(db, invite)
    db.commit()
    assert not copy.is_tied and copy.turned_away_at is None and invite.is_tied


# --- A database made before this ---


def test_the_migration_adds_the_device_columns(db):
    old = make_invite(db, make_user(db), published=True, opened=True)
    old_id = old.id
    db.close()
    columns = ("device_key_hash", "turned_away_at", "last_opened_at")
    with db_engine.engine.begin() as connection:
        for column in columns:
            connection.execute(text(f"ALTER TABLE invites DROP COLUMN {column}"))
    assert not set(columns) & {c["name"] for c in inspect(db_engine.engine).get_columns("invites")}
    db_engine._run_migrations()
    db_engine._run_migrations()  # running it again finds nothing to do
    assert set(columns) <= {c["name"] for c in inspect(db_engine.engine).get_columns("invites")}
    # An invite opened before this is held by nobody: whoever opens it next takes it.
    with db_engine.engine.begin() as connection:
        row = connection.execute(text(f"SELECT {', '.join(columns)} FROM invites WHERE id = :id"), {"id": old_id}).one()
    assert row == (None, None, None)


def test_the_time_of_a_knock_is_shown_on_the_creators_clock(client, other, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    other.post(f"/i/{invite.token}/seen")
    invite = fresh(db, invite)
    invite.turned_away_at = dt.datetime(2026, 11, 27, 21, 14)
    db.commit()
    login(client, "alice", "testpass123")
    assert "ven 27 nov alle 22:14" in client.get(f"/invites/{invite.id}").text
