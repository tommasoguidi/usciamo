"""Notifications to a creator's devices, and the panel as an app on the Home
Screen: which devices are kept, what is owed when an invite is opened or
answered, what a notification says and how it is delivered, the page where it
is all switched on, the manifest and the service worker. No push service is
reached: deliveries are recorded here, except in the one test that encrypts
for real against a local stand-in."""

import base64
import datetime as dt
import json
import os
import struct
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import login, make_invite, make_user
from fastapi.testclient import TestClient
from pywebpush import WebPushException
from sqlalchemy import inspect, text

from usciamo.database import engine as db_engine
from usciamo.database.models import Invite, Notification, PushSubscription, User
from usciamo.scheduler import runner
from usciamo.services import invites, notifications
from usciamo.services.notifications import PushError
from usciamo.webapp.app import app
from usciamo.webapp.templating import WEBAPP_DIR

pytestmark = pytest.mark.usefixtures("today")

STATIC = WEBAPP_DIR / "static"
PHONE = "https://fcm.googleapis.com/fcm/send/abc123"
LAPTOP = "https://updates.push.services.mozilla.com/wpush/v2/def456"
P256DH = "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM"
AUTH = "tBHItJI5svbpez7KI4CCXg"
NOW = dt.datetime(2026, 11, 29, 11, 0)


class Refused:
    """A push service's answer with this status."""

    def __init__(self, status_code: int):
        self.status_code = status_code


@pytest.fixture
def push_on(monkeypatch):
    """Notifications configured, and deliveries recorded instead of made:
    `push_on.calls` holds them, `push_on.fail` makes the next ones fail (a
    status the push service answers with, or an exception)."""

    class Push:
        calls: list[dict] = []
        fail: object = None

    Push.calls = []
    monkeypatch.setattr(notifications, "VAPID_PUBLIC_KEY", "public-key")
    monkeypatch.setattr(notifications, "VAPID_PRIVATE_KEY", "private-key")
    monkeypatch.setattr(notifications, "VAPID_SUBJECT", "https://usciamo.example")

    def webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl, timeout):
        if isinstance(Push.fail, int):
            raise WebPushException("refused", response=Refused(Push.fail))
        if isinstance(Push.fail, Exception):
            raise Push.fail
        # The claims as they arrived. Then, as the real one does, the endpoint's
        # own audience is written into the dict it was given.
        Push.calls.append({"endpoint": subscription_info["endpoint"], "claims": dict(vapid_claims), **json.loads(data)})
        vapid_claims["aud"] = subscription_info["endpoint"].split("/", 3)[2]

    monkeypatch.setattr(notifications, "webpush", webpush)
    return Push


@pytest.fixture
def alice(client, db):
    user = make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    return user


@pytest.fixture
def guest():
    """The recipient: a browser of their own, with no session."""
    with TestClient(app) as browser:
        yield browser


def device(db, user, endpoint=PHONE) -> PushSubscription:
    sub = notifications.subscribe(db, user, endpoint, P256DH, AUTH, "Mozilla/5.0 (Linux; Android 15)")
    db.commit()
    return sub


def owed(db) -> list[tuple[int, str]]:
    db.expire_all()
    return [(note.invite_id, note.kind) for note in db.query(Notification).order_by(Notification.id)]


def send(db, now=NOW) -> int:
    sent = notifications.send_pending(db, now)
    db.commit()
    return sent


def yes(invite, **changes) -> dict:
    return {"answer": "yes", "slot_id": f"s{invite.slots[0].id}", "option_id": f"o{invite.options[0].id}", **changes}


# --- Devices ---


@pytest.mark.parametrize(
    "endpoint",
    [
        PHONE,
        LAPTOP,
        "https://web.push.apple.com/QGa1b2c3",
        "https://wns2-par02p.notify.windows.com/w/?token=abc",
        "https://android.googleapis.com/gcm/send/abc",
    ],
)
def test_the_push_services_of_the_browsers_are_accepted(db, endpoint):
    assert device(db, make_user(db), endpoint).endpoint == endpoint


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/abc",
        "https://example.com/push/1",
        "https://127.0.0.1/push",
        "https://169.254.169.254/latest/meta-data",
        "https://fcm.googleapis.com.example.com/x",
        "https://evilpush.apple.com/x",
        "https://user:secret@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com/" + "x" * 2100,
        "not an address",
        None,
    ],
)
def test_no_other_address_is_one_this_server_will_write_to(db, endpoint):
    with pytest.raises(PushError) as refused:
        notifications.subscribe(db, make_user(db), endpoint, P256DH, AUTH)
    assert refused.value.code == "endpoint"


def test_keys_that_are_not_keys_are_refused(db):
    user = make_user(db)
    for p256dh, auth in ((P256DH, ""), ("<script>", AUTH), (P256DH, None), ("a" * 300, AUTH)):
        with pytest.raises(PushError) as refused:
            notifications.subscribe(db, user, PHONE, p256dh, auth)
        assert refused.value.code == "keys"


def test_a_device_follows_the_account_that_subscribed_it_last(db):
    alice, bob = make_user(db, username="alice"), make_user(db, username="bob")
    first = device(db, alice)
    assert (first.device, first.user_id) == ("Android", alice.id)
    # The same browser, another account: one row, now Bob's.
    notifications.subscribe(db, bob, PHONE, P256DH, "another-auth-secret-xx", "Mozilla/5.0 (iPhone)")
    db.commit()
    only = db.query(PushSubscription).one()
    assert (only.user_id, only.auth, only.device) == (bob.id, "another-auth-secret-xx", "iPhone")
    # Unsubscribing is for one's own devices.
    notifications.unsubscribe(db, alice, PHONE)
    assert db.query(PushSubscription).count() == 1
    notifications.unsubscribe(db, bob, PHONE)
    assert db.query(PushSubscription).count() == 0


def test_past_ten_devices_the_oldest_goes(db):
    user = make_user(db)
    for n in range(notifications.MAX_DEVICES + 2):
        device(db, user, f"{PHONE}-{n}")
    kept = [sub.endpoint for sub in notifications.devices(db, user)]
    assert len(kept) == notifications.MAX_DEVICES and kept[0] == f"{PHONE}-2" and kept[-1] == f"{PHONE}-11"


# --- What is owed ---


def test_nothing_is_owed_without_keys_a_device_or_the_switch(db, monkeypatch, push_on):
    user = make_user(db)
    invite = make_invite(db, user, published=True)
    notifications.owe(db, invite, "opened")
    assert owed(db) == []  # no device
    device(db, user)
    user.notify_opened = False
    notifications.owe(db, invite, "opened")
    assert owed(db) == []  # switched off
    notifications.owe(db, invite, "answered")
    db.commit()
    assert owed(db) == [(invite.id, "answered")]
    user.notify_opened, user.notify_answered = True, False
    notifications.owe(db, invite, "changed")
    notifications.owe(db, invite, "opened")
    db.commit()
    assert owed(db) == [(invite.id, "answered"), (invite.id, "opened")]
    # Without keys on the server nothing is noted at all.
    monkeypatch.setattr(notifications, "VAPID_PRIVATE_KEY", "")
    other = make_invite(db, user, published=True)
    notifications.owe(db, other, "opened")
    db.commit()
    assert len(owed(db)) == 2


def test_every_opening_is_owed_but_not_a_reload_nor_the_creators_own_look(client, guest, db, alice, push_on):
    device(db, alice)
    invite = make_invite(db, alice, published=True)
    # The creator's preview records nothing, so it owes nothing.
    assert client.post(f"/i/{invite.token}/seen").status_code == 204
    assert owed(db) == []
    assert guest.post(f"/i/{invite.token}/seen").status_code == 204
    assert guest.post(f"/i/{invite.token}/seen").status_code == 204
    assert owed(db) == [(invite.id, "opened")]
    assert send(db) == 1 and owed(db) == []
    # Drawn again right away, a reload: the same visit.
    guest.post(f"/i/{invite.token}/seen")
    assert owed(db) == []

    def later():
        db.expire_all()
        db.get(Invite, invite.id).last_opened_at -= invites.REOPEN_QUIET
        db.commit()

    # Back after a while: an opening the creator hears of, every time.
    for _ in range(2):
        later()
        guest.post(f"/i/{invite.token}/seen")
        guest.post(f"/i/{invite.token}/seen")
        assert owed(db) == [(invite.id, "reopened")]
        assert send(db) == 1
    assert [call["title"] for call in push_on.calls] == [
        "Giulia ha aperto l'invito", "Giulia ha riaperto l'invito", "Giulia ha riaperto l'invito",
    ]
    # In the tray a new opening takes the place of the one before.
    assert {call["tag"] for call in push_on.calls} == {f"invite-{invite.id}-opened"}
    # With the switch off no opening is owed, the first included.
    db.get(User, alice.id).notify_opened = False
    db.commit()
    later()
    guest.post(f"/i/{invite.token}/seen")
    assert owed(db) == []


def test_a_dodge_before_the_page_said_seen_counts_as_the_opening(guest, db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    assert guest.post(f"/i/{invite.token}/dodge", json={"count": 1}).status_code == 204
    assert owed(db) == [(invite.id, "opened")]
    send(db)
    # Only the first: a dodge long into a visit is not a new opening.
    db.expire_all()
    db.get(Invite, invite.id).last_opened_at -= invites.REOPEN_QUIET
    db.commit()
    guest.post(f"/i/{invite.token}/dodge", json={"count": 2})
    assert owed(db) == []


def test_an_answer_is_owed_and_a_different_one_is_a_change(guest, db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    assert guest.post(f"/i/{invite.token}/answer", json=yes(invite)).status_code == 204
    # The answer alone: "opened" would say nothing next to it.
    assert owed(db) == [(invite.id, "answered")]
    assert send(db) == 1
    # The same answer sent again is not news.
    guest.post(f"/i/{invite.token}/answer", json=yes(invite))
    assert owed(db) == []
    guest.post(f"/i/{invite.token}/answer", json={"answer": "no"})
    assert owed(db) == [(invite.id, "changed")]
    # One note waits per invite: a third answer before it is sent adds none.
    guest.post(f"/i/{invite.token}/answer", json=yes(invite, note="ci ho ripensato"))
    assert owed(db) == [(invite.id, "changed")]
    assert send(db) == 1
    assert [call["title"] for call in push_on.calls] == ["Giulia ha risposto!", "Giulia ha cambiato risposta"]
    # An answer that is refused owes nothing.
    assert guest.post(f"/i/{invite.token}/answer", json={"answer": "boh"}).status_code == 422
    assert owed(db) == []


def test_a_notification_names_who_and_what_happened_never_the_answer(db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True, answer="no")
    for kind in ("opened", "reopened", "answered", "changed"):
        payload = notifications.payload_for(kind, invite)
        assert payload["title"].startswith("Giulia ") and payload["url"] == f"/invites/{invite.id}"
        said = (payload["title"] + payload["body"]).lower()
        assert " no" not in said and "sì" not in said and "forse" not in said, payload
    # The answer and its change share a tag: the second takes the first one's place.
    tags = [notifications.payload_for(kind, invite)["tag"] for kind in ("opened", "answered", "changed")]
    assert tags == [f"invite-{invite.id}-opened", f"invite-{invite.id}-answer", f"invite-{invite.id}-answer"]
    assert notifications.payload_for("opened", Invite(id=7))["title"].startswith("Qualcuno ")


def test_a_device_turned_away_is_owed_once_in_a_while(guest, db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    link = f"/i/{invite.token}"
    guest.post(f"{link}/seen")
    assert send(db) == 1 and owed(db) == []
    with TestClient(app) as stranger:
        # Fetching the notice is what a link preview does too: only the knock counts.
        assert stranger.get(link).status_code == 403
        assert owed(db) == []
        stranger.post(f"{link}/knock")
        stranger.post(f"{link}/knock")
        assert owed(db) == [(invite.id, "turned_away")]
        assert send(db) == 1
        sent = push_on.calls[-1]
        assert sent["title"] == "Invito per Giulia: qualcun altro ha provato ad aprirlo"
        assert "puoi sbloccarlo" in sent["body"] and sent["url"] == f"/invites/{invite.id}"
        assert sent["tag"] == f"invite-{invite.id}-device"
        # Knocking again right away is not news; after a quiet while it is.
        stranger.post(f"{link}/knock")
        assert owed(db) == []
        db.expire_all()
        db.get(Invite, invite.id).turned_away_at -= invites.TURNED_AWAY_QUIET
        db.commit()
        stranger.post(f"{link}/knock")
        assert owed(db) == [(invite.id, "turned_away")]
        send(db)
        # With its switch off the knock is still noted on the invite, and nothing is owed.
        user = db.get(User, user.id)
        user.notify_turned_away = False
        db.get(Invite, invite.id).turned_away_at = None
        db.commit()
        stranger.post(f"{link}/knock")
        assert owed(db) == []
        db.expire_all()
        assert db.get(Invite, invite.id).turned_away_at is not None


def test_a_knock_is_not_sent_once_the_invite_is_untied_and_hides_no_opening(db, push_on):
    user = make_user(db)
    device(db, user)
    invite, other = make_invite(db, user, published=True), make_invite(db, user, published=True)
    invites.tie_to_device(invite)
    for target, kind in ((invite, "opened"), (invite, "turned_away"), (other, "turned_away")):
        notifications.owe(db, target, kind)
    db.commit()
    assert owed(db) == [(invite.id, "opened"), (invite.id, "turned_away"), (other.id, "turned_away")]
    # The other invite is held by nobody (any more): there is nobody to let in.
    assert send(db) == 2 and owed(db) == []
    assert [call["title"] for call in push_on.calls] == [
        "Giulia ha aperto l'invito",
        "Invito per Giulia: qualcun altro ha provato ad aprirlo",
    ]


# --- Sending ---


def test_what_is_owed_reaches_every_device_and_is_then_forgotten(db, push_on):
    user = make_user(db)
    device(db, user)
    device(db, user, LAPTOP)
    invite = make_invite(db, user, published=True)
    notifications.owe(db, invite, "answered")
    db.commit()
    assert send(db) == 1
    assert [call["endpoint"] for call in push_on.calls] == [PHONE, LAPTOP]
    assert push_on.calls[0]["title"] == "Giulia ha risposto!"
    assert owed(db) == [] and send(db) == 0
    assert all(sub.last_success_at == NOW for sub in notifications.devices(db, user))
    # Each delivery starts from claims of its own: the library writes one
    # service's audience into them, which must not reach the next.
    assert push_on.calls[1]["claims"] == {"sub": "https://usciamo.example"}


def test_opened_is_not_sent_when_the_answer_is_waiting_too(db, push_on):
    user = make_user(db)
    device(db, user)
    invite, other = make_invite(db, user, published=True), make_invite(db, user, published=True)
    for target, kind in ((invite, "opened"), (other, "opened"), (invite, "answered")):
        notifications.owe(db, target, kind)
    db.commit()
    assert send(db) == 2
    assert sorted((call["url"], call["title"]) for call in push_on.calls) == sorted(
        [(f"/invites/{other.id}", "Giulia ha aperto l'invito"), (f"/invites/{invite.id}", "Giulia ha risposto!")]
    )
    assert owed(db) == []
    # The same for coming back to it and changing the answer in one go.
    for kind in ("reopened", "changed"):
        notifications.owe(db, invite, kind)
    db.commit()
    assert send(db) == 1 and push_on.calls[-1]["title"] == "Giulia ha cambiato risposta"
    assert owed(db) == []


def test_a_device_that_is_gone_is_forgotten(db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    notifications.owe(db, invite, "opened")
    db.commit()
    push_on.fail = 410
    assert send(db) == 0
    # No device left: the note goes with it, there is nobody to tell.
    assert db.query(PushSubscription).count() == 0 and owed(db) == []


def test_a_delivery_that_fails_waits_and_is_tried_again_then_dropped(db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    notifications.owe(db, invite, "opened")
    db.commit()
    push_on.fail = 503
    assert send(db, NOW) == 0 and owed(db) == [(invite.id, "opened")]
    # Too soon: the push service is not asked again yet.
    push_on.fail = None
    assert send(db, NOW + dt.timedelta(seconds=10)) == 0 and push_on.calls == []
    assert send(db, NOW + dt.timedelta(seconds=31)) == 1 and owed(db) == []
    assert db.query(PushSubscription).count() == 1

    # A service that never accepts: after the last wait the note is dropped.
    notifications.owe(db, invite, "answered")
    db.commit()
    push_on.fail = OSError("no route")
    moment = NOW
    for wait in (dt.timedelta(0), *notifications.RETRY_AFTER):
        moment += wait + dt.timedelta(seconds=1)
        assert send(db, moment) == 0
    assert owed(db) == []


def test_old_news_is_dropped(db, push_on):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    db.add(Notification(user_id=user.id, invite_id=invite.id, kind="opened", created_at=NOW - dt.timedelta(days=2)))
    db.commit()
    assert send(db) == 0 and owed(db) == [] and push_on.calls == []


def test_an_invite_takes_what_was_owed_about_it_when_it_is_deleted(client, db, alice, push_on):
    device(db, alice)
    invite = make_invite(db, alice, published=True)
    notifications.owe(db, invite, "opened")
    db.commit()
    client.post(f"/invites/{invite.id}/delete")
    assert owed(db) == []


def test_the_scheduler_delivers_and_survives_a_bad_run(db, push_on, monkeypatch):
    user = make_user(db)
    device(db, user)
    invite = make_invite(db, user, published=True)
    notifications.owe(db, invite, "opened")
    db.commit()
    runner.run_notifications()
    assert len(push_on.calls) == 1 and owed(db) == []
    monkeypatch.setattr(notifications, "send_pending", lambda db: 1 / 0)
    runner.run_notifications()  # logged, not raised: the loop goes on


def test_real_encryption_against_a_local_push_service(db, monkeypatch, capsys):
    """Nothing made up here but the push service: real VAPID keys from the
    command line, a real device key pair, and a local server standing in for
    Apple's or Google's."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from usciamo import cli

    assert cli.main(["vapid-keys"]) == 0
    keys = dict(line.split("=", 1) for line in capsys.readouterr().out.split())
    monkeypatch.setattr(notifications, "VAPID_PUBLIC_KEY", keys["VAPID_PUBLIC_KEY"])
    monkeypatch.setattr(notifications, "VAPID_PRIVATE_KEY", keys["VAPID_PRIVATE_KEY"])
    monkeypatch.setattr(notifications, "VAPID_SUBJECT", "https://usciamo.example")
    received = {}

    class PushService(BaseHTTPRequestHandler):
        def do_POST(self):
            received["headers"] = {name.lower(): value for name, value in self.headers.items()}
            received["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), PushService)
    threading.Thread(target=server.handle_request, daemon=True).start()

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    device_key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    user = make_user(db)
    # Straight into the table: subscribe() would refuse an address like this one.
    db.add(PushSubscription(
        user_id=user.id, endpoint=f"http://127.0.0.1:{server.server_port}/push/1",
        p256dh=b64(device_key), auth=b64(os.urandom(16)),
    ))
    db.commit()
    assert notifications.deliver(db, user.id, notifications.test_payload()) is True
    server.server_close()
    assert received["headers"]["content-encoding"] == "aes128gcm"
    assert received["headers"]["authorization"].startswith("vapid t=")
    assert keys["VAPID_PUBLIC_KEY"] in received["headers"]["authorization"]
    assert received["headers"]["ttl"] == str(notifications.TTL_SECONDS)
    assert b"Notifiche attive" not in received["body"]  # encrypted on the wire


# --- The page, and what its script calls ---


def test_without_keys_the_page_says_notifications_are_off(client, db, alice):
    page = client.get("/settings/notifications").text
    assert "non sono ancora attive" in page and 'id="push-on"' not in page
    assert "usciamo-admin vapid-keys" not in page  # a hint for admins only
    assert client.post("/notifications/subscribe", json={"endpoint": PHONE, "keys": {"p256dh": P256DH, "auth": AUTH}}).status_code == 503
    assert client.post("/notifications/test").json()["ok"] is False
    # And nothing in the other pages speaks of them.
    invite = make_invite(db, alice, published=True)
    assert "push-nudge" not in client.get(f"/invites/{invite.id}").text
    assert "/notifications/subscribe" not in client.get("/").text


def test_subscribing_trying_choosing_and_unsubscribing(client, db, alice, push_on):
    page = client.get("/settings/notifications").text
    assert 'var KEY = "public-key";' in page and 'id="push-on"' in page
    assert "Dispositivi con le notifiche attive" not in page
    assert "spente" in client.get("/settings").text

    body = {"endpoint": PHONE, "expirationTime": None, "keys": {"p256dh": P256DH, "auth": AUTH}}
    resp = client.post("/notifications/subscribe", json=body, headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"})
    assert resp.status_code == 204
    sub = db.query(PushSubscription).one()
    assert (sub.user_id, sub.endpoint, sub.device) == (alice.id, PHONE, "iPhone")
    page = client.get("/settings/notifications").text
    assert "Dispositivi con le notifiche attive" in page and "iPhone" in page
    assert "1 dispositivo" in client.get("/settings").text

    assert client.post("/notifications/test").json() == {"ok": True}
    assert push_on.calls[0]["title"] == "Notifiche attive" and push_on.calls[0]["url"] == "/settings/notifications"
    push_on.fail = 503
    assert client.post("/notifications/test").json()["ok"] is False

    # Every kind is on until switched off; each switch saves them all together.
    assert page.count("data-pref") >= 3 and page.count(" checked") == 3
    prefs = {"opened": "0", "answered": "1", "turned_away": "0"}
    assert client.post("/settings/notifications/prefs", data=prefs).status_code == 204
    db.expire_all()
    user = db.get(User, alice.id)
    assert (user.notify_opened, user.notify_answered, user.notify_turned_away) == (False, True, False)
    assert client.get("/settings/notifications").text.count(" checked") == 1

    refused = client.post("/notifications/subscribe", json={"endpoint": "https://example.com/x", "keys": {"p256dh": P256DH, "auth": AUTH}})
    assert (refused.status_code, refused.json()) == (422, {"error": "endpoint"})
    assert client.post("/notifications/unsubscribe", json={"endpoint": PHONE}).status_code == 204
    assert db.query(PushSubscription).count() == 0
    assert client.post("/notifications/test").json()["ok"] is False


def test_what_the_scripts_call_needs_a_session(guest, db, push_on):
    body = {"endpoint": PHONE, "keys": {"p256dh": P256DH, "auth": AUTH}}
    # A 401 a script can tell, not the login page with a 200.
    assert guest.post("/notifications/subscribe", json=body, follow_redirects=False).status_code == 401
    assert guest.post("/notifications/unsubscribe", json={"endpoint": PHONE}, follow_redirects=False).status_code == 401
    assert guest.post("/notifications/test", follow_redirects=False).status_code == 401
    assert guest.get("/settings/notifications", follow_redirects=False).headers["location"] == "/login"
    assert guest.post("/settings/notifications/prefs", follow_redirects=False).headers["location"] == "/login"
    assert db.query(PushSubscription).count() == 0


def test_a_device_that_logs_out_is_no_longer_notified(client, db, alice, push_on):
    device(db, alice)
    device(db, alice, LAPTOP)
    assert 'name="endpoint" id="logout-endpoint"' in client.get("/settings").text
    client.post("/logout", data={"endpoint": PHONE}, follow_redirects=False)
    assert [sub.endpoint for sub in db.query(PushSubscription)] == [LAPTOP]
    # Logged out, the same request removes nothing: it names no account.
    client.post("/logout", data={"endpoint": LAPTOP}, follow_redirects=False)
    assert db.query(PushSubscription).count() == 1


def test_a_new_password_or_esci_ovunque_forgets_every_device(client, db, alice, push_on):
    device(db, alice)
    device(db, alice, LAPTOP)
    client.post(
        "/account/password",
        data={"current_password": "testpass123", "new_password": "nuova-password", "confirm_password": "nuova-password"},
    )
    assert db.query(PushSubscription).count() == 0
    # This browser is still logged in: its next visit of the list brings it back.
    assert "/notifications/subscribe" in client.get("/").text
    device(db, alice)
    client.post("/logout/all", follow_redirects=False)
    assert db.query(PushSubscription).count() == 0


def test_deleting_the_account_removes_devices_and_what_was_owed(client, db, alice, push_on):
    device(db, alice)
    invite = make_invite(db, alice, published=True)
    notifications.owe(db, invite, "opened")
    db.commit()
    client.post("/account/delete", data={"password": "testpass123"}, follow_redirects=False)
    assert db.query(User).count() == 0
    assert db.query(PushSubscription).count() == 0 and db.query(Notification).count() == 0


def test_a_waiting_invite_offers_the_notifications(client, db, alice, push_on):
    waiting = make_invite(db, alice, published=True)
    answered = make_invite(db, alice, answer="yes")
    assert 'id="push-nudge" hidden' in client.get(f"/invites/{waiting.id}").text
    assert "push-nudge" not in client.get(f"/invites/{answered.id}").text


# --- The app on the Home Screen ---


def png_size(path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    return struct.unpack(">II", data[16:24])


def test_the_manifest_is_public_and_points_at_real_icons(guest):
    resp = guest.get("/manifest.webmanifest")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/manifest+json")
    manifest = resp.json()
    assert (manifest["start_url"], manifest["scope"], manifest["display"]) == ("/", "/", "standalone")
    purposes = set()
    for icon in manifest["icons"]:
        width, height = (int(side) for side in icon["sizes"].split("x"))
        assert png_size(STATIC / icon["src"].removeprefix("/static/")) == (width, height), icon["src"]
        assert guest.get(icon["src"]).headers["content-type"] == "image/png"
        purposes.add(icon.get("purpose", "any"))
    # Android wants both kinds; an iPhone takes its own, 180 px a side.
    assert purposes == {"any", "maskable"}
    assert png_size(STATIC / "icons" / "apple-touch-icon.png") == (180, 180)
    assert png_size(STATIC / "icons" / "badge-96.png") == (96, 96)


def test_the_service_worker_is_at_the_root_never_cached_and_only_notifies(guest):
    resp = guest.get("/sw.js")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/javascript")
    assert resp.headers["cache-control"] == "no-cache"
    code = "\n".join(line for line in resp.text.splitlines() if not line.lstrip().startswith("//"))
    assert 'addEventListener("push"' in code and "showNotification" in code
    assert 'addEventListener("notificationclick"' in code
    # It stands between no page and the network: the recipients' pages least of all.
    assert "fetch" not in code and "caches" not in code
    for icon in ("icon-192.png", "badge-96.png"):
        assert f"/static/icons/{icon}" in code and (STATIC / "icons" / icon).is_file()


def test_every_page_links_the_app_but_only_a_creator_gets_the_worker(client, guest, db):
    for path in ("/login", "/privacy"):
        page = guest.get(path).text
        assert '<link rel="manifest" href="/manifest.webmanifest">' in page, path
        assert 'href="/static/icons/apple-touch-icon.png"' in page
        assert "serviceWorker" not in page, path
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    assert 'navigator.serviceWorker.register("/sw.js")' in client.get("/").text
    assert 'id="install-hint"' in client.get("/settings").text


def test_a_recipients_page_carries_nothing_of_the_app(guest, db):
    invite = make_invite(db, make_user(db), published=True)
    page = guest.get(f"/i/{invite.token}").text
    assert "serviceWorker" not in page and "manifest" not in page


def test_privacy_says_what_notifications_keep_and_carry(guest):
    page = guest.get("/privacy").text
    for words in ("Notifiche", "dispositivo per dispositivo", "Apple, Google, Mozilla o Microsoft", "mai la risposta"):
        assert words in page, words


def test_the_migration_adds_the_notification_switches():
    columns = ("notify_opened", "notify_answered", "notify_turned_away")
    with db_engine.engine.begin() as connection:
        connection.execute(text("INSERT INTO users (username, hashed_password, is_admin, session_version) VALUES ('old', 'x', 0, 0)"))
        for column in columns:
            connection.execute(text(f"ALTER TABLE users DROP COLUMN {column}"))
    assert not set(columns) & {c["name"] for c in inspect(db_engine.engine).get_columns("users")}
    db_engine._run_migrations()
    db_engine._run_migrations()  # running it again finds nothing to do
    assert set(columns) <= {c["name"] for c in inspect(db_engine.engine).get_columns("users")}
    # Who was there before has them all on.
    with db_engine.engine.begin() as connection:
        switches = connection.execute(text(f"SELECT {', '.join(columns)} FROM users")).one()
        assert switches == (1, 1, 1)
