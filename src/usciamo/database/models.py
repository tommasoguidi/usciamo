# database/models.py
"""Accounts only, for now: the invite, slot, option and response tables arrive
with the creator wizard (see .claude/DESIGN.md, data model)."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from usciamo.database.engine import Base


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
