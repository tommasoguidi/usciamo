"""The panel's Jinja environment, in its own module so that the app and its
routers share one without importing each other."""

import datetime as dt
import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

from usciamo.config import WEBAPP_URL

WEBAPP_DIR = Path(__file__).parent

pages = Jinja2Templates(directory=str(WEBAPP_DIR / "pages"))
# Tailwind from the CDN in dev (no built tailwind.css), pre-built CSS in Docker.
_tailwind_css = WEBAPP_DIR / "static" / "tailwind.css"


def asset_version(path: Path) -> str:
    """Short content hash for cache-busting a static file's URL."""
    if not path.exists():
        return "dev"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


pages.env.globals.update(
    tailwind_dev=not _tailwind_css.exists(),
    css_version=asset_version(_tailwind_css),
    webapp_url=WEBAPP_URL,
)

# Italian dates by hand: the copy must not depend on the server's locale.
_DAYS = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")
_MONTHS = ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")


def day_short(day: dt.date) -> str:
    """ven 4 dic"""
    return f"{_DAYS[day.weekday()]} {day.day} {_MONTHS[day.month - 1]}"


def slot_text(slot) -> str:
    """ven 4 dic, 20:30, cena: a proposed moment, with whatever it specifies."""
    parts = [day_short(slot.date)]
    if slot.time:
        parts.append(slot.time.strftime("%H:%M"))
    if slot.label:
        parts.append(slot.label)
    return ", ".join(parts)


def local_day(moment: dt.datetime) -> str:
    """The day of a stored (naive UTC) timestamp, on the creators' calendar."""
    return day_short(moment.replace(tzinfo=dt.timezone.utc).astimezone().date())


pages.env.filters.update(day_short=day_short, slot_text=slot_text, local_day=local_day)
