"""The notifications page in a real browser, and the service worker showing a
notification. The app is the real one; the browser's push service is not there
(a headless Chrome has none), so its two calls are stood in for by the page:
what is tested is what the app's own scripts and worker do around them."""

import json
import re

import pytest
from conftest import make_invite, make_user

from usciamo.database.models import PushSubscription, User
from usciamo.services import notifications

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

ENDPOINT = "https://fcm.googleapis.com/fcm/send/browser-test"
P256DH = "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM"
AUTH = "tBHItJI5svbpez7KI4CCXg"

# The browser's side of a subscription, kept for the tab's life the way a real
# one is kept by the browser: subscribe() makes it, unsubscribe() drops it.
PUSH_SERVICE = """
(() => {
  if (!("PushManager" in window)) return;
  const make = () => ({
    endpoint: "%s",
    toJSON() { return { endpoint: this.endpoint, expirationTime: null, keys: { p256dh: "%s", auth: "%s" } }; },
    unsubscribe() { sessionStorage.removeItem("subscribed"); return Promise.resolve(true); },
  });
  PushManager.prototype.getSubscription = () => Promise.resolve(sessionStorage.getItem("subscribed") ? make() : null);
  PushManager.prototype.subscribe = (options) => {
    sessionStorage.setItem("subscribed", String(options.userVisibleOnly) + ":" + new Uint8Array(options.applicationServerKey).length);
    return Promise.resolve(make());
  };
})();
""" % (ENDPOINT, P256DH, AUTH)


@pytest.fixture
def push(monkeypatch):
    """Notifications configured, with deliveries recorded instead of made."""
    sent = []
    # A real public key's shape: 65 bytes, as the browser wants it.
    monkeypatch.setattr(notifications, "VAPID_PUBLIC_KEY", P256DH)
    monkeypatch.setattr(notifications, "VAPID_PRIVATE_KEY", "private-key")
    monkeypatch.setattr(notifications, "VAPID_SUBJECT", "https://usciamo.example")
    monkeypatch.setattr(
        notifications, "webpush",
        lambda subscription_info, data, **rest: sent.append({"endpoint": subscription_info["endpoint"], **json.loads(data)}),
    )
    return sent


@pytest.fixture
def logged_in(panel, phone, db, push):
    """A page of Alice's, logged in, in a browser that grants notifications."""
    make_user(db)

    def log_in(page):
        page.goto(f"{panel.url}/login")
        page.locator("[name=username]").fill("alice")
        page.locator("[name=password]").fill("testpass123")
        page.locator("button[type=submit]").tap()
        page.wait_for_url(f"{panel.url}/")

    page = phone(f"{panel.url}/login")
    page.context.grant_permissions(["notifications"], origin=panel.url)
    page.add_init_script(PUSH_SERVICE)
    log_in(page)
    page.base = panel.url
    page.log_in = lambda: log_in(page)
    return page


def devices(db) -> list[str]:
    db.expire_all()
    return [sub.endpoint for sub in db.query(PushSubscription)]


def wait_for(check, page, what: str):
    for _ in range(60):
        if check():
            return
        page.wait_for_timeout(50)
    raise AssertionError(what)


def test_notifications_are_switched_on_tried_and_off(logged_in, db, push):
    page = logged_in
    invite = make_invite(db, db.query(User).one(), published=True)
    # A waiting invite says they exist, on a device that does not have them.
    page.goto(f"{page.base}/invites/{invite.id}")
    expect(page.locator("#push-nudge")).to_be_visible()
    page.locator("#push-nudge a").tap()
    page.wait_for_url(re.compile(r"/settings/notifications$"))

    state = page.locator("#push-state")
    expect(state).to_contain_text("Spente su questo dispositivo")
    expect(page.locator("#push-test")).to_be_hidden()
    expect(page.locator("#push-off")).to_be_hidden()
    assert devices(db) == []

    page.locator("#push-on").tap()
    expect(state).to_contain_text("Attive")
    expect(page.locator("#push-on")).to_be_hidden()
    assert devices(db) == [ENDPOINT]
    # The browser was asked for visible notifications only, with the server's key (65 bytes).
    assert page.evaluate("sessionStorage.getItem('subscribed')") == "true:65"

    page.locator("#push-test").tap()
    expect(page.locator("#push-msg")).to_contain_text("Inviata")
    assert [(call["endpoint"], call["title"]) for call in push] == [(ENDPOINT, "Notifiche attive")]

    # Each switch saves at once.
    page.locator("input[name=opened]").uncheck()
    expect(page.locator("#prefs-saved")).to_be_visible()
    wait_for(lambda: (db.expire_all(), db.query(User).one().notify_opened)[1] is False, page, "the switch was not saved")
    assert db.query(User).one().notify_answered is True

    # Back later: still on, the device is listed, the invite no longer offers them.
    page.reload()
    expect(state).to_contain_text("Attive")
    expect(page.locator("main")).to_contain_text("Dispositivi con le notifiche attive")
    page.goto(f"{page.base}/invites/{invite.id}")
    page.wait_for_timeout(300)
    expect(page.locator("#push-nudge")).to_be_hidden()

    page.goto(f"{page.base}/settings/notifications")
    page.locator("#push-off").tap()
    expect(state).to_contain_text("Spente su questo dispositivo")
    assert devices(db) == []
    assert page.evaluate("sessionStorage.getItem('subscribed')") is None
    assert page.problems == []


def test_a_device_stops_at_logout_and_starts_again_at_login(logged_in, db, push):
    page = logged_in
    page.goto(f"{page.base}/settings/notifications")
    page.locator("#push-on").tap()
    expect(page.locator("#push-state")).to_contain_text("Attive")
    assert devices(db) == [ENDPOINT]

    page.goto(f"{page.base}/settings")
    expect(page.locator("#logout-endpoint")).to_have_value(ENDPOINT)
    page.locator("form[action='/logout'] button").tap()
    page.wait_for_url(re.compile(r"/login$"))
    assert devices(db) == []
    # The browser kept its subscription: logging in again is enough.
    page.log_in()
    wait_for(lambda: devices(db) == [ENDPOINT], page, "the device did not come back after the login")
    assert page.problems == []


def test_a_refusal_is_said_and_leaves_nothing_behind(logged_in, db, push, monkeypatch):
    page = logged_in
    monkeypatch.setattr(notifications, "PUSH_HOSTS", ("push.example",))
    page.goto(f"{page.base}/settings/notifications")
    page.locator("#push-on").tap()
    expect(page.locator("#push-msg")).to_contain_text("un servizio di notifiche che usciamo non conosce")
    expect(page.locator("#push-state")).to_contain_text("Spente")
    # Refused by the server, the browser is not left subscribed to nothing.
    assert devices(db) == [] and page.evaluate("sessionStorage.getItem('subscribed')") is None


def test_the_worker_shows_what_the_server_pushes(logged_in, db, push):
    """The real sw.js, handed a push the way Chrome's own push service would."""
    page = logged_in
    session = page.context.new_cdp_session(page)
    registrations = []
    session.on("ServiceWorker.workerRegistrationUpdated", lambda event: registrations.extend(event["registrations"]))
    session.send("ServiceWorker.enable")
    page.goto(f"{page.base}/settings")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    wait_for(lambda: bool(registrations), page, "no service worker was registered")
    assert registrations[-1]["scopeURL"] == f"{page.base}/"

    invite = make_invite(db, db.query(User).one(), published=True)
    payload = notifications.payload_for("answered", invite)
    session.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": page.base, "registrationId": registrations[-1]["registrationId"], "data": json.dumps(payload)},
    )
    shown = []

    def notified() -> bool:
        shown[:] = page.evaluate(
            """navigator.serviceWorker.ready.then(r => r.getNotifications()).then(list =>
                 list.map(n => ({ title: n.title, body: n.body, tag: n.tag, url: n.data && n.data.url, icon: n.icon })))"""
        )
        return bool(shown)

    wait_for(notified, page, "the worker showed no notification")
    assert shown == [{
        "title": "Giulia ha risposto!", "body": payload["body"], "tag": f"invite-{invite.id}-answer",
        "url": f"/invites/{invite.id}", "icon": f"{page.base}/static/icons/icon-192.png",
    }]
    assert page.problems == []
