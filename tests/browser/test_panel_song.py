"""The song section of the wizard's style step in a real browser: searching,
listening before choosing, choosing and removing. The app is the real one;
Apple's search is made up here and its clips are the harness's silence."""

import re
import time

import pytest
from conftest import make_invite, make_user

from usciamo.database.models import Invite
from usciamo.services import invites, songs
from usciamo.services.songs import Song

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

HOST = "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4"
STORE = "https://music.apple.com/it/album/x/1?i="
VOLARE = Song(41663237, "Nel blu dipinto di blu (Volare)", "Domenico Modugno", f"{HOST}/volare.m4a", f"{STORE}41663237")


def result(track_id: int, title: str, artist: str, name: str) -> dict:
    """One song as Apple's search gives it."""
    return {
        "kind": "song", "trackId": track_id, "trackName": title, "artistName": artist,
        "collectionName": "Il meglio", "previewUrl": f"{HOST}/{name}.m4a", "trackViewUrl": f"{STORE}{track_id}",
    }


FOUND = {
    "results": [
        result(41663237, VOLARE.title, VOLARE.artist, "volare"),
        result(2, "Azzurro", "Adriano Celentano", "azzurro"),
    ]
}


@pytest.fixture
def apple(monkeypatch):
    """Apple's search, made up: `apple.answers` is what a call gets (a dict, or
    an exception to raise), `apple.calls` counts them."""
    songs.reset()

    class Apple:
        answers: object = FOUND
        calls = 0

    def fetch(url):
        Apple.calls += 1
        if isinstance(Apple.answers, Exception):
            raise Apple.answers
        return Apple.answers

    monkeypatch.setattr(songs, "_fetch", fetch)
    yield Apple
    songs.reset()


@pytest.fixture
def style_step(panel, phone, db, apple):
    """Opens the style step of a draft of Alice's, logged in: style_step() for
    a draft with no song, style_step(VOLARE) for one that already has it. The
    page carries its invite's id (`page.invite_id`)."""

    def open_step(song: Song | None = None):
        invite = make_invite(db, make_user(db))
        if song:
            invites.set_song(invite, song)
            db.commit()
        page = phone(f"{panel.url}/login")
        page.locator("[name=username]").fill("alice")
        page.locator("[name=password]").fill("testpass123")
        page.locator("button[type=submit]").tap()
        page.wait_for_url(f"{panel.url}/")
        page.goto(f"{panel.url}/invites/{invite.id}/style")
        page.invite_id = invite.id
        return page

    return open_step


def clips_asked(page, expected: list[str]) -> bool:
    """Whether these, and no others, are the clips the page asked for: a
    request leaves a moment after the tap that causes it."""
    deadline = time.monotonic() + 3
    while page.clip_requests != expected and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    return page.clip_requests == expected


def saved(db, page) -> Invite:
    db.expire_all()
    return db.get(Invite, page.invite_id)


def test_a_song_is_searched_heard_and_chosen(style_step, db, apple):
    page = style_step()
    expect(page.locator("#song-section")).to_be_visible()
    expect(page.locator("#song-chosen")).to_be_hidden()
    page.locator("#song-search").fill("volare")
    rows = page.locator("#song-results li")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Nel blu dipinto di blu (Volare)")
    expect(rows.nth(0)).to_contain_text("Domenico Modugno · Il meglio")
    # Typing is one search, made once the typing stops, and nothing was asked of Apple's clips.
    assert apple.calls == 1 and page.clip_requests == []
    expect(page.locator("#song-store")).to_be_hidden()

    first, second = rows.nth(0).locator(".song-listen"), rows.nth(1).locator(".song-listen")
    first.tap()
    expect(first).to_have_attribute("aria-pressed", "true")
    # The song's page in the store goes with the preview that plays.
    expect(page.locator("#song-store")).to_have_attribute("href", f"{STORE}41663237")
    expect(page.locator("#song-store")).to_be_visible()
    # Another one takes its place.
    second.tap()
    expect(second).to_have_attribute("aria-pressed", "true")
    expect(first).to_have_attribute("aria-pressed", "false")
    assert clips_asked(page, [f"{HOST}/volare.m4a", f"{HOST}/azzurro.m4a"]), page.clip_requests
    # The clip ends (here it lasts a second): the button is ready again.
    expect(second).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#song-store")).to_be_hidden()

    rows.nth(1).locator(".song-choose").tap()
    expect(page.locator("#song-chosen")).to_be_visible()
    expect(page.locator("#song-chosen")).to_contain_text("Azzurro")
    expect(page.locator("#song-finder")).to_be_hidden()
    expect(rows.nth(0)).to_be_hidden()
    expect(page.locator("#song-id")).to_have_value("2")

    page.locator("form[action$='/style'] button[type=submit]").tap()
    page.wait_for_url(re.compile(r"/review$"))
    expect(page.locator("body")).to_contain_text("Azzurro")
    invite = saved(db, page)
    assert (invite.song_track_id, invite.song_title, invite.song_preview_url) == (2, "Azzurro", f"{HOST}/azzurro.m4a")
    # Chosen from the results: no second call to Apple.
    assert apple.calls == 1
    assert page.problems == []


def test_the_song_a_draft_has_can_be_heard_and_removed(style_step, db, apple):
    page = style_step(VOLARE)
    chosen = page.locator("#song-chosen")
    expect(chosen).to_be_visible()
    expect(chosen).to_contain_text("Nel blu dipinto di blu (Volare)")
    expect(page.locator("#song-finder")).to_be_hidden()
    assert page.clip_requests == []

    chosen.locator(".song-listen").tap()
    expect(chosen.locator(".song-listen")).to_have_attribute("aria-pressed", "true")
    assert clips_asked(page, [VOLARE.preview_url]), page.clip_requests
    # Stopped by the same button.
    chosen.locator(".song-listen").tap()
    expect(chosen.locator(".song-listen")).to_have_attribute("aria-pressed", "false")

    page.locator("#song-remove").tap()
    expect(chosen).to_be_hidden()
    expect(page.locator("#song-search")).to_be_focused()
    expect(page.locator("#song-id")).to_have_value("")
    page.locator("form[action$='/style'] button[type=submit]").tap()
    page.wait_for_url(re.compile(r"/review$"))
    expect(page.locator("body")).to_contain_text("Senza canzone.")
    assert not saved(db, page).has_song and apple.calls == 0
    assert page.problems == []


def test_the_search_says_what_went_wrong_and_enter_does_not_send_the_step(style_step, apple, monkeypatch):
    page = style_step()
    status = page.locator("#song-status")
    search = page.locator("#song-search")
    # One letter is not searched.
    search.fill("v")
    page.wait_for_timeout(700)
    assert apple.calls == 0

    apple.answers = {"results": []}
    search.fill("zzzz")
    expect(status).to_contain_text("Nessuna canzone trovata")

    apple.answers = OSError("no route")
    search.fill("volare")
    # Enter searches at once, and the step stays where it is.
    search.press("Enter")
    expect(status).to_contain_text("La ricerca non risponde")
    assert page.url.endswith("/style")
    # The same words can be tried again.
    apple.answers = FOUND
    search.press("Enter")
    expect(page.locator("#song-results li")).to_have_count(2)
    expect(status).to_be_empty()

    monkeypatch.setattr(songs, "MAX_CALLS", 0)
    search.fill("azzurro")
    expect(status).to_contain_text("Troppe ricerche")
    expect(page.locator("#song-results li")).to_have_count(0)
    # The failures above are the server's answers (503, 429), which the browser logs.
    assert [problem for problem in page.problems if "Failed to load resource" not in problem] == []
