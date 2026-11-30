"""The recipient's side: what answers at an invite's link.

`/i/<token>` is a bare shell, with nothing a link preview could show, whose one
script hands the browser over to the template's own static document under
`/t/<slug>/<rev>/`, carrying the token in the URL fragment. From there the SDK
asks `/i/<token>/data` for the invite, and posts back what happens: the page
was seen, the No was dodged, the answer. Template files are served as they
are, under a Content-Security-Policy that lets them load only their own bundle.

A published invite answers to whoever has the link, on one device: the first
browser that opens it is left a key (a cookie of that invite's own addresses),
and from then on the link opens there only, until the creator unties it. Any
other browser gets a notice and none of the invite. A draft answers to its
owner only, which is how the wizard previews it. The owner's session always
gets "preview" as its mode: whatever it posts is checked and then dropped, and
it neither takes the invite nor is kept out of it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from html import escape
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from usciamo.config import SESSION_HTTPS_ONLY
from usciamo.database.engine import get_db
from usciamo.database.models import Invite, User
from usciamo.landing import catalog, contract
from usciamo.landing.registry import ENTRY
from usciamo.services import invites, notifications
from usciamo.services.invites import InviteError
from usciamo.webapp.auth import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter()

SDK_FILE = Path(__file__).parent / "sdk" / "v1" / "usciamo.js"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# What a bundle may serve, with the type to declare: Python's own table knows
# neither webp nor the font formats. The manifest and notes stay on disk.
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}

# A template loads its own files and nothing else. The one outside host is
# Apple's, for the song preview the SDK plays. Inline styles are allowed: with every other
# source closed they cannot fetch or send anything.
TEMPLATE_CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "media-src https://audio-ssl.itunes.apple.com",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    ]
)

# The shell's whole behaviour. It is inline to save a request, and the CSP
# allows exactly this text by its hash.
_HANDOVER = "location.replace(document.body.dataset.go)"
_HANDOVER_HASH = base64.b64encode(hashlib.sha256(_HANDOVER.encode()).digest()).decode()
# img-src data: is for the empty icon, which the browser treats as an image.
SHELL_CSP = (
    f"default-src 'none'; script-src 'sha256-{_HANDOVER_HASH}'; img-src data:; "
    "base-uri 'none'; frame-ancestors 'self'"
)
NOTICE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"

# The cookie holding the key of the browser an invite is tied to. Its path is
# the invite's link, so one name serves every invite a browser holds and each
# key travels only with requests about its own invite.
DEVICE_COOKIE = "usciamo_device"
# As long as browsers keep a cookie (Chrome's cap); renewed at every visit.
DEVICE_COOKIE_SECONDS = 400 * 24 * 3600

# What the notice for a turned-away browser does: it tells the app once it is
# on screen. Fetching the notice tells nothing, since link previews fetch it too.
_KNOCK = """(function () {
  function knock() {
    if (document.visibilityState !== "visible") return;
    document.removeEventListener("visibilitychange", knock);
    fetch(document.body.dataset.knock, { method: "POST", keepalive: true }).catch(function () {});
  }
  document.addEventListener("visibilitychange", knock);
  knock();
})();"""
_KNOCK_HASH = base64.b64encode(hashlib.sha256(_KNOCK.encode()).digest()).decode()
STRANGER_CSP = (
    f"default-src 'none'; script-src 'sha256-{_KNOCK_HASH}'; connect-src 'self'; "
    "style-src 'unsafe-inline'; img-src data:; base-uri 'none'"
)

# No title, no description, no image, an empty icon: a chat app that fetches
# the link finds nothing to build a preview from (it does not run the script).
_SHELL = """<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title></title>
<link rel="icon" href="data:,">
</head>
<body data-go="{go}"><script>{script}</script></body>
</html>
"""

_NOTICE = """<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title></title>
<link rel="icon" href="data:,">
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem;
       box-sizing: border-box; background: #fff6f8; color: #3d2335;
       font: 1.05rem/1.5 ui-rounded, system-ui, sans-serif; text-align: center; }}
</style>
</head>
<body><div><p>{text}</p>{back}</div></body>
</html>
"""
# For a browser that is not the one the invite is tied to. It names nobody:
# whoever reads it has the link and nothing else.
_STRANGER = """<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title></title>
<link rel="icon" href="data:,">
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem;
       box-sizing: border-box; background: #fff6f8; color: #3d2335;
       font: 1.05rem/1.5 ui-rounded, system-ui, sans-serif; text-align: center; }}
main {{ max-width: 22rem; }}
.face {{ margin: 0; font-size: 4.5rem; line-height: 1; animation: no 1.1s ease-in-out 0.3s 2; }}
h1 {{ margin: 0.75rem 0 0.25rem; font-size: 2.4rem; line-height: 1.1; font-weight: 800; color: #c2185b; }}
.lead {{ margin: 0; font-size: 1.2rem; font-weight: 700; }}
.hint {{ margin: 1.5rem 0 0; font-size: 0.9rem; color: #7a5a6c; }}
@keyframes no {{ 0%, 100% {{ transform: rotate(0); }} 25% {{ transform: rotate(-12deg); }} 75% {{ transform: rotate(12deg); }} }}
@media (prefers-reduced-motion: reduce) {{ .face {{ animation: none; }} }}
</style>
</head>
<body data-knock="{knock}"><main>
<p class="face" aria-hidden="true">&#x1F645;</p>
<h1>Pussa via!</h1>
<p class="lead">Questo invito non è per te.</p>
<p class="hint">Se invece è per te, riaprilo da dove l'hai aperto la prima volta, oppure chiedi a chi te l'ha mandato di sbloccarlo.</p>
{back}</main><script>{script}</script></body>
</html>
"""

# For a creator who is logged in: inside the app on a Home Screen a notice
# would otherwise be a page with no way out.
_NOTICE_BACK = '<p><a href="/" style="color: #c2185b; font-weight: 600;">Torna a usciamo</a></p>'

# Every response about an invite: never stored, never indexed, and the address
# (which is the secret) never sent along to another site.
PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
}


def _notice(text: str, status_code: int, user: User | None) -> HTMLResponse:
    headers = {**PRIVATE_HEADERS, "Content-Security-Policy": NOTICE_CSP}
    page = _NOTICE.format(text=escape(text), back=_NOTICE_BACK if user else "")
    return HTMLResponse(page, status_code=status_code, headers=headers)


def _not_found(user: User | None) -> HTMLResponse:
    """One answer for a link that never existed, was deleted, or is a draft
    seen by someone else: they must not be told apart."""
    return _notice("Questo invito non esiste, o non esiste più.", 404, user)


def _stranger(invite: Invite, user: User | None) -> HTMLResponse:
    """The answer to a browser that is not the one the invite is tied to."""
    page = _STRANGER.format(
        knock=f"/i/{invite.token}/knock", back=_NOTICE_BACK if user else "", script=_KNOCK
    )
    headers = {**PRIVATE_HEADERS, "Content-Security-Policy": STRANGER_CSP}
    return HTMLResponse(page, status_code=403, headers=headers)


def _key(request: Request) -> str | None:
    return request.cookies.get(DEVICE_COOKIE)


def _kept_out(request: Request, invite: Invite, mode: str) -> bool:
    """Whether this visitor is another device than the one holding the invite.
    Its owner never is: a preview is not a visit."""
    return mode == "live" and not invites.admits(invite, _key(request))


def _leave_key(response: Response, token: str, key: str) -> None:
    response.set_cookie(
        DEVICE_COOKIE, key, max_age=DEVICE_COOKIE_SECONDS, path=f"/i/{token}",
        secure=SESSION_HTTPS_ONLY, httponly=True, samesite="lax",
    )


def _viewable(db: Session, token: str, user: User | None) -> tuple[Invite, str] | None:
    """The invite behind a token if this visitor may see it, with the mode the
    SDK must run in: "preview" for its owner, "live" for everyone else."""
    if not TOKEN_RE.match(token):
        return None
    invite = invites.find_by_token(db, token)
    if invite is None:
        return None
    if user is not None and invite.owner_id == user.id:
        return invite, "preview"
    return (invite, "live") if not invite.is_draft else None


def template_url(slug: str, revision: str, path: str = ENTRY) -> str:
    return f"/t/{slug}/{revision}/{path}"


# --- THE LINK ---


@router.get("/i/{token}", response_class=HTMLResponse)
def invite_shell(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    found = _viewable(db, token, user)
    if found is None:
        return _not_found(user)
    invite, mode = found
    if _kept_out(request, invite, mode):
        return _stranger(invite, user)
    template = catalog.resolve(invite.template_slug)
    if template is None:
        if invite.is_draft:
            # Only the owner gets here: a draft with no style has nothing to show yet.
            return RedirectResponse(f"/invites/{invite.id}/review", status_code=303)
        logger.error(f"Invite {invite.id}: template {invite.template_slug!r} is not on disk.")
        return _notice("Questo invito non è disponibile in questo momento.", 503, user)
    go = f"{template_url(template.slug, template.revision)}#{invite.token}"
    response = HTMLResponse(
        _SHELL.format(go=escape(go, quote=True), script=_HANDOVER),
        headers={**PRIVATE_HEADERS, "Content-Security-Policy": SHELL_CSP},
    )
    # The browser that holds the invite keeps its key for as long as it comes
    # back. Opening the link ties nothing: that is for what the page reports.
    if mode == "live" and invite.is_tied:
        _leave_key(response, invite.token, _key(request))
    return response


@router.get("/i/{token}/data")
def invite_data(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    """What the SDK hands to the template, and the mode it must run in."""
    found = _viewable(db, token, user)
    template = catalog.resolve(found[0].template_slug) if found else None
    if found is None or template is None:
        return JSONResponse({"error": "not_found"}, status_code=404, headers=PRIVATE_HEADERS)
    invite, mode = found
    if _kept_out(request, invite, mode):
        # The SDK leaves the page for the link, which answers with the notice.
        return _error("not_yours", 403)
    return JSONResponse(
        {
            "mode": mode,
            "invite": contract.invite_data(invite, template),
            "player": contract.player_data(invite, template),
            # For the SDK alone, and only for the invite's creator: where to go
            # back to from a preview (the invite's page, or a draft's review).
            "panel": f"/invites/{invite.id}" if mode == "preview" else None,
        },
        headers=PRIVATE_HEADERS,
    )


# --- WHAT THE PAGE REPORTS ---

# An answer is a few short texts: anything bigger is not one.
MAX_BODY_BYTES = 8 * 1024


def _error(code: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status_code, headers=PRIVATE_HEADERS)


def _done() -> Response:
    return Response(status_code=204, headers=PRIVATE_HEADERS)


async def json_body(request: Request) -> object:
    """The request's JSON, whatever content type it claims, or the response
    that refuses it. Read here because the routes are not async."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return _error("too_large", 413)
    try:
        return json.loads(body)
    except ValueError:
        return _error("shape", 422)


def _target(request: Request, db: Session, token: str, user: User | None):
    """The invite a report is about, its template, and whether to record it:
    (invite, template, record), or the response that refuses the report.
    Reports from the owner's session are never recorded."""
    found = _viewable(db, token, user)
    if found is None:
        return _error("not_found", 404)
    invite, mode = found
    if _kept_out(request, invite, mode):
        return _error("not_yours", 403)
    template = catalog.resolve(invite.template_slug)
    if template is None:
        return _error("template", 503)
    return invite, template, mode == "live"


def _recorded(db: Session, invite: Invite) -> Response:
    """Commit what a visitor's page reported. A report about an invite no
    device holds makes this browser the one that does: it leaves with the key."""
    token = invite.token
    key = invites.tie_to_device(invite)
    db.commit()
    response = _done()
    if key:
        _leave_key(response, token, key)
    return response


def _answer_state(invite) -> tuple | None:
    """What the recipient has answered so far, to tell a new answer from the
    same one sent again."""
    answer = invite.response
    if answer is None:
        return None
    return (answer.answer, answer.slot_id, answer.custom_slot, answer.option_id, answer.custom_option, answer.note)


@router.post("/i/{token}/seen")
def report_seen(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    """Sent by the SDK once the template has drawn the invite, at every visit:
    the first marks it seen, and each one that is not a reload is an opening
    the creator hears of."""
    target = _target(request, db, token, user)
    if isinstance(target, Response):
        return target
    invite, _template, record = target
    if not record:
        return _done()
    opening = invites.mark_opened(invite)
    if opening:
        notifications.owe(db, invite, opening)
    return _recorded(db, invite)


@router.post("/i/{token}/knock")
def report_knock(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    """Sent by the notice a turned-away browser gets, once it is on screen.
    Always the same answer: it says nothing about the invite."""
    found = _viewable(db, token, user)
    if found is not None and _kept_out(request, *found):
        invite = found[0]
        if invites.turn_away(invite):
            notifications.owe(db, invite, "turned_away")
        db.commit()
    return _done()


@router.post("/i/{token}/dodge")
def report_dodge(
    token: str,
    request: Request,
    body: object = Depends(json_body),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    """The page's running count of dodged Nos: {"count": 3}."""
    target = _target(request, db, token, user)
    if isinstance(target, Response):
        return target
    if isinstance(body, Response):
        return body
    invite, template, record = target
    if not isinstance(body, dict):
        return _error("shape", 422)
    try:
        invites.set_dodges(invite, template, body.get("count"))
    except InviteError as e:
        db.rollback()
        return _error(e.code, 422)
    if not record:
        db.rollback()
        return _done()
    # A dodge is proof enough that the invite was opened, should the page's
    # own notice have been lost.
    if invites.mark_seen(invite):
        notifications.owe(db, invite, "opened")
    return _recorded(db, invite)


@router.post("/i/{token}/answer")
def report_answer(
    token: str,
    request: Request,
    body: object = Depends(json_body),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    target = _target(request, db, token, user)
    if isinstance(target, Response):
        return target
    if isinstance(body, Response):
        return body
    invite, template, record = target
    try:
        if record:
            before = _answer_state(invite)
            invites.record_answer(invite, template, body)
            # The same answer sent again is not news.
            if _answer_state(invite) != before:
                notifications.owe(db, invite, "answered" if before is None else "changed")
            return _recorded(db, invite)
        # A preview still learns whether its answer would have been accepted.
        invites.check_answer(invite, template, body)
    except InviteError as e:
        db.rollback()
        return _error(e.code, 422)
    return _done()


# --- TEMPLATE FILES AND THE SDK ---


def bundle_file(folder: Path, path: str, cache_control: str) -> Response:
    """One file of a bundle, if it is inside the folder and of a type browsers
    need, with the headers every template file carries."""
    root = folder.resolve()
    target = (root / path).resolve()
    media_type = MEDIA_TYPES.get(target.suffix.lower())
    if media_type is None or not target.is_relative_to(root) or not target.is_file():
        return Response(status_code=404)
    headers = {
        "Cache-Control": cache_control,
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    if target.suffix.lower() == ".html":
        headers["Content-Security-Policy"] = TEMPLATE_CSP
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return FileResponse(target, media_type=media_type, headers=headers)


@router.get("/t/{slug}/{revision}/{path:path}")
def template_file(slug: str, revision: str, path: str):
    """A file of a template's bundle. The address carries no token and the
    content nothing personal, so the current revision caches for good."""
    template = catalog.resolve(slug)
    if template is None:
        return Response(status_code=404)
    current = revision == template.revision
    # An address of an older revision still answers, with today's file.
    cache = "public, max-age=31536000, immutable" if current else "no-cache"
    return bundle_file(template.path, path, cache)


@router.get("/sdk/v1/usciamo.js")
def sdk():
    # One fixed address for every template: revalidated on each load, so a fix
    # to the SDK reaches them all.
    return FileResponse(
        SDK_FILE,
        media_type=MEDIA_TYPES[".js"],
        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
    )
