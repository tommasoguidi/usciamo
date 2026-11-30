"""Notifications to a creator's devices (Web Push: Android, desktop browsers,
and iPhone or iPad from iOS 16.4 for the app added to the Home Screen).

Two things are worth one: the recipient opened the invite, and the recipient
answered it or changed the answer. owe() notes it when it happens, in the same
transaction; send_pending(), which the scheduler runs every few seconds,
delivers it and deletes the note.

A notification names the recipient as the creator wrote them and says what
happened, never the answer: it is read on a lock screen. Its content is
encrypted for the device alone, so the push service that carries it (Apple's,
Google's, Mozilla's, Microsoft's) sees that something was sent, not what.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush
from sqlalchemy.orm import Session

from usciamo.config import VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY, VAPID_SUBJECT
from usciamo.database.models import Invite, Notification, PushSubscription, User
from usciamo.services.clock import now_utc_naive

logger = logging.getLogger(__name__)

# The push services of the browsers, by host: an endpoint is an address this
# server will send requests to, so only these are accepted from a browser. A
# leading dot stands for any host under that name.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
    ".push.apple.com",
)
ENDPOINT_MAX = 2000
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,200}={0,2}$")
# Devices kept for one creator: past this, the oldest goes.
MAX_DEVICES = 10

# How long the push service keeps a notification for a phone that is off.
TTL_SECONDS = 24 * 3600
# Not delivered by then: dropped, it is old news.
EXPIRE = dt.timedelta(days=1)
# The wait before each new try, after a delivery that failed on every device.
RETRY_AFTER = (
    dt.timedelta(seconds=30),
    dt.timedelta(minutes=2),
    dt.timedelta(minutes=10),
    dt.timedelta(hours=1),
)


class PushError(Exception):
    """A subscription that cannot be kept; `code` says why: "endpoint" (not
    the address of a push service we know) or "keys"."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def configured() -> bool:
    return bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and VAPID_SUBJECT)


# --- Devices ---


def _known_service(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    return any(host.endswith(known) if known.startswith(".") else host == known for known in PUSH_HOSTS)


def device_label(user_agent: str) -> str:
    """A coarse name for the list of devices; the full User-Agent is not kept."""
    for needle, label in (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
        ("Macintosh", "Mac"), ("Windows", "Windows"), ("Linux", "Linux"),
    ):
        if needle in (user_agent or ""):
            return label
    return "Dispositivo"


def subscribe(
    db: Session, user: User, endpoint: object, p256dh: object, auth: object, user_agent: str = ""
) -> PushSubscription:
    """Keep the subscription a browser made, for this creator. A device has
    one endpoint: subscribing again, also from another account, moves it."""
    if not isinstance(endpoint, str) or len(endpoint) > ENDPOINT_MAX or not _known_service(endpoint):
        if isinstance(endpoint, str):
            # The host alone: the rest of the address identifies a device.
            logger.warning(f"Subscription refused: unknown push service {urlsplit(endpoint).hostname!r}")
        raise PushError("endpoint")
    if not all(isinstance(key, str) and _KEY_RE.match(key) for key in (p256dh, auth)):
        raise PushError("keys")
    sub = db.query(PushSubscription).filter_by(endpoint=endpoint).first()
    if sub is None:
        sub = PushSubscription(endpoint=endpoint)
        db.add(sub)
    sub.user_id = user.id
    sub.p256dh = p256dh
    sub.auth = auth
    sub.device = device_label(user_agent)
    db.flush()
    kept = (
        db.query(PushSubscription)
        .filter_by(user_id=user.id)
        .order_by(PushSubscription.id.desc())
        .all()
    )
    for old in kept[MAX_DEVICES:]:
        db.delete(old)
    return sub


def unsubscribe(db: Session, user: User, endpoint: object) -> None:
    if isinstance(endpoint, str):
        db.query(PushSubscription).filter_by(endpoint=endpoint, user_id=user.id).delete()


def forget_devices(db: Session, user_id: int) -> None:
    """Every device of a creator, at once: after a password change or "Esci
    ovunque", a device is notified again only once it is logged in again."""
    db.query(PushSubscription).filter_by(user_id=user_id).delete()


def forget_user(db: Session, user_id: int) -> None:
    """Part of deleting an account."""
    forget_devices(db, user_id)
    db.query(Notification).filter_by(user_id=user_id).delete()


def devices(db: Session, user: User) -> list[PushSubscription]:
    return db.query(PushSubscription).filter_by(user_id=user.id).order_by(PushSubscription.created_at).all()


# --- What is owed ---


# Each kind of notification: the creator's switch for it, and the kinds that
# wait as one note.
_KINDS = {
    "opened": ("notify_opened", ("opened", "reopened")),
    "reopened": ("notify_opened", ("opened", "reopened")),
    "answered": ("notify_answered", ("answered", "changed")),
    "changed": ("notify_answered", ("answered", "changed")),
    "turned_away": ("notify_turned_away", ("turned_away",)),
}


def owe(db: Session, invite: Invite, kind: str) -> None:
    """Note that the invite's creator is owed a notification: "opened",
    "reopened" (the recipient came back to it), "answered", "changed" (an
    answer that replaces another) or "turned_away" (another device tried to
    open the invite). Nothing is noted for a creator
    with no device or with that kind switched off, and one note waits per
    invite and kind: what it will say is read when it is sent. The caller
    commits."""
    if not configured():
        return
    switch, same = _KINDS[kind]
    owner = db.get(User, invite.owner_id)
    if owner is None or not getattr(owner, switch):
        return
    if db.query(PushSubscription.id).filter_by(user_id=owner.id).first() is None:
        return
    waiting = db.query(Notification.id).filter(
        Notification.invite_id == invite.id, Notification.kind.in_(same)
    )
    if waiting.first() is None:
        db.add(Notification(user_id=owner.id, invite_id=invite.id, kind=kind))


def payload_for(kind: str, invite: Invite) -> dict:
    """What the device shows. The same tag replaces the notification before
    it: a changed answer takes the place of the answer."""
    name = invite.recipient_name or "Qualcuno"
    title, body = {
        "opened": (f"{name} ha aperto l'invito", "Adesso si aspetta la risposta."),
        "reopened": (f"{name} ha riaperto l'invito", "Lo sta guardando di nuovo."),
        "answered": (f"{name} ha risposto!", "Apri usciamo per leggere cosa ha detto."),
        "changed": (f"{name} ha cambiato risposta", "Apri usciamo per leggere cosa dice adesso."),
        "turned_away": (
            f"Invito per {name}: qualcun altro ha provato ad aprirlo",
            f"L'abbiamo mandato via. Se era {name} da un altro dispositivo, puoi sbloccarlo.",
        ),
    }[kind]
    tag = {"opened": "opened", "reopened": "opened", "turned_away": "device"}.get(kind, "answer")
    return {"title": title, "body": body, "url": f"/invites/{invite.id}", "tag": f"invite-{invite.id}-{tag}"}


def test_payload() -> dict:
    return {
        "title": "Notifiche attive",
        "body": "Ti avvisiamo così quando un invito viene aperto e quando arriva la risposta.",
        "url": "/settings/notifications",
        "tag": "test",
    }


# --- Sending ---


def send_pending(db: Session, now: dt.datetime | None = None) -> int:
    """Deliver what is owed; returns how many notifications went out. A note
    is deleted once delivered, and also when it is old, when its creator has
    no device left, or when delivery kept failing. The caller commits."""
    if not configured():
        return 0
    now = now or now_utc_naive()
    pending = db.query(Notification).order_by(Notification.id).all()
    answered = {note.invite_id for note in pending if note.kind in ("answered", "changed")}
    sent = 0
    for note in pending:
        # An opening says nothing next to the answer that came right after it.
        opening = note.kind in ("opened", "reopened")
        if now - note.created_at > EXPIRE or (opening and note.invite_id in answered):
            db.delete(note)
            continue
        if note.attempts and now - note.tried_at < RETRY_AFTER[note.attempts - 1]:
            continue
        invite = db.get(Invite, note.invite_id)
        if invite and note.kind == "turned_away" and not invite.is_tied:
            # Untied in the meantime: there is nobody left to let in.
            db.delete(note)
            continue
        outcome = deliver(db, note.user_id, payload_for(note.kind, invite), now) if invite else None
        if outcome is False and note.attempts < len(RETRY_AFTER):
            note.attempts += 1
            note.tried_at = now
            continue
        db.delete(note)
        sent += 1 if outcome else 0
    db.flush()
    return sent


def deliver(db: Session, user_id: int, payload: dict, now: dt.datetime | None = None) -> bool | None:
    """Push to every device of the creator. True if at least one took it,
    False if all failed, None if there is no device (left) to send to."""
    now = now or now_utc_naive()
    subs = db.query(PushSubscription).filter_by(user_id=user_id).all()
    delivered = False
    gone = 0
    for sub in subs:
        host = urlsplit(sub.endpoint).hostname
        try:
            webpush(
                subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=json.dumps(payload),
                vapid_private_key=VAPID_PRIVATE_KEY,
                # A fresh dict every time: webpush writes the endpoint's own
                # audience into it, which differs between push services.
                vapid_claims={"sub": VAPID_SUBJECT},
                ttl=TTL_SECONDS,
                timeout=10,
            )
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):
                # Switched off in the browser, or the app was removed from the phone.
                db.delete(sub)
                gone += 1
            else:
                # 401 and 403 mean the service does not accept our keys or subject.
                logger.warning(f"Push through {host} failed with status {status}")
            continue
        except Exception as e:
            logger.warning(f"Push through {host} failed: {type(e).__name__}")
            continue
        sub.last_success_at = now
        delivered = True
    if not delivered and gone == len(subs):
        return None
    return delivered
