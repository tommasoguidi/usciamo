"""A creator looking at their own invite in a real browser: the SDK says it is
a preview, and gives the way out that the app on a Home Screen does not have."""

import re

import pytest
from conftest import make_invite, make_user, starter_template

from usciamo.database.models import Invite
from usciamo.services import invites
from usciamo.services.songs import Song

from .conftest import NARROW

playwright = pytest.importorskip("playwright.sync_api", reason="needs Playwright")
expect = playwright.expect

SONG = Song(
    41663237, "Nel blu dipinto di blu (Volare)", "Domenico Modugno",
    "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4/volare.m4a",
    "https://music.apple.com/it/album/x/1?i=41663237",
)
# The page as it finds itself inside the app on an iPhone's Home Screen. There
# closing the window is not to be tried: an attempt shows among the page's
# problems.
ON_THE_HOME_SCREEN = """
Object.defineProperty(navigator, "standalone", { value: true });
window.close = () => console.error("window.close() was called");
"""


@pytest.fixture
def invite(db):
    """A published invite of Alice's, with a song."""
    draft = make_invite(db, make_user(db))
    invites.set_song(draft, SONG)
    invites.publish(draft, starter_template())
    db.commit()
    return draft


@pytest.fixture
def creator(panel, phone, invite):
    """Opens a page as Alice, logged in: creator("/i/<token>")."""

    def open_page(path: str, viewport: dict | None = None, standalone: bool = False):
        page = phone(f"{panel.url}/login", **({"viewport": viewport} if viewport else {}))
        if standalone:
            page.add_init_script(ON_THE_HOME_SCREEN)
        page.locator("[name=username]").fill("alice")
        page.locator("[name=password]").fill("testpass123")
        page.locator("button[type=submit]").tap()
        page.wait_for_url(f"{panel.url}/")
        page.goto(f"{panel.url}{path}")
        return page

    return open_page


def close_button(page):
    return page.get_by_role("button", name="Chiudi", exact=True)


def test_a_preview_says_so_and_closing_it_leads_back_to_the_invite(creator, invite, db):
    page = creator(f"/i/{invite.token}")
    expect(page.get_by_text("Anteprima: non registra nulla")).to_be_visible()
    expect(page.locator("[data-usciamo-song]")).to_have_attribute("data-state", "waiting")
    close_button(page).tap()
    # This tab was not opened for the preview, so the browser keeps it: the
    # invite's page takes its place.
    page.wait_for_url(re.compile(rf"/invites/{invite.id}$"))
    # The tap on the button was not the tap that starts the song, and a
    # preview leaves no trace.
    assert page.clip_requests == []
    db.expire_all()
    assert db.get(Invite, invite.id).first_opened_at is None
    assert page.problems == []


def test_inside_the_app_closing_goes_straight_to_the_invite(creator, invite):
    page = creator(f"/i/{invite.token}", standalone=True)
    assert page.evaluate("navigator.standalone") is True
    close_button(page).tap()
    page.wait_for_url(re.compile(rf"/invites/{invite.id}$"))
    # No attempt at closing the app's only window.
    assert page.problems == []


def test_opened_from_the_panel_in_a_tab_of_its_own_the_preview_closes(creator, invite, panel):
    page = creator(f"/invites/{invite.id}")
    with page.context.expect_page() as opened:
        page.get_by_role("link", name="Guarda l'anteprima").tap()
    preview = opened.value
    expect(close_button(preview)).to_be_visible()
    with preview.expect_event("close"):
        try:
            close_button(preview).tap()
        except playwright.Error:
            # The tab went away under the tap, before the tap could report: the point.
            pass
    # The panel's tab is still where it was.
    assert page.url == f"{panel.url}/invites/{invite.id}"


def test_the_label_fits_a_narrow_phone_and_leaves_the_page_to_the_taps(creator, invite):
    page = creator(f"/i/{invite.token}", viewport=NARROW)
    button = close_button(page)
    expect(button).to_be_visible()
    box = button.evaluate(
        """b => { const pill = b.parentElement.getBoundingClientRect(), own = b.getBoundingClientRect();
                  return { left: pill.left, right: pill.right, width: innerWidth, height: own.height, buttonWidth: own.width,
                           through: getComputedStyle(b.parentElement).pointerEvents, own: getComputedStyle(b).pointerEvents }; }"""
    )
    assert box["left"] >= 0 and box["right"] <= box["width"], box
    assert box["height"] >= 36 and box["buttonWidth"] >= 44, box
    # Only the button takes taps: the rest of the label lets them reach the page.
    assert (box["through"], box["own"]) == ("none", "auto")


def test_a_recipient_gets_no_label_and_no_button(panel, phone, invite):
    page = phone(f"{panel.url}/i/{invite.token}")
    expect(page.locator("#ask h1")).to_be_visible()
    expect(close_button(page)).to_have_count(0)
    expect(page.get_by_text("Anteprima")).to_have_count(0)
