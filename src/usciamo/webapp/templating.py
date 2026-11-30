"""The panel's Jinja environment, in its own module so that the app and its
routers share one without importing each other."""

import datetime as dt
import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

from usciamo.config import WEBAPP_URL
from usciamo.services import clock, notifications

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
    # Called by the pages, so that it follows the configuration as it is.
    push_configured=notifications.configured,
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


def _local(moment: dt.datetime) -> dt.datetime:
    """A stored (naive UTC) timestamp on the creators' clock."""
    return moment.replace(tzinfo=dt.timezone.utc).astimezone()


def local_day(moment: dt.datetime) -> str:
    """ven 4 dic, the day of a stored timestamp."""
    return day_short(_local(moment).date())


def local_date(moment: dt.datetime) -> str:
    """4 dic, the date of a stored timestamp without its weekday."""
    day = _local(moment).date()
    return f"{day.day} {_MONTHS[day.month - 1]}"


def moment_text(moment: dt.datetime) -> str:
    """oggi alle 22:14, ieri alle 22:14, ven 27 nov alle 22:14."""
    local = _local(moment)
    days_ago = (clock.today_local() - local.date()).days
    day = {0: "oggi", 1: "ieri"}.get(days_ago) or day_short(local.date())
    return f"{day} alle {local:%H:%M}"


def times(count: int) -> str:
    """1 volta, 4 volte."""
    return "1 volta" if count == 1 else f"{count} volte"


pages.env.filters.update(
    day_short=day_short,
    slot_text=slot_text,
    local_day=local_day,
    local_date=local_date,
    moment_text=moment_text,
    times=times,
)
