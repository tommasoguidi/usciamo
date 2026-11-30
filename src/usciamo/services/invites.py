"""Invites: the rules a creator's input must respect, and what can be done to
an invite in each stage of its life.

A draft takes any change and may be incomplete; `publish` checks it, makes its
link live and freezes it. Functions here change the session and leave the
commit to the caller. Broken rules raise InviteError with a code the pages turn
into copy.

The limits are part of the contract with templates: templates/README.md states
the same numbers, keep the two in sync.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
from dataclasses import dataclass

from sqlalchemy.orm import Session, selectinload

from usciamo.database.models import Invite, InviteOption, InviteResponse, InviteSlot, User
from usciamo.landing.registry import TemplateInfo
from usciamo.services.clock import now_utc_naive, today_local
from usciamo.services.songs import Song

MAX_SLOTS = 6
MAX_OPTIONS = 6
NAME_MAX = 40
MESSAGE_MAX = 300
SLOT_LABEL_MAX = 30
OPTION_TITLE_MAX = 80
OPTION_NOTE_MAX = 140
OPTION_ADDRESS_MAX = 120

GENDERS = ("f", "m")
OPTION_KINDS = ("place", "activity")

# What a recipient may write in an answer (templates/README.md, "Answer").
CUSTOM_MAX = 200
ANSWER_NOTE_MAX = 500
ANSWER_KEYS = frozenset(
    {"answer", "slot_id", "custom_slot", "option_id", "custom_option", "note", "no_attempts"}
)

# The ways a creator can look at their invites. Each maps to the statuses it
# shows; archived invites appear in their own view only.
VIEWS = {
    "all": ("draft", "sent", "seen", "proposal", "yes", "no", "maybe"),
    "waiting": ("sent", "seen"),
    "answered": ("proposal", "yes", "no", "maybe"),
    "drafts": ("draft",),
}
ARCHIVED_VIEW = "archived"


class InviteError(ValueError):
    """A rule broken by the input, or an action the invite's stage forbids."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SlotInput:
    date: dt.date
    time: dt.time | None = None
    label: str | None = None


@dataclass(frozen=True)
class OptionInput:
    kind: str
    title: str
    note: str | None = None
    address: str | None = None


@dataclass(frozen=True)
class AnswerInput:
    """An answer that passed `check_answer`, with ids resolved to rows."""

    answer: str
    slot_id: int | None = None
    custom_slot: str | None = None
    option_id: int | None = None
    custom_option: str | None = None
    note: str | None = None
    no_attempts: int | None = None


def _text(value: str | None, max_len: int) -> str | None:
    """Trimmed text, None when empty. The forms cap lengths themselves, so an
    overflow only comes from a hand-made request."""
    value = (value or "").strip()
    if len(value) > max_len:
        raise InviteError("too_long")
    return value or None


def parse_slot(date: str, time: str = "", label: str = "") -> SlotInput:
    """A slot from form fields: an ISO date, an optional HH:MM, an optional label."""
    try:
        day = dt.date.fromisoformat(date.strip())
    except ValueError:
        raise InviteError("slot_date") from None
    at = None
    if time.strip():
        try:
            at = dt.time.fromisoformat(time.strip()).replace(second=0, microsecond=0, tzinfo=None)
        except ValueError:
            raise InviteError("slot_time") from None
    return SlotInput(day, at, _text(label, SLOT_LABEL_MAX))


def parse_option(kind: str, title: str, note: str = "", address: str = "") -> OptionInput:
    """An option from form fields. Only a place carries an address."""
    if kind not in OPTION_KINDS:
        raise InviteError("option_kind")
    clean_title = _text(title, OPTION_TITLE_MAX)
    if clean_title is None:
        raise InviteError("option_title")
    clean_address = _text(address, OPTION_ADDRESS_MAX) if kind == "place" else None
    return OptionInput(kind, clean_title, _text(note, OPTION_NOTE_MAX), clean_address)


def _ensure_draft(invite: Invite) -> None:
    if not invite.is_draft:
        raise InviteError("frozen")


def get_owned(db: Session, owner: User, invite_id: int) -> Invite | None:
    """The invite, only if it belongs to this creator: every panel route goes
    through here, so someone else's invite looks exactly like a missing one."""
    return db.query(Invite).filter(Invite.id == invite_id, Invite.owner_id == owner.id).first()


def find_by_token(db: Session, token: str) -> Invite | None:
    """The invite behind a link, draft or published: who may see it is the
    landing's call."""
    return db.query(Invite).filter(Invite.token == token).first()


def list_owned(db: Session, owner: User) -> list[Invite]:
    """A creator's invites, newest first, with what a list shows of each
    already loaded (the status needs the answer, the cards its date and place)."""
    return (
        db.query(Invite)
        .filter(Invite.owner_id == owner.id)
        .options(
            selectinload(Invite.slots),
            selectinload(Invite.options),
            selectinload(Invite.response).selectinload(InviteResponse.slot),
            selectinload(Invite.response).selectinload(InviteResponse.option),
        )
        .order_by(Invite.created_at.desc(), Invite.id.desc())
        .all()
    )


def in_view(invite: Invite, view: str) -> bool:
    """Whether an invite belongs to a view of the list. The status is derived,
    so views are picked here and not in SQL: a creator has a handful of invites."""
    if view == ARCHIVED_VIEW:
        return invite.is_archived
    return not invite.is_archived and invite.status in VIEWS.get(view, VIEWS["all"])


def last_sender_name(db: Session, owner: User) -> str | None:
    """How the creator signed their latest invite, to prefill the next one."""
    latest = (
        db.query(Invite.sender_name)
        .filter(Invite.owner_id == owner.id, Invite.sender_name.isnot(None))
        .order_by(Invite.created_at.desc(), Invite.id.desc())
        .first()
    )
    return latest[0] if latest else None


def create_draft(
    db: Session, owner: User, *, recipient_name: str = "", sender_name: str = "", message: str = ""
) -> Invite:
    invite = Invite(owner_id=owner.id)
    set_who(invite, recipient_name=recipient_name, sender_name=sender_name, message=message)
    db.add(invite)
    db.flush()
    return invite


def set_who(invite: Invite, *, recipient_name: str, sender_name: str, message: str) -> None:
    _ensure_draft(invite)
    invite.recipient_name = _text(recipient_name, NAME_MAX)
    invite.sender_name = _text(sender_name, NAME_MAX)
    invite.message = _text(message, MESSAGE_MAX)


def set_slots(invite: Invite, slots: list[SlotInput], *, allow_custom: bool) -> None:
    """Replace the proposed moments. They are stored in calendar order, exact
    repeats dropped."""
    _ensure_draft(invite)
    unique = list(dict.fromkeys(slots))
    if len(unique) > MAX_SLOTS:
        raise InviteError("too_many_slots")
    today = today_local()
    if any(slot.date < today for slot in unique):
        raise InviteError("slot_past")
    # Within a day, slots with a time come first and in order.
    unique.sort(key=lambda s: (s.date, s.time is None, s.time or dt.time.min, s.label or ""))
    invite.slots = [
        InviteSlot(date=s.date, time=s.time, label=s.label, position=i)
        for i, s in enumerate(unique)
    ]
    invite.allow_custom_slot = allow_custom


def set_options(invite: Invite, options: list[OptionInput], *, allow_custom: bool) -> None:
    """Replace the proposed places and activities, in the creator's order."""
    _ensure_draft(invite)
    if len(options) > MAX_OPTIONS:
        raise InviteError("too_many_options")
    invite.options = [
        InviteOption(kind=o.kind, title=o.title, note=o.note, address=o.address, position=i)
        for i, o in enumerate(options)
    ]
    invite.allow_custom_option = allow_custom


def set_style(
    invite: Invite, template: TemplateInfo, *, gag_enabled: bool, recipient_gender: str | None
) -> None:
    _ensure_draft(invite)
    if recipient_gender is not None and recipient_gender not in GENDERS:
        raise InviteError("gender")
    invite.template_slug = template.slug
    invite.gag_enabled = gag_enabled
    # A template with no gendered copy has no use for the gender: do not keep it.
    invite.recipient_gender = recipient_gender if template.gendered_copy else None
    # Nor a template with no player for a song.
    if not template.song:
        _write_song(invite, None)


def _write_song(invite: Invite, song: Song | None) -> None:
    invite.song_track_id = song.track_id if song else None
    invite.song_title = song.title if song else None
    invite.song_artist = song.artist if song else None
    invite.song_preview_url = song.preview_url if song else None
    invite.song_store_url = song.store_url if song else None


def set_song(invite: Invite, song: Song | None) -> None:
    """The song a draft will play, or None for none."""
    _ensure_draft(invite)
    _write_song(invite, song)


def refresh_song(invite: Invite, song: Song) -> bool:
    """Apple's current addresses for the song an invite already has, also once
    it is published: the song is the same, only where its clip lives changed.
    True if anything was different."""
    if song.track_id != invite.song_track_id:
        raise InviteError("song")
    moved = (invite.song_preview_url, invite.song_store_url) != (song.preview_url, song.store_url)
    invite.song_preview_url = song.preview_url
    invite.song_store_url = song.store_url
    return moved


def with_song_to_check(db: Session, limit: int = 50) -> list[Invite]:
    """Published invites still waiting for an answer that play a song: the
    ones whose clip is worth checking before the recipient opens them."""
    return (
        db.query(Invite)
        .outerjoin(InviteResponse, InviteResponse.invite_id == Invite.id)
        .filter(
            Invite.published_at.isnot(None),
            Invite.archived_at.is_(None),
            Invite.song_track_id.isnot(None),
            InviteResponse.id.is_(None),
        )
        .order_by(Invite.published_at.desc())
        .limit(limit)
        .all()
    )


def publish_problems(invite: Invite, template: TemplateInfo | None) -> list[str]:
    """What still keeps a draft from being published, as codes; empty when it
    is ready. `template` is the registry's entry for the invite's slug, None if
    the creator picked none or it is gone. Dates and places may be missing: an
    invite can be the bare question."""
    problems = []
    if not invite.recipient_name:
        problems.append("recipient")
    if not invite.sender_name:
        problems.append("sender")
    if template is None or template.slug != invite.template_slug:
        problems.append("template")
    today = today_local()
    if any(slot.date < today for slot in invite.slots):
        problems.append("slot_past")
    return problems


def is_day_of_rest() -> bool:
    """The easter egg: nothing is published on a Sunday, on the creators'
    calendar. The draft stays as it is and goes out from Monday."""
    return today_local().weekday() == 6


def publish(invite: Invite, template: TemplateInfo | None) -> None:
    """Make the link live and freeze the invite."""
    _ensure_draft(invite)
    problems = publish_problems(invite, template)
    if problems:
        raise InviteError(problems[0])
    # Not one of the problems above: the review offers its button as on any
    # other day, and the refusal is the answer to pressing it.
    if is_day_of_rest():
        raise InviteError("day_of_rest")
    invite.template_version = template.version
    invite.published_at = now_utc_naive()


def duplicate(db: Session, invite: Invite) -> Invite:
    """A new draft with the same content and a new link: the way to change an
    invite once it is published. Dates already gone are left behind."""
    today = today_local()
    copy = Invite(
        owner_id=invite.owner_id,
        recipient_name=invite.recipient_name,
        recipient_gender=invite.recipient_gender,
        sender_name=invite.sender_name,
        message=invite.message,
        template_slug=invite.template_slug,
        gag_enabled=invite.gag_enabled,
        allow_custom_slot=invite.allow_custom_slot,
        allow_custom_option=invite.allow_custom_option,
        song_track_id=invite.song_track_id,
        song_title=invite.song_title,
        song_artist=invite.song_artist,
        song_preview_url=invite.song_preview_url,
        song_store_url=invite.song_store_url,
    )
    copy.slots = [
        InviteSlot(date=s.date, time=s.time, label=s.label, position=i)
        for i, s in enumerate(s for s in invite.slots if s.date >= today)
    ]
    copy.options = [
        InviteOption(kind=o.kind, title=o.title, note=o.note, address=o.address, position=i)
        for i, o in enumerate(invite.options)
    ]
    db.add(copy)
    db.flush()
    return copy


def set_archived(invite: Invite, archived: bool) -> None:
    """Archiving only tidies the list: the link keeps working."""
    invite.archived_at = now_utc_naive() if archived else None


def delete_all_of(db: Session, owner_id: int) -> int:
    """Remove every invite of a creator, with slots, options and answers (the
    database cascades). Part of deleting an account."""
    return db.query(Invite).filter(Invite.owner_id == owner_id).delete()


# --- One device per invite ---

# A recipient has no account, so the invite is tied to the first browser that
# opens it: that browser is left a random key (a cookie, set by the landing)
# and the invite keeps the key's hash. A link passed on opens nowhere else,
# until the creator unties the invite.

# How long the creator is not told again that a device was turned away.
TURNED_AWAY_QUIET = dt.timedelta(hours=1)


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def admits(invite: Invite, key: str | None) -> bool:
    """Whether the browser holding `key` may open the invite: any browser
    while no device holds it, then only the one that does."""
    if invite.device_key_hash is None:
        return True
    return bool(key) and hmac.compare_digest(invite.device_key_hash, _key_hash(key))


def tie_to_device(invite: Invite) -> str | None:
    """Tie an invite that no device holds to the browser opening it now.
    Returns the key to leave in that browser, None if the invite is held."""
    if invite.device_key_hash is not None:
        return None
    key = secrets.token_urlsafe(32)
    invite.device_key_hash = _key_hash(key)
    invite.turned_away_at = None
    return key


def turn_away(invite: Invite) -> bool:
    """Note that another device tried to open a held invite. True when it is
    news for the creator: the first try, or one after a quiet while."""
    now = now_utc_naive()
    news = invite.turned_away_at is None or now - invite.turned_away_at >= TURNED_AWAY_QUIET
    invite.turned_away_at = now
    return news


def untie(invite: Invite) -> None:
    """The creator lets go of the device: the next browser that opens the
    invite holds it, and the one that did no longer opens it."""
    invite.device_key_hash = None
    invite.turned_away_at = None


# --- The recipient's side: seen, dodges, the answer ---


# An opening this close to the one before is the same visit: a reload, or a
# tab the phone drew again.
REOPEN_QUIET = dt.timedelta(minutes=5)


def mark_seen(invite: Invite) -> bool:
    """Record the first time the invite was opened; later opens change
    nothing. True if this was that first time."""
    if invite.first_opened_at is not None:
        return False
    invite.first_opened_at = invite.last_opened_at = now_utc_naive()
    return True


def mark_opened(invite: Invite) -> str | None:
    """Record an opening, which the page reports every time it is drawn.
    Returns what it is for the creator: "opened" the first time, "reopened"
    when the recipient comes back after a while, None when it follows the
    opening before it closely."""
    if mark_seen(invite):
        return "opened"
    now = now_utc_naive()
    before = invite.last_opened_at or invite.first_opened_at
    invite.last_opened_at = now
    return "reopened" if now - before >= REOPEN_QUIET else None


def set_dodges(invite: Invite, template: TemplateInfo, count: object) -> None:
    """Take the page's running count of dodged Nos. The stored number only
    grows (a page reloaded starts again from zero) and never passes what the
    template's gag allows, whatever the page claims."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise InviteError("no_attempts")
    limit = template.no_gag_limit if invite.gag_enabled else 0
    invite.no_attempts = max(invite.no_attempts, min(count, limit))


def _pick(payload: dict, axis: str, prefix: str, listed: list, allow_custom: bool, required: bool):
    """One axis of an answer (when, or where): the id of a listed choice, or a
    text of the recipient's own, or nothing. `axis` is also the error's code."""
    raw_id = payload.get(f"{axis}_id")
    custom = _text(payload.get(f"custom_{axis}"), CUSTOM_MAX)
    if raw_id is not None and custom is not None:
        raise InviteError(axis)
    if custom is not None and not allow_custom:
        raise InviteError(axis)
    picked = None
    if raw_id is not None:
        # Ids reach templates as "s12" and "o7" (landing/contract.py).
        ids = {f"{prefix}{row.id}": row.id for row in listed}
        if raw_id not in ids:
            raise InviteError(axis)
        picked = ids[raw_id]
    # With choices listed, a yes takes one of them (or proposes, when allowed).
    # With none listed there is nothing to require.
    if required and listed and picked is None and custom is None:
        raise InviteError(axis)
    return picked, custom


def check_answer(invite: Invite, template: TemplateInfo, payload: object) -> AnswerInput:
    """Hold what a template sent against the invite and the template. Nothing
    is stored: the same check serves the owner's preview and the dev server."""
    if not isinstance(payload, dict) or not payload.keys() <= ANSWER_KEYS:
        raise InviteError("shape")
    # Types first, for every field: a malformed answer is "shape" whichever
    # rule it would also break.
    for key in ("slot_id", "custom_slot", "option_id", "custom_option", "note"):
        if payload.get(key) is not None and not isinstance(payload[key], str):
            raise InviteError("shape")
    answer = payload.get("answer")
    if not isinstance(answer, str) or answer not in template.answers:
        raise InviteError("answer")
    note = _text(payload.get("note"), ANSWER_NOTE_MAX)
    no_attempts = payload.get("no_attempts")
    if no_attempts is not None and (
        isinstance(no_attempts, bool) or not isinstance(no_attempts, int) or no_attempts < 0
    ):
        raise InviteError("no_attempts")
    if answer == "no":
        # Whatever the page had picked before the No, a no carries no date or place.
        return AnswerInput("no", note=note, no_attempts=no_attempts)
    required = answer == "yes"
    slot_id, custom_slot = _pick(
        payload, "slot", "s", invite.slots, invite.allow_custom_slot, required
    )
    option_id, custom_option = _pick(
        payload, "option", "o", invite.options, invite.allow_custom_option, required
    )
    return AnswerInput(answer, slot_id, custom_slot, option_id, custom_option, note, no_attempts)


def record_answer(invite: Invite, template: TemplateInfo, payload: object) -> AnswerInput:
    """Store the recipient's answer: one per invite, a new one overwrites it."""
    checked = check_answer(invite, template, payload)
    response = invite.response or InviteResponse()
    response.answer = checked.answer
    response.slot_id = checked.slot_id
    response.custom_slot = checked.custom_slot
    response.option_id = checked.option_id
    response.custom_option = checked.custom_option
    response.note = checked.note
    # A new answer is a new question to the creator, whatever they had agreed to.
    response.accepted_at = None
    invite.response = response
    if checked.no_attempts is not None:
        set_dodges(invite, template, checked.no_attempts)
    # An answer is proof enough that the invite was opened, should the page's
    # own notice have been lost.
    mark_seen(invite)
    return checked


def accept_proposal(invite: Invite) -> None:
    """The creator agrees to the date or place the recipient proposed: the
    invite stops waiting and counts as a yes. There is no refusing here: a
    proposal that does not work is talked over, and the recipient answers anew."""
    if invite.response is None or not invite.response.pending:
        raise InviteError("no_proposal")
    invite.response.accepted_at = now_utc_naive()
