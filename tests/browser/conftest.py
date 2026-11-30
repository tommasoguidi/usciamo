"""Templates in a real browser. Opt-in, since they need Playwright and Chrome:

    uv run --with playwright pytest tests/browser

Each test opens a template under its dev server (sample data, the app's own
rules, no database) in Chrome at phone size. Without Playwright or Chrome the
tests are skipped, so the plain `uv run pytest` never depends on them. The few
tests of the panel's own scripts open the real app instead (`panel`), over the
tests' in-memory database.

Nothing leaves the machine: the song's clip is answered here, with a second of
silence, in place of Apple's host, and so is the stylesheet the panel asks a
CDN for in development. The page's clock is pinned before the dates of the
samples, so that "mancano N giorni" means the same in a year.
"""

import io
import json
import threading
import time
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

import pytest
import uvicorn

from usciamo.config import TEMPLATES_DIR
from usciamo.landing import devserver

SAMPLES = Path(__file__).parent / "samples"
PHONE = {"width": 390, "height": 844}
NARROW = {"width": 320, "height": 568}
# The samples' dates start on 2026-12-04.
NOW = datetime(2026, 11, 29, 12, 0)
CLIP_HOST = "https://audio-ssl.itunes.apple.com/**"
STYLES_CDN = "https://cdn.tailwindcss.com/**"


def _silence() -> bytes:
    clip = io.BytesIO()
    with wave.open(clip, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * 8000)
    return clip.getvalue()


class Served:
    """An app on a port of its own, served from a thread of this process."""

    def __init__(self, app):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.url = ""

    def start(self):
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "the dev server did not start"
            time.sleep(0.02)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        return self

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(5)


class Dev(Served):
    """One template under its dev server."""

    def __init__(self, folder: Path, sample: Path | None):
        super().__init__(devserver.create_app(folder, sample))

    def answer(self) -> dict | None:
        """The answer the server holds: what the page sent, once accepted."""
        with urllib.request.urlopen(f"{self.url}/i/dev/data") as response:
            return json.load(response)["invite"]["previous_answer"]

    def wait_for_answer(self, timeout: float = 5) -> dict:
        deadline = time.monotonic() + timeout
        while (stored := self.answer()) is None:
            assert time.monotonic() < deadline, "no answer reached the server"
            time.sleep(0.05)
        return stored


@pytest.fixture(autouse=True)
def same_day(today):
    """The app's calendar on the day of the page's clock (NOW), so that the
    invites these tests store keep their dates ahead of them."""
    assert today == NOW.date()


@pytest.fixture(scope="session")
def chrome():
    sync_api = pytest.importorskip(
        "playwright.sync_api", reason="needs Playwright: uv run --with playwright pytest tests/browser"
    )
    with sync_api.sync_playwright() as playwright:
        try:
            # As on a phone: no sound before the page has been tapped.
            browser = playwright.chromium.launch(
                channel="chrome", headless=True, args=["--autoplay-policy=document-user-activation-required"]
            )
        except sync_api.Error as e:
            pytest.skip(f"needs Chrome: {e}")
        yield browser
        browser.close()


@pytest.fixture
def dev(tmp_path):
    """Starts a template's dev server: dev("starter") for the built-in sample,
    dev("starter", sample="bare") for one of the files in samples/, and
    dev("starter", changes={"recipient_gender": "m"}) for the built-in sample
    with some of it changed."""
    started: list[Dev] = []

    def start(name: str, sample: str | None = None, changes: dict | None = None) -> Dev:
        folder = next(f for f in (TEMPLATES_DIR / name, TEMPLATES_DIR / f"_{name}") if f.is_dir())
        path = SAMPLES / f"{sample}.json" if sample else None
        if changes is not None:
            path = tmp_path / f"sample-{len(started)}.json"
            path.write_text(json.dumps({**devserver.SAMPLE, "song": devserver.SAMPLE_SONG, **changes}), encoding="utf-8")
        server = Dev(folder, path).start()
        started.append(server)
        return server

    yield start
    for server in started:
        server.stop()


@pytest.fixture
def panel():
    """The real app, panel included, over the tests' in-memory database: what
    a test stores through `db` is what the pages show."""
    from usciamo.webapp.app import app

    server = Served(app).start()
    yield server
    server.stop()


@pytest.fixture
def phone(chrome):
    """Opens an address on a phone-size page with touch: phone(server.url). The
    page carries what went wrong on it (`page.problems`: console errors, which
    is where a policy violation shows, and uncaught exceptions) and the
    requests made for the song's clip (`page.clip_requests`)."""
    contexts = []

    def open_page(url: str, viewport: dict = PHONE):
        context = chrome.new_context(viewport=viewport, has_touch=True, is_mobile=True, device_scale_factor=2)
        contexts.append(context)
        page = context.new_page()
        page.problems = []
        page.clip_requests = []

        def clip(route):
            page.clip_requests.append(route.request.url)
            route.fulfill(status=200, content_type="audio/wav", body=_silence())

        context.route(CLIP_HOST, clip)
        # The panel's pages without their styles: enough for what their scripts do.
        context.route(
            STYLES_CDN,
            lambda route: route.fulfill(status=200, content_type="text/javascript", body="window.tailwind = {};"),
        )
        page.on("console", lambda message: page.problems.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page.problems.append(str(error)))
        page.clock.set_fixed_time(NOW)
        page.goto(url)
        return page

    yield open_page
    for context in contexts:
        context.close()


def fits_the_width(page) -> bool:
    """Nothing sticks out sideways: the page does not scroll horizontally.
    Measured against clientWidth: on a phone window.innerWidth grows with
    whatever sticks out, and would always agree."""
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
