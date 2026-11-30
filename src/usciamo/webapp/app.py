# webapp/app.py
"""The creator panel: accounts, settings and admin pages, ported from poghiamo,
and the list of a creator's invites. The invite pages are in webapp/invites.py;
the recipient's landing comes next (see .claude/PLAN.md)."""

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, Form, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from usciamo.config import SECRET_KEY, SESSION_HTTPS_ONLY, WEBAPP_URL
from usciamo.database.engine import get_db, init_db
from usciamo.database.models import PasswordResetToken, SignupCode, User
from usciamo.landing import catalog
from usciamo.landing.routes import router as landing_router
from usciamo.services import invites, notifications, password_reset
from usciamo.webapp.auth import (
    PASSWORD_ERRORS,
    RedirectToLogin,
    generate_signup_code,
    get_current_user,
    hash_password,
    password_problem,
    require_admin,
    require_user,
    start_session,
    verify_password,
)
from usciamo.webapp.invites import router as invites_router
from usciamo.webapp.notifications import router as notifications_router
from usciamo.webapp.templating import WEBAPP_DIR, pages

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


class _RedactSecrets(logging.Filter):
    """Keep the secrets that travel in addresses out of the uvicorn access log.
    Only the hash of a reset link is in the database, and whoever holds an
    invite's link can answer it: the log should undo neither."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2]
            if path.startswith("/reset?"):
                path = "/reset?[redacted]"
            elif path.startswith("/i/"):
                # Keep what was asked (/data, /answer), drop whose invite it was.
                _token, _slash, rest = path[3:].partition("/")
                path = "/i/[redacted]" + (f"/{rest}" if rest else "")
            record.args = args[:2] + (path,) + args[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactSecrets())

# Fixed hash used to equalize login timing when the username does not exist.
_DUMMY_HASH = hash_password("timing-equalizer-not-a-real-password")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # DB setup at startup, not at import: importing this module has no side effects.
    init_db()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    max_age=30 * 24 * 3600,
    https_only=SESSION_HTTPS_ONLY,  # Traefik terminates TLS; False only for local http dev
    same_site="lax",
)
app.mount("/static", StaticFiles(directory=str(WEBAPP_DIR / "static")), name="static")
app.include_router(invites_router)
app.include_router(notifications_router)
app.include_router(landing_router)


@app.exception_handler(RedirectToLogin)
async def handle_redirect_to_login(request: Request, exc: RedirectToLogin):
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, exc: StarletteHTTPException):
    """A page of the panel that is not there (an invite deleted since, opened
    from a notification) is answered with a page: in the app on a Home Screen
    there is no browser around it to go back with. Everything else, and
    whatever a script or a template asked for, keeps the plain answer."""
    wants_page = request.method == "GET" and "text/html" in request.headers.get("accept", "")
    outside = request.url.path.startswith(("/i/", "/t/", "/sdk/", "/static/"))
    if exc.status_code == 404 and wants_page and not outside:
        return pages.TemplateResponse(request=request, name="not_found.html", status_code=404)
    return await http_exception_handler(request, exc)


# Error messages reach the pages as codes, never as free text from the URL.
_SETTINGS_ERRORS = {
    "password": "Password errata",
    "last_admin": "Sei l'ultimo admin: promuovi prima qualcun altro",
    "last_admin_other": "Non puoi eliminare l'ultimo admin",
}


# --- AUTH ROUTES ---


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, user: User = Depends(get_current_user)):
    if user:
        return RedirectResponse("/", status_code=303)
    return pages.TemplateResponse(request=request, name="login.html")


@app.post("/login")
def login(
    request: Request,
    db: Session = Depends(get_db),
    username: str = Form(...),
    password: str = Form(...),
):
    user = db.query(User).filter(User.username == username.strip()).first()
    if user:
        password_ok = verify_password(password, user.hashed_password)
    else:
        # Burn the same bcrypt cost for unknown usernames: no timing oracle.
        verify_password(password, _DUMMY_HASH)
        password_ok = False
    if not password_ok:
        return pages.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "Nome utente o password non validi"},
        )
    start_session(request, user)
    return RedirectResponse("/", status_code=303)


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, user: User = Depends(get_current_user), code: str = None):
    if user:
        return RedirectResponse("/", status_code=303)
    return pages.TemplateResponse(request=request, name="signup.html", context={"code": code})


@app.post("/signup")
def signup(
    request: Request,
    db: Session = Depends(get_db),
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    code: str = Form(...),
):
    ctx = {"code": code}
    username = username.strip()

    # Validate the signup code (single-use, 7-day lifetime, revocable)
    code_obj = (
        db.query(SignupCode)
        .filter(
            SignupCode.code == code.strip(),
            SignupCode.used_by.is_(None),
            ~SignupCode.revoked,
            SignupCode.created_at >= datetime.now(timezone.utc) - timedelta(days=7),
        )
        .first()
    )
    if not code_obj:
        ctx["error"] = "Codice non valido o già usato"
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)
    problem = password_problem(password, confirm_password)
    if problem:
        ctx["error"] = PASSWORD_ERRORS[problem]
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)
    if len(username) < 3:
        ctx["error"] = "Il nome utente deve avere almeno 3 caratteri"
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)
    if len(username) > 32:
        ctx["error"] = "Il nome utente può avere al massimo 32 caratteri"
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)
    if db.query(User).filter(User.username == username).first():
        ctx["error"] = "Nome utente già in uso"
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)

    # Create the user and consume the token in ONE transaction, with a guarded
    # UPDATE re-checking used_by IS NULL: two concurrent signups on the same
    # token cannot both succeed (the loser's update matches 0 rows).
    user = User(username=username, hashed_password=hash_password(password))
    db.add(user)
    db.flush()
    consumed = (
        db.query(SignupCode)
        .filter(SignupCode.id == code_obj.id, SignupCode.used_by.is_(None))
        .update({"used_by": user.id, "used_at": datetime.now(timezone.utc)})
    )
    if consumed != 1:
        db.rollback()
        ctx["error"] = "Codice non valido o già usato"
        return pages.TemplateResponse(request=request, name="signup.html", context=ctx)
    db.commit()

    start_session(request, user)
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    endpoint: str = Form(""),
):
    # The page says which push subscription is this browser's, if it has one:
    # a device that is logged out is no longer notified. Logging in again on
    # it brings the notifications back (the list's page sees to that).
    if user and endpoint:
        notifications.unsubscribe(db, user, endpoint)
        db.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.post("/logout/all")
def logout_everywhere(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    """Invalidate every session of this account, this one included."""
    user.session_version += 1
    notifications.forget_devices(db, user.id)
    db.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# --- PASSWORD CHANGE AND RESET ---


@app.post("/account/password")
def change_password(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    # The current password is required so that a stolen session cannot lock
    # the owner out.
    if not verify_password(current_password, user.hashed_password):
        return RedirectResponse("/settings/password?pw=wrong", status_code=303)
    problem = password_problem(new_password, confirm_password)
    if problem:
        return RedirectResponse(f"/settings/password?pw={problem}", status_code=303)
    user.hashed_password = hash_password(new_password)
    user.session_version += 1
    # Devices logged out here stop being notified; this one is found again at
    # its next visit of the list.
    notifications.forget_devices(db, user.id)
    db.commit()
    # Every other device is logged out; this one moves to the new version.
    start_session(request, user)
    logger.info(f"User '{user.username}' changed their password.")
    return RedirectResponse("/settings/password?pw=ok", status_code=303)


@app.get("/reset", response_class=HTMLResponse)
def reset_page(request: Request, db: Session = Depends(get_db), token: str = ""):
    reset = password_reset.find(db, token)
    return pages.TemplateResponse(
        request=request,
        name="reset.html",
        context={"token": token, "username": reset.user.username if reset else None},
    )


@app.post("/reset")
def reset_password(
    request: Request,
    db: Session = Depends(get_db),
    token: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    reset = password_reset.find(db, token)
    if reset is None:
        return pages.TemplateResponse(
            request=request, name="reset.html", context={"token": token, "username": None}
        )
    user = reset.user
    problem = password_problem(new_password, confirm_password)
    if problem:
        return pages.TemplateResponse(
            request=request,
            name="reset.html",
            context={"token": token, "username": user.username, "error": PASSWORD_ERRORS[problem]},
        )
    # Consume first, with a guarded DELETE: of two concurrent submits of the
    # same link only one deletes the row, the other rolls back.
    consumed = db.query(PasswordResetToken).filter(PasswordResetToken.id == reset.id).delete()
    if consumed != 1:
        db.rollback()
        return pages.TemplateResponse(
            request=request, name="reset.html", context={"token": token, "username": None}
        )
    user.hashed_password = hash_password(new_password)
    user.session_version += 1
    notifications.forget_devices(db, user.id)
    db.commit()
    start_session(request, user)
    logger.info(f"Password of '{user.username}' reset through a reset link.")
    return RedirectResponse("/", status_code=303)


# --- PAGES ---


@app.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    f: str = "all",
):
    """The creator's invites, all of them or one view (?f=waiting, answered,
    drafts, archived)."""
    owned = invites.list_owned(db, user)
    view = f if f in invites.VIEWS or f == invites.ARCHIVED_VIEW else "all"
    return pages.TemplateResponse(
        request=request,
        name="home.html",
        context={
            "user": user,
            "view": view,
            "total": len(owned),
            "archived_count": sum(invite.is_archived for invite in owned),
            "invites": [invite for invite in owned if invites.in_view(invite, view)],
            "template_names": {slug: info.name for slug, info in catalog.on_disk().items()},
        },
    )


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request, user: User = Depends(get_current_user)):
    # Public page: reachable without login, as a privacy notice must be.
    return pages.TemplateResponse(request=request, name="privacy.html", context={"user": user})


# --- SETTINGS ---


def _active_codes_query(db):
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    return db.query(SignupCode).filter(~SignupCode.revoked, SignupCode.created_at >= cutoff)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    admin = None
    if user.is_admin:
        admin = {
            "codes": _active_codes_query(db).filter(SignupCode.used_by.is_(None)).count(),
            "users": db.query(User).count(),
        }
    return pages.TemplateResponse(
        request=request,
        name="settings.html",
        context={"user": user, "admin": admin, "devices": len(notifications.devices(db, user))},
    )


@app.get("/settings/password", response_class=HTMLResponse)
def settings_password_page(request: Request, user: User = Depends(require_user), pw: str = None):
    return pages.TemplateResponse(
        request=request,
        name="settings_password.html",
        context={
            "user": user,
            "pw_ok": pw == "ok",
            "pw_error": {**PASSWORD_ERRORS, "wrong": "Password attuale errata"}.get(pw),
        },
    )


@app.get("/settings/delete", response_class=HTMLResponse)
def settings_delete_page(request: Request, user: User = Depends(require_user), e: str = None):
    return pages.TemplateResponse(
        request=request,
        name="settings_delete.html",
        context={"user": user, "error": _SETTINGS_ERRORS.get(e)},
    )


@app.get("/settings/admin/codes", response_class=HTMLResponse)
def admin_codes_page(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)
):
    codes = _active_codes_query(db).order_by(SignupCode.created_at.desc()).all()
    return pages.TemplateResponse(
        request=request, name="admin_codes.html", context={"user": user, "codes": codes}
    )


@app.get("/settings/admin/users", response_class=HTMLResponse)
def admin_users_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    e: str = None,
):
    # A reset link just generated: shown once, then gone.
    reset_link = request.session.pop("reset_link", None)
    # Everyone but the admin themselves (they manage their own account elsewhere).
    others = db.query(User).filter(User.id != user.id).order_by(User.username).all()
    return pages.TemplateResponse(
        request=request,
        name="admin_users.html",
        context={
            "user": user,
            "all_users": others,
            "reset_link": reset_link,
            "error": _SETTINGS_ERRORS.get(e),
        },
    )


# --- ADMIN: SIGNUP CODES ---


@app.post("/admin/codes/generate")
def generate_code(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    code = SignupCode(code=generate_signup_code(), created_by=user.id)
    db.add(code)
    db.commit()
    return RedirectResponse("/settings/admin/codes", status_code=303)


@app.post("/admin/codes/{code_id}/revoke")
def revoke_code(code_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    code = db.get(SignupCode, code_id)
    if code and not code.used_by:
        code.revoked = True
        db.commit()
    return RedirectResponse("/settings/admin/codes", status_code=303)


# --- ACCOUNT DELETION (GDPR Art. 17, self-serve) ---


@app.post("/account/delete")
def delete_account(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    password: str = Form(...),
):
    if not verify_password(password, user.hashed_password):
        return RedirectResponse("/settings/delete?e=password", status_code=303)

    # An invite-only app with zero admins can never mint signup codes again:
    # refuse to delete the last admin.
    if user.is_admin and db.query(User).filter(User.is_admin).count() <= 1:
        return RedirectResponse("/settings/delete?e=last_admin", status_code=303)

    _purge_user(db, user)
    db.commit()

    request.session.clear()
    logger.info(f"Account '{user.username}' deleted at the user's request.")
    return RedirectResponse("/login", status_code=303)


def _purge_user(db, target: User) -> None:
    """Remove a user and everything attached to them: their invites go with
    the answers they received. Used signup codes keep their audit trail,
    detached from the account."""
    notifications.forget_user(db, target.id)
    invites.delete_all_of(db, target.id)
    db.query(PasswordResetToken).filter(PasswordResetToken.user_id == target.id).delete()
    db.query(PasswordResetToken).filter(PasswordResetToken.created_by == target.id).update(
        {"created_by": None}
    )
    db.query(SignupCode).filter(
        SignupCode.created_by == target.id, SignupCode.used_by.is_(None)
    ).delete()
    db.query(SignupCode).filter(SignupCode.created_by == target.id).update({"created_by": None})
    db.query(SignupCode).filter(SignupCode.used_by == target.id).update(
        {"used_by": None, "revoked": True}
    )
    db.delete(target)


@app.post("/admin/users/{user_id}/delete")
def admin_delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    password: str = Form(...),
):
    # Deleting someone else's account is destructive: confirm the admin's password.
    if not verify_password(password, admin.hashed_password):
        return RedirectResponse("/settings/admin/users?e=password", status_code=303)
    target = db.get(User, user_id)
    if target is None or target.id == admin.id:
        # Admins remove their own account from Elimina account, not here.
        return RedirectResponse("/settings/admin/users", status_code=303)
    if target.is_admin and db.query(User).filter(User.is_admin).count() <= 1:
        return RedirectResponse("/settings/admin/users?e=last_admin_other", status_code=303)
    username = target.username
    _purge_user(db, target)
    db.commit()
    logger.info(f"Admin '{admin.username}' deleted account '{username}'.")
    return RedirectResponse("/settings/admin/users", status_code=303)


@app.post("/admin/users/{user_id}/reset-link")
def admin_reset_link(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    password: str = Form(...),
):
    # A reset link hands over the account: confirm with the admin's password,
    # like deleting a user.
    if not verify_password(password, admin.hashed_password):
        return RedirectResponse("/settings/admin/users?e=password", status_code=303)
    target = db.get(User, user_id)
    if target is None or target.id == admin.id:
        # The admin changes their own password from Password e dispositivi.
        return RedirectResponse("/settings/admin/users", status_code=303)
    token = password_reset.issue(db, target, created_by=admin)
    db.commit()
    # Flashed through the session to survive the redirect. The cookie is signed,
    # not encrypted, but it only travels between the admin's browser and us,
    # and the users page drops it on the next load.
    request.session["reset_link"] = {
        "username": target.username,
        "url": password_reset.reset_url(WEBAPP_URL, token),
    }
    logger.info(f"Admin '{admin.username}' issued a reset link for '{target.username}'.")
    return RedirectResponse("/settings/admin/users", status_code=303)


def main():
    """Entry point for the web application."""
    import os

    import uvicorn

    uvicorn.run(
        "usciamo.webapp.app:app",
        host=os.getenv("UVICORN_HOST", "127.0.0.1"),
        port=int(os.getenv("UVICORN_PORT", "8000")),
        reload=os.getenv("UVICORN_RELOAD", "true").lower() == "true",
    )


if __name__ == "__main__":
    main()
