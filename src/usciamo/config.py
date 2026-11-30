"""Centralized configuration: all environment variables in one place."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Database
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./usciamo.db")

# Webapp
WEBAPP_URL: str = os.getenv("WEBAPP_URL", "http://localhost:8000")

# Auth
SECRET_KEY: str = os.getenv("SECRET_KEY", "CHANGE-ME-IN-PRODUCTION")
# Secure cookie: disable only for local development over plain http.
SESSION_HTTPS_ONLY: bool = os.getenv("SESSION_HTTPS_ONLY", "true").lower() == "true"

# Admin seeding (optional: set to bootstrap an admin account on startup)
ADMIN_USERNAME: str = os.getenv("ADMIN_USERNAME", "")
ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "")

# Push notifications (Web Push). The VAPID key pair, base64url, made once by
# `usciamo-admin vapid-keys`; without it the app runs with notifications off.
# The subject is the contact the browsers' push services ask of a sender, a
# https: or mailto: address: by default the site itself, when it is on https.
VAPID_PUBLIC_KEY: str = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY: str = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_SUBJECT: str = os.getenv("VAPID_SUBJECT", "").strip() or (
    WEBAPP_URL if WEBAPP_URL.startswith("https://") else ""
)

# Backups
BACKUP_DIR: str = os.getenv("BACKUP_DIR", "./backups")
BACKUP_KEEP: int = int(os.getenv("BACKUP_KEEP", 14))

# Invite templates. The default is the repo's templates/ folder, which is where
# it sits in a source checkout (src/usciamo/config.py is three levels down); the
# Docker image sets TEMPLATES_DIR explicitly. EXTRA_TEMPLATES_DIRS holds private
# templates kept outside the repo.
TEMPLATES_DIR: Path = Path(
    os.getenv("TEMPLATES_DIR") or Path(__file__).resolve().parents[2] / "templates"
)
EXTRA_TEMPLATES_DIRS: list[Path] = [
    Path(p) for p in os.getenv("EXTRA_TEMPLATES_DIRS", "").split(os.pathsep) if p.strip()
]
# Development only: also offer creators the templates whose folder starts with
# "_" (the starter), which are otherwise hidden.
OFFER_HIDDEN_TEMPLATES: bool = os.getenv("OFFER_HIDDEN_TEMPLATES", "false").lower() == "true"
