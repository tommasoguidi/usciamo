"""A creator looking at their own invite in a real browser: the SDK says it is
a preview, and gives the way out that the app on a Home Screen does not have,
back to where the creator came from."""

import re

import pytest
from conftest import make_invite, make_user, starter_template

from usciamo.database.models import Invite, User
from usciamo.services import invites
from usciamo.services.songs import Song

from .conftest import NARROW

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

SONG = Song(
    41663237, "Nel blu dipinto di blu (Volare)", "Domenico Modugno",
    "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4/volare.m4a",
    "https://music.apple.com/it/album/x/1?i=41663237",
)
# The window is never to be closed: it may be the only one of the app on a
# Home Screen. An attempt shows among the page's problems.
NO_CLOSING = 'window.close = () => console.error("window.close() was called");'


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

    def open_page(path: str, viewport: dict | None = None, script: str | None = None):
        page = phone(f"{panel.url}/login", **({"viewport": viewport} if viewport else {}))
        if script:
            page.add_init_script(script)
        page.locator("[name=username]").fill("alice")
        page.locator("[name=password]").fill("testpass123")
        page.locator("button[type=submit]").tap()
        page.wait_for_url(f"{panel.url}/")
        page.goto(f"{panel.url}{path}")
        return page

    return open_page


def close_button(page):
    return page.get_by_role("button", name="Chiudi", exact=True)


def open_preview(page):
    """Taps the panel's "Anteprima": the preview takes the place of the page,
    in the same window."""
    page.get_by_role("link", name="Anteprima").tap()
    expect(close_button(page)).to_be_visible()
    assert len(page.context.pages) == 1


def test_a_preview_says_so_and_closing_it_leads_back_to_the_list_it_was_opened_from(creator, invite, db, panel):
    page = creator("/?f=waiting", script=NO_CLOSING)
    open_preview(page)
    expect(page.get_by_text("Anteprima: non registra nulla")).to_be_visible()
    expect(page.locator("[data-usciamo-song]")).to_have_attribute("data-state", "waiting")
    close_button(page).tap()
    # The list, on the view it was on: not the invite's page.
    page.wait_for_url(f"{panel.url}/?f=waiting")
    expect(page.get_by_role("heading", name="I tuoi inviti")).to_be_visible()
    # The tap on the button was not the tap that starts the song, a preview
    # leaves no trace, and nothing tried to close the app's only window.
    assert page.clip_requests == []
    db.expire_all()
    assert db.get(Invite, invite.id).first_opened_at is None
    assert page.problems == []


def test_opened_from_the_invites_page_it_closes_back_to_it_and_can_be_opened_again(creator, invite, panel):
    page = creator(f"/invites/{invite.id}", script=NO_CLOSING)
    open_preview(page)
    close_button(page).tap()
    page.wait_for_url(f"{panel.url}/invites/{invite.id}")
    # Forward again: the preview is as it was left, and still closes.
    page.go_forward()
    expect(close_button(page)).to_be_enabled()
    close_button(page).tap()
    page.wait_for_url(f"{panel.url}/invites/{invite.id}")
    assert page.problems == []


def test_with_no_page_to_go_back_to_the_invites_page_is_the_way_out(panel, phone, invite):
    # The cookie of a session, without a page before the preview in this tab:
    # the link opened by hand in a tab of its own.
    page = phone("about:blank")
    page.add_init_script(NO_CLOSING)
    page.context.request.post(f"{panel.url}/login", form={"username": "alice", "password": "testpass123"})
    page.goto(f"{panel.url}/i/{invite.token}")
    close_button(page).tap()
    page.wait_for_url(f"{panel.url}/invites/{invite.id}")
    # The tab stays, with the panel in it: nothing tried to close it.
    assert page.problems == []


def test_a_draft_previewed_from_its_review_closes_back_to_it(creator, db, panel):
    draft = make_invite(db, db.query(User).one())
    page = creator(f"/invites/{draft.id}/review", script=NO_CLOSING)
    open_preview(page)
    close_button(page).tap()
    page.wait_for_url(f"{panel.url}/invites/{draft.id}/review")
    assert page.problems == []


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
