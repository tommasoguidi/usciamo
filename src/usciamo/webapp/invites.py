"""The creator's invites: the wizard that builds a draft one saved step at a
time, the review that publishes it, and the page of a published invite with
its answer and what can still be done to it (untie it from the device that
opened it, duplicate, archive, delete).

Every route loads the invite through `owned_invite`, so someone else's invite
is a 404. A published invite is frozen: its wizard pages lead to its own page.
"""

import datetime as dt
from itertools import zip_longest

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from usciamo.config import WEBAPP_URL
from usciamo.database.engine import get_db
from usciamo.database.models import Invite, User
from usciamo.landing import catalog
from usciamo.services import invites, songs
from usciamo.services.invites import InviteError
from usciamo.services.songs import SongError
from usciamo.webapp.auth import require_user
from usciamo.webapp.templating import day_short, pages

router = APIRouter()

STEPS = ("who", "when", "what", "style")

# Named parts of the day the "quando" step offers, and ideas the "dove" step
# suggests. Both are shortcuts of the pages: the rules accept any text.
SLOT_LABELS = ("pranzo", "aperitivo", "cena", "dopocena")
IDEAS = (
    "Aperitivo", "Cena", "Pizza", "Gelato e passeggiata",
    "Cinema", "Colazione", "Una mostra", "Un concerto",
)

# InviteError codes as copy. Lengths and kinds are capped by the forms, so
# those messages only answer hand-made requests.
ERRORS = {
    "too_long": "Uno dei testi è troppo lungo",
    "too_many_slots": f"Puoi proporre al massimo {invites.MAX_SLOTS} momenti",
    "slot_date": "Una delle date non è valida",
    "slot_time": "Uno degli orari non è valido",
    "slot_past": "Una delle date è già passata: toglila o cambiala",
    "too_many_options": f"Puoi proporre al massimo {invites.MAX_OPTIONS} posti o idee",
    "option_kind": "Una delle proposte non è valida",
    "option_title": "Dai un nome a ogni proposta, o togli quelle vuote",
    "template": "Scegli uno stile per l'invito",
    "gender": "Scelta non valida",
    "recipient": "Manca il nome di chi inviti",
    "sender": "Manca la tua firma",
    "song_gone": "Quella canzone non c'è più su Apple Music: scegline un'altra",
    "song_unavailable": "Non siamo riusciti a prendere la canzone da Apple Music: riprova tra poco, o vai avanti senza",
}


def owned_invite(
    invite_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)
) -> Invite:
    invite = invites.get_owned(db, user, invite_id)
    if invite is None:
        raise HTTPException(status_code=404)
    return invite


async def read_form(request: Request) -> FormData:
    """The raw form, for the steps that post rows of repeated fields: the rows
    are rebuilt by position, so empty values must stay in their place."""
    return await request.form()


def _to(invite: Invite, page: str = "") -> RedirectResponse:
    return RedirectResponse(f"/invites/{invite.id}/{page}".rstrip("/"), status_code=303)


def _after(step: str, invite: Invite, then: str) -> RedirectResponse:
    """Where a saved step leads: the next one, or back to the review it came from."""
    if then == "review" or step == STEPS[-1]:
        return _to(invite, "review")
    return _to(invite, STEPS[STEPS.index(step) + 1])


def _page(request: Request, name: str, user: User, *, error: str | None = None, **context):
    context.update(user=user, error=ERRORS.get(error, "Qualcosa non va, riprova") if error else None)
    return pages.TemplateResponse(request=request, name=name, context=context)


def invite_link(invite: Invite) -> str:
    return f"{WEBAPP_URL}/i/{invite.token}"


# --- STEP 1: PER CHI ---


def _who_page(request, user, invite, values, then="", error=None):
    return _page(
        request, "invite_who.html", user, invite=invite, values=values, then=then, error=error,
        name_max=invites.NAME_MAX, message_max=invites.MESSAGE_MAX,
    )


@router.post("/invites/songs/search")
def search_songs(q: str = Form(""), user: User = Depends(require_user)):
    """Songs for the wizard's search box. A POST, so that the words searched
    stay out of the address and therefore out of the access logs. Each result
    carries its clip's address, for the creator to listen before choosing, and
    its page in the store, which Apple wants linked next to a preview; what is
    saved with an invite is looked up again by id, never taken from the form."""
    try:
        found = songs.search(q)
    except SongError as e:
        return JSONResponse({"error": e.code}, status_code=429 if e.code == "busy" else 503)
    return JSONResponse(
        {
            "songs": [
                {
                    "id": s.track_id, "title": s.title, "artist": s.artist, "album": s.album,
                    "preview_url": s.preview_url, "store_url": s.store_url,
                }
                for s in found
            ]
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/invites/new", response_class=HTMLResponse)
def new_invite_page(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    values = {
        "recipient_name": "",
        "sender_name": invites.last_sender_name(db, user) or "",
        "message": "",
    }
    return _who_page(request, user, None, values)


@router.post("/invites")
def create_invite(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    recipient_name: str = Form(""),
    sender_name: str = Form(""),
    message: str = Form(""),
):
    """The first step saved is what creates the draft: opening the wizard does not."""
    values = {"recipient_name": recipient_name, "sender_name": sender_name, "message": message}
    try:
        invite = invites.create_draft(db, user, **values)
    except InviteError as e:
        db.rollback()
        return _who_page(request, user, None, values, error=e.code)
    db.commit()
    return _to(invite, "when")


@router.get("/invites/{invite_id}/who", response_class=HTMLResponse)
def who_page(
    request: Request,
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    then: str = "",
):
    if not invite.is_draft:
        return _to(invite)
    values = {
        "recipient_name": invite.recipient_name or "",
        "sender_name": invite.sender_name or "",
        "message": invite.message or "",
    }
    return _who_page(request, user, invite, values, then)


@router.post("/invites/{invite_id}/who")
def save_who(
    request: Request,
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    recipient_name: str = Form(""),
    sender_name: str = Form(""),
    message: str = Form(""),
    then: str = Form(""),
):
    if not invite.is_draft:
        return _to(invite)
    values = {"recipient_name": recipient_name, "sender_name": sender_name, "message": message}
    try:
        invites.set_who(invite, **values)
    except InviteError as e:
        db.rollback()
        return _who_page(request, user, invite, values, then, error=e.code)
    db.commit()
    return _after("who", invite, then)


# --- STEP 2: QUANDO ---


def _when_page(request, user, invite, rows, allow_custom, then="", error=None):
    for row in rows:
        try:
            row["day"] = day_short(dt.date.fromisoformat(row["date"].strip()))
        except ValueError:
            row["day"] = row["date"]
    return _page(
        request, "invite_when.html", user, invite=invite, rows=rows, allow_custom=allow_custom,
        then=then, error=error, labels=SLOT_LABELS, max_slots=invites.MAX_SLOTS,
        today=invites.today_local().isoformat(),
    )


@router.get("/invites/{invite_id}/when", response_class=HTMLResponse)
def when_page(
    request: Request,
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    then: str = "",
):
    if not invite.is_draft:
        return _to(invite)
    rows = [
        {
            "date": slot.date.isoformat(),
            "time": slot.time.strftime("%H:%M") if slot.time else "",
            "label": slot.label or "",
        }
        for slot in invite.slots
    ]
    return _when_page(request, user, invite, rows, invite.allow_custom_slot, then)


@router.post("/invites/{invite_id}/when")
def save_when(
    request: Request,
    db: Session = Depends(get_db),
    form: FormData = Depends(read_form),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    if not invite.is_draft:
        return _to(invite)
    then = form.get("then", "")
    allow_custom = form.get("allow_custom") == "on"
    rows = [
        {"date": date, "time": time, "label": label}
        for date, time, label in zip_longest(
            form.getlist("slot_date"), form.getlist("slot_time"), form.getlist("slot_label"),
            fillvalue="",
        )
        if date.strip()
    ]
    try:
        slots = [invites.parse_slot(row["date"], row["time"], row["label"]) for row in rows]
        invites.set_slots(invite, slots, allow_custom=allow_custom)
    except InviteError as e:
        db.rollback()
        return _when_page(request, user, invite, rows, allow_custom, then, error=e.code)
    db.commit()
    return _after("when", invite, then)


# --- STEP 3: DOVE O COSA ---


def _what_page(request, user, invite, rows, allow_custom, then="", error=None):
    return _page(
        request, "invite_what.html", user, invite=invite, rows=rows, allow_custom=allow_custom,
        then=then, error=error, ideas=IDEAS, max_options=invites.MAX_OPTIONS,
    )


@router.get("/invites/{invite_id}/what", response_class=HTMLResponse)
def what_page(
    request: Request,
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    then: str = "",
):
    if not invite.is_draft:
        return _to(invite)
    rows = [
        {"kind": o.kind, "title": o.title, "note": o.note or "", "address": o.address or ""}
        for o in invite.options
    ]
    return _what_page(request, user, invite, rows, invite.allow_custom_option, then)


@router.post("/invites/{invite_id}/what")
def save_what(
    request: Request,
    db: Session = Depends(get_db),
    form: FormData = Depends(read_form),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    if not invite.is_draft:
        return _to(invite)
    then = form.get("then", "")
    allow_custom = form.get("allow_custom") == "on"
    rows = [
        {"kind": kind, "title": title, "note": note, "address": address}
        for kind, title, note, address in zip_longest(
            form.getlist("option_kind"), form.getlist("option_title"),
            form.getlist("option_note"), form.getlist("option_address"),
            fillvalue="",
        )
        # A row added and left blank is not a proposal.
        if (title + note + address).strip()
    ]
    try:
        options = [
            invites.parse_option(row["kind"], row["title"], row["note"], row["address"])
            for row in rows
        ]
        invites.set_options(invite, options, allow_custom=allow_custom)
    except InviteError as e:
        db.rollback()
        return _what_page(request, user, invite, rows, allow_custom, then, error=e.code)
    db.commit()
    return _after("what", invite, then)


# --- STEP 4: STILE ---


def _save_song(invite: Invite, song_id: str) -> None:
    """The song the style step posted, as a track id: none, the one the draft
    already has (kept as it is, without asking Apple again), or a new one. Only
    the id comes from the form: title and addresses are the ones Apple gave to
    this server."""
    song_id = song_id.strip()
    if not song_id:
        invites.set_song(invite, None)
        return
    if not (song_id.isascii() and song_id.isdigit() and len(song_id) <= 15):
        raise InviteError("song_gone")
    track_id = int(song_id)
    if track_id == invite.song_track_id:
        return
    try:
        invites.set_song(invite, songs.pick(track_id))
    except SongError as e:
        raise InviteError("song_gone" if e.code == "gone" else "song_unavailable") from None


def _style_page(request, user, invite, selected, gag_enabled, gender, then="", error=None):
    offered = list(catalog.offered().values())
    if selected is None and len(offered) == 1:
        selected = offered[0].slug
    response = _page(
        request, "invite_style.html", user, invite=invite, templates=offered, selected=selected,
        gag_enabled=gag_enabled, gender=gender, then=then, error=error, term_max=songs.TERM_MAX,
    )
    # A creator may listen to a preview here, which their browser asks of
    # Apple: that request does not say which site it comes from.
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/invites/{invite_id}/style", response_class=HTMLResponse)
def style_page(
    request: Request,
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    then: str = "",
):
    if not invite.is_draft:
        return _to(invite)
    return _style_page(
        request, user, invite, invite.template_slug, invite.gag_enabled,
        invite.recipient_gender or "", then,
    )


@router.post("/invites/{invite_id}/style")
def save_style(
    request: Request,
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
    template: str = Form(""),
    sincere: str = Form(""),
    gender: str = Form(""),
    song_id: str = Form(""),
    then: str = Form(""),
):
    if not invite.is_draft:
        return _to(invite)
    gag_enabled = sincere != "on"
    chosen = catalog.get(template)
    try:
        if chosen is None:
            raise InviteError("template")
        invites.set_style(invite, chosen, gag_enabled=gag_enabled, recipient_gender=gender or None)
        # A template with no player has just dropped the song, whatever was posted.
        if chosen.song:
            _save_song(invite, song_id)
    except InviteError as e:
        # The page comes back with the song the draft had: the one that could
        # not be taken is named by the error.
        db.rollback()
        return _style_page(
            request, user, invite, chosen.slug if chosen else None, gag_enabled, gender, then,
            error=e.code,
        )
    db.commit()
    return _after("style", invite, then)


# --- REVIEW, PUBLICATION, THE INVITE'S PAGE ---


@router.get("/invites/{invite_id}/review", response_class=HTMLResponse)
def review_page(
    request: Request,
    rest: str = "",
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    if not invite.is_draft:
        return _to(invite)
    template = catalog.get(invite.template_slug)
    problems = [ERRORS[code] for code in invites.publish_problems(invite, template)]
    return _page(
        request, "invite_review.html", user, invite=invite, template=template, problems=problems,
        # `rest` comes with a publication refused for the day: the address may
        # be opened again on a day that would take it.
        resting=bool(rest) and invites.is_day_of_rest(),
    )


@router.post("/invites/{invite_id}/publish")
def publish_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    if not invite.is_draft:
        return _to(invite)
    try:
        invites.publish(invite, catalog.get(invite.template_slug))
    except InviteError as e:
        # The review page finds by itself what is missing; that the day is the
        # wrong one it has to be told.
        db.rollback()
        return _to(invite, "review?rest=1" if e.code == "day_of_rest" else "review")
    db.commit()
    return _to(invite)


@router.get("/invites/{invite_id}", response_class=HTMLResponse)
def invite_page(
    request: Request, invite: Invite = Depends(owned_invite), user: User = Depends(require_user)
):
    if invite.is_draft:
        return _to(invite, "review")
    return _page(
        request, "invite_detail.html", user, invite=invite, link=invite_link(invite),
        template=catalog.resolve(invite.template_slug),
    )


@router.post("/invites/{invite_id}/accept")
def accept_proposal(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    """The creator says yes to the date or place the recipient proposed."""
    try:
        invites.accept_proposal(invite)
        db.commit()
    except InviteError:
        # Nothing to accept (any more): the page shows how things stand.
        db.rollback()
    return _to(invite)


@router.post("/invites/{invite_id}/duplicate")
def duplicate_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    """The way to change a published invite: a new draft, with a link of its own."""
    copy = invites.duplicate(db, invite)
    db.commit()
    return _to(copy, "review")


@router.post("/invites/{invite_id}/untie")
def untie_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    """The creator lets the link be opened by another device: the next one."""
    invites.untie(invite)
    db.commit()
    return _to(invite)


@router.post("/invites/{invite_id}/archive")
def archive_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    invites.set_archived(invite, True)
    db.commit()
    return RedirectResponse("/", status_code=303)


@router.post("/invites/{invite_id}/unarchive")
def unarchive_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    invites.set_archived(invite, False)
    db.commit()
    return _to(invite)


@router.post("/invites/{invite_id}/delete")
def delete_invite(
    db: Session = Depends(get_db),
    invite: Invite = Depends(owned_invite),
    user: User = Depends(require_user),
):
    """Gone at once, with its dates, places and the answer it received."""
    db.delete(invite)
    db.commit()
    return RedirectResponse("/", status_code=303)
