"""The panel's Jinja environment, in its own module so that the app and its
routers share one without importing each other."""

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
