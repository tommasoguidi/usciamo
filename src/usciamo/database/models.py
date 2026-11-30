# database/models.py
"""Accounts, and the invites creators build: an invite with the dates and the
places or activities it proposes, and the one answer its recipient gives. Then
the devices a creator is notified on, and the notifications owed to them."""

import secrets

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Time
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from usciamo.database.engine import Base
from usciamo.services.clock import now_utc_naive


def _new_token() -> str:
    """The unguessable part of an invite's link (128 bits)."""
    return secrets.token_urlsafe(16)


class User(Base):
    """A creator: someone who makes invitations. Recipients never get an account."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False, index=True)
    hashed_password = Column(String, nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=func.now())
    # Copied into the session at login; bumping it (password change or reset,
    # "Esci ovunque") invalidates every session issued before.
    session_version = Column(Integer, default=0, server_default="0", nullable=False)
    # Which notifications the creator wants, on whichever devices they
    # switched them on (services/notifications.py).
    notify_opened = Column(Boolean, default=True, server_default="1", nullable=False)
    notify_answered = Column(Boolean, default=True, server_default="1", nullable=False)
    notify_turned_away = Column(Boolean, default=True, server_default="1", nullable=False)

    codes_created = relationship(
        "SignupCode", foreign_keys="SignupCode.created_by", back_populates="creator"
    )


class SignupCode(Base):
    """Single-use code that lets a new creator sign up (poghiamo calls these
    invites; here the word belongs to the date invitations). Valid 7 days,
    revocable, generated with `secrets` by an admin."""

    __tablename__ = "signup_codes"

    id = Column(Integer, primary_key=True)
    code = Column(String, unique=True, nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    used_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    revoked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=func.now())
    used_at = Column(DateTime, nullable=True)

    creator = relationship("User", foreign_keys=[created_by], back_populates="codes_created")
    used_by_user = relationship("User", foreign_keys=[used_by])


class PasswordResetToken(Base):
    """A pending password reset link. Only the SHA-256 of the token is stored;
    links expire after 72 hours and the scheduler purges them nightly."""

    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=func.now())

    user = relationship("User", foreign_keys=[user_id])


class Invite(Base):
    """A date invitation. It is a draft until published, which makes its link
    live and freezes it: the recipient's answer points at its slots and options."""

    __tablename__ = "invites"

    id = Column(Integer, primary_key=True)
    owner_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token = Column(String, unique=True, nullable=False, index=True, default=_new_token)

    recipient_name = Column(String, nullable=True)
    # "f" or "m", kept only when the chosen template declines words by gender.
    recipient_gender = Column(String, nullable=True)
    sender_name = Column(String, nullable=True)
    message = Column(String, nullable=True)

    template_slug = Column(String, nullable=True)
    # Stamped at publication, for the record: a template has one version on disk.
    template_version = Column(String, nullable=True)
    gag_enabled = Column(Boolean, default=True, nullable=False)
    allow_custom_slot = Column(Boolean, default=True, nullable=False)
    allow_custom_option = Column(Boolean, default=True, nullable=False)

    # The song the invite plays, if any: an Apple preview found by search
    # (services/songs.py). The track id is what a clip that has moved is looked
    # up again by; the two addresses are Apple's, the clip and the store page.
    song_track_id = Column(Integer, nullable=True)
    song_title = Column(String, nullable=True)
    song_artist = Column(String, nullable=True)
    song_preview_url = Column(String, nullable=True)
    song_store_url = Column(String, nullable=True)

    # Dodges of the No. They can happen before any answer exists, so the count
    # lives here and not on the response.
    no_attempts = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime, default=now_utc_naive, nullable=False)
    updated_at = Column(DateTime, default=now_utc_naive, onupdate=now_utc_naive, nullable=False)
    published_at = Column(DateTime, nullable=True)
    first_opened_at = Column(DateTime, nullable=True)
    # The latest opening the recipient's page reported; the first, until a second.
    last_opened_at = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)

    # One device per invite: the hash of the key left in the first browser
    # that opened it (None until then, and again once the creator unties it),
    # and the last time another browser was turned away.
    device_key_hash = Column(String, nullable=True)
    turned_away_at = Column(DateTime, nullable=True)

    # passive_deletes: the database cascades (ON DELETE CASCADE), also for the
    # bulk deletes that never load these rows.
    slots = relationship(
        "InviteSlot",
        order_by="InviteSlot.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    options = relationship(
        "InviteOption",
        order_by="InviteOption.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    response = relationship(
        "InviteResponse", uselist=False, cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def is_draft(self) -> bool:
        return self.published_at is None

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    @property
    def has_song(self) -> bool:
        return self.song_track_id is not None

    @property
    def is_tied(self) -> bool:
        """Whether a device holds the invite: no other one opens it."""
        return self.device_key_hash is not None

    @property
    def status(self) -> str:
        """draft, sent, seen, proposal (a yes that proposes another date or
        place and waits for the creator), or the answer itself (yes, no,
        maybe). Derived from what happened, never stored; archiving is a
        separate flag."""
        if self.published_at is None:
            return "draft"
        if self.response is not None:
            if self.response.pending:
                return "proposal"
            return self.response.answer
        if self.first_opened_at is not None:
            return "seen"
        return "sent"


class InviteSlot(Base):
    """A concrete moment the creator proposes: a day, with a time, a named part
    of the day (aperitivo, cena), both or neither."""

    __tablename__ = "invite_slots"

    id = Column(Integer, primary_key=True)
    invite_id = Column(
        Integer, ForeignKey("invites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date = Column(Date, nullable=False)
    time = Column(Time, nullable=True)
    label = Column(String, nullable=True)
    position = Column(Integer, default=0, nullable=False)


class InviteOption(Base):
    """A place or an activity the creator proposes."""

    __tablename__ = "invite_options"

    id = Column(Integer, primary_key=True)
    invite_id = Column(
        Integer, ForeignKey("invites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind = Column(String, nullable=False)  # place | activity
    title = Column(String, nullable=False)
    note = Column(String, nullable=True)
    address = Column(String, nullable=True)
    position = Column(Integer, default=0, nullable=False)


class InviteResponse(Base):
    """The recipient's answer, one per invite: changing it overwrites the row."""

    __tablename__ = "invite_responses"

    id = Column(Integer, primary_key=True)
    invite_id = Column(
        Integer, ForeignKey("invites.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    answer = Column(String, nullable=False)  # yes | no | maybe
    slot_id = Column(Integer, ForeignKey("invite_slots.id", ondelete="SET NULL"), nullable=True)
    custom_slot = Column(String, nullable=True)
    option_id = Column(Integer, ForeignKey("invite_options.id", ondelete="SET NULL"), nullable=True)
    custom_option = Column(String, nullable=True)
    note = Column(String, nullable=True)
    # When the creator agreed to what the recipient proposed. Empty again as
    # soon as the recipient answers anew.
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=now_utc_naive, nullable=False)
    updated_at = Column(DateTime, default=now_utc_naive, onupdate=now_utc_naive, nullable=False)

    slot = relationship("InviteSlot")
    option = relationship("InviteOption")

    @property
    def has_proposal(self) -> bool:
        """A yes that proposes its own date or place instead of picking one."""
        return self.answer == "yes" and bool(self.custom_slot or self.custom_option)

    @property
    def pending(self) -> bool:
        """Nothing is settled yet: the proposal waits for the creator's yes."""
        return self.has_proposal and self.accepted_at is None


class PushSubscription(Base):
    """One browser, or installed app, in which a creator switched notifications
    on (Web Push). `endpoint` is the address its push service gave it; p256dh
    and auth are the keys that encrypt a notification for that device alone.
    `device` is a coarse label for the list (iPhone, Android): the full
    User-Agent is not kept."""

    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    endpoint = Column(String, unique=True, nullable=False)
    p256dh = Column(String, nullable=False)
    auth = Column(String, nullable=False)
    device = Column(String, nullable=True)
    created_at = Column(DateTime, default=now_utc_naive, nullable=False)
    last_success_at = Column(DateTime, nullable=True)


class Notification(Base):
    """A notification owed to a creator about one of their invites: written
    when the thing happens, sent by the scheduler a few seconds later and then
    deleted, as it is when it is given up on. What it says is decided when it
    is sent, from the invite as it is then."""

    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invite_id = Column(
        Integer, ForeignKey("invites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind = Column(String, nullable=False)  # opened | answered | changed
    created_at = Column(DateTime, default=now_utc_naive, nullable=False)
    # Failed deliveries so far, and when the last one was: a retry waits.
    attempts = Column(Integer, default=0, nullable=False)
    tried_at = Column(DateTime, nullable=True)
