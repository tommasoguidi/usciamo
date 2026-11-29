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
from dataclasses import dataclass

from sqlalchemy.orm import Session, selectinload

from usciamo.database.models import Invite, InviteOption, InviteResponse, InviteSlot, User
from usciamo.landing.registry import TemplateInfo
from usciamo.services.clock import now_utc_naive, today_local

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

# The ways a creator can look at their invites. Each maps to the statuses it
# shows; archived invites appear in their own view only.
VIEWS = {
    "all": ("draft", "sent", "seen", "yes", "no", "maybe"),
    "waiting": ("sent", "seen"),
    "answered": ("yes", "no", "maybe"),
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


def publish(invite: Invite, template: TemplateInfo | None) -> None:
    """Make the link live and freeze the invite."""
    _ensure_draft(invite)
    problems = publish_problems(invite, template)
    if problems:
        raise InviteError(problems[0])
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
