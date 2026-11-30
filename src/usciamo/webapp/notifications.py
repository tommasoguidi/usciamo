"""Notifications in the panel, and what makes the panel an app one can keep
on the Home Screen: the manifest, the service worker, the page where a creator
switches notifications on for a device and chooses which to receive, and what
that page's script calls."""

import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from usciamo.database.engine import get_db
from usciamo.database.models import User
from usciamo.services import notifications
from usciamo.services.notifications import PushError
from usciamo.webapp.auth import get_current_user, require_user
from usciamo.webapp.templating import WEBAPP_DIR, pages

logger = logging.getLogger(__name__)
router = APIRouter()

# --- THE INSTALLABLE APP ---
# Public: the login page links the manifest too, so that the app can be added
# to the Home Screen before logging in.

MANIFEST = {
    "id": "/",
    "name": "usciamo?",
    "short_name": "usciamo",
    "description": "Inviti a uscire, da mandare con un link.",
    "lang": "it",
    "start_url": "/",
    # The whole site: a preview of an invite opens inside the app, where the
    # creator is logged in and nothing is recorded.
    "scope": "/",
    "display": "standalone",
    "background_color": "#fff6f8",
    "theme_color": "#fff6f8",
    "icons": [
        {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
        {
            "src": "/static/icons/icon-maskable-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ],
}


@router.get("/manifest.webmanifest")
def web_manifest():
    return JSONResponse(MANIFEST, media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker():
    # From the root, not /static/: a service worker only governs the addresses
    # under its own. no-cache makes the browser ask for a new version at every
    # visit, so a deploy is picked up at once.
    return FileResponse(
        WEBAPP_DIR / "static" / "sw.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


# --- THE PAGE ---

# Preference columns of User, as the page lists them.
KINDS = {
    "opened": (
        "notify_opened",
        "Quando apre l'invito",
        "Ogni volta che chi hai invitato apre il link, la prima e quando ci torna.",
    ),
    "answered": (
        "notify_answered",
        "Quando risponde",
        "All'arrivo della risposta, e ogni volta che la cambia.",
    ),
    "turned_away": (
        "notify_turned_away",
        "Quando qualcun altro prova ad aprirlo",
        "Un invito si apre da un dispositivo solo: ti diciamo se ne arriva un secondo.",
    ),
}


@router.get("/settings/notifications", response_class=HTMLResponse)
def notifications_page(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    return pages.TemplateResponse(
        request=request,
        name="settings_notifications.html",
        context={
            "user": user,
            "configured": notifications.configured(),
            "vapid_public_key": notifications.VAPID_PUBLIC_KEY,
            "kinds": [
                {"key": key, "label": label, "help": help_text, "on": getattr(user, field)}
                for key, (field, label, help_text) in KINDS.items()
            ],
            "devices": notifications.devices(db, user),
        },
    )


@router.post("/settings/notifications/prefs")
def save_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    opened: str = Form("0"),
    answered: str = Form("0"),
    turned_away: str = Form("0"),
):
    user.notify_opened = opened == "1"
    user.notify_answered = answered == "1"
    user.notify_turned_away = turned_away == "1"
    db.commit()
    return Response(status_code=204)


# --- WHAT THE PAGES' SCRIPTS CALL ---


def signed_in(user: User | None = Depends(get_current_user)) -> User:
    """These are called by scripts: a session that ended is a 401, which a
    script can tell, not a redirect to the login page."""
    if user is None:
        raise HTTPException(status_code=401)
    return user


class _Keys(BaseModel):
    p256dh: str
    auth: str


class _Subscription(BaseModel):
    endpoint: str
    keys: _Keys


class _Endpoint(BaseModel):
    endpoint: str


@router.post("/notifications/subscribe")
def subscribe(
    body: _Subscription,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(signed_in),
):
    """Keep this browser's subscription for the creator who is logged in. Also
    called at every visit of the list by a device that has notifications on:
    after a new login the server's copy is that device's again."""
    if not notifications.configured():
        return JSONResponse({"error": "off"}, status_code=503)
    try:
        notifications.subscribe(
            db, user, body.endpoint, body.keys.p256dh, body.keys.auth,
            request.headers.get("user-agent", ""),
        )
    except PushError as e:
        db.rollback()
        return JSONResponse({"error": e.code}, status_code=422)
    db.commit()
    return Response(status_code=204)


@router.post("/notifications/unsubscribe")
def unsubscribe(body: _Endpoint, db: Session = Depends(get_db), user: User = Depends(signed_in)):
    notifications.unsubscribe(db, user, body.endpoint)
    db.commit()
    return Response(status_code=204)


@router.post("/notifications/test")
def send_test(db: Session = Depends(get_db), user: User = Depends(signed_in)):
    """A notification to every device of the creator, now."""
    if not notifications.configured():
        return JSONResponse({"ok": False, "error": "le notifiche non sono configurate sul server"})
    outcome = notifications.deliver(db, user.id, notifications.test_payload())
    db.commit()
    if outcome:
        return JSONResponse({"ok": True})
    error = "nessun dispositivo con le notifiche attive" if outcome is None else "il servizio di notifiche non l'ha accettata"
    return JSONResponse({"ok": False, "error": error})
