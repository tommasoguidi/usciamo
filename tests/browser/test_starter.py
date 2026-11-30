"""The starter in a real browser: the flow every template is copied from, and
the SDK's song player, which is the same in all of them."""

import pytest

from .conftest import NARROW, fits_the_width

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

SONG = "[data-usciamo-song]"
SONG_BUTTON = f"{SONG} .usciamo-song-toggle"


def test_a_yes_with_picks_is_a_date_and_is_still_there_on_return(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    expect(page.locator("#ask h1")).to_be_visible()
    page.locator("#yes").tap()
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o2]").check()
    page.locator("#note").fill("ok, ma offri tu")
    page.locator("#pick-form button[type=submit]").tap()
    expect(page.locator("#done")).to_be_visible()
    assert server.wait_for_answer() == {
        "answer": "yes", "slot_id": "s1", "custom_slot": None, "option_id": "o2", "custom_option": None,
        "note": "ok, ma offri tu", "no_attempts": 0, "pending": False,
    }
    page.reload()
    expect(page.locator("#done")).to_be_visible()
    assert page.problems == []


def test_a_proposal_waits_until_the_creator_agrees(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    page.locator("#yes").tap()
    page.locator("#slot-custom").fill("domenica a pranzo")
    page.locator("input[name=option][value=o1]").check()
    page.locator("#pick-form button[type=submit]").tap()
    expect(page.locator("#proposed")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["custom_slot"] == "domenica a pranzo" and stored["pending"] is True
    page.goto(f"{server.url}/accept")
    expect(page.locator("#done")).to_be_visible()
    assert page.problems == []


def test_the_no_dodges_up_to_its_limit_then_works(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    no = page.locator("#no")
    labels = []
    for _ in range(4):
        no.tap()
        labels.append(no.inner_text())
    # A line of copy for each dodge, the gendered one in the sample's feminine.
    assert labels == ["Sicura?", "Pensaci bene", "Ultima occasione", "No, davvero"]
    expect(page.locator("#ask")).to_be_visible()
    assert server.answer() is None
    no.tap()
    expect(page.locator("#declined")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 4
    assert page.problems == []


def test_an_invite_with_nothing_to_pick_takes_a_plain_yes(dev, phone):
    server = dev("starter", sample="bare")
    page = phone(server.url)
    # The gag is off: the No would work at once. And there is no song, so no player.
    expect(page.locator(SONG)).to_be_hidden()
    page.locator("#yes").tap()
    expect(page.locator("#slots")).to_be_hidden()
    expect(page.locator("#options")).to_be_hidden()
    page.locator("#pick-form button[type=submit]").tap()
    expect(page.locator("#done")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "yes" and stored["slot_id"] is None and stored["option_id"] is None
    assert page.problems == []


def test_an_invite_at_every_limit_fits_a_narrow_phone(dev, phone):
    server = dev("starter", sample="limits")
    page = phone(server.url, viewport=NARROW)
    expect(page.locator("#ask h1")).to_be_visible()
    assert fits_the_width(page)
    page.locator("#yes").tap()
    expect(page.locator("input[name=slot]")).to_have_count(7)
    expect(page.locator("input[name=option]")).to_have_count(7)
    assert fits_the_width(page)
    assert page.problems == []


# --- The song ---


def test_the_song_waits_for_the_first_tap(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    song = page.locator(SONG)
    expect(song).to_be_visible()
    expect(song).to_have_attribute("data-state", "waiting")
    expect(song.locator(".usciamo-song-title")).to_have_text("Nel blu dipinto di blu (Volare)")
    expect(song.locator(".usciamo-song-artist")).to_have_text("Domenico Modugno")
    expect(song.locator(".usciamo-song-credit")).to_have_text("provided courtesy of iTunes")
    link = song.locator(".usciamo-song-link")
    expect(link).to_have_attribute("href", "https://music.apple.com/it/album/nel-blu-dipinto-di-blu-volare/41663230?i=41663237")
    expect(link).to_have_attribute("rel", "noopener noreferrer")
    # The link and the credit are the player's small print: under the button,
    # smaller than the title, and there to be read.
    credit = song.locator(".usciamo-song-credit")
    expect(link).to_be_visible()
    expect(credit).to_be_visible()
    button = page.locator(SONG_BUTTON).bounding_box()
    assert credit.bounding_box()["y"] >= button["y"] + button["height"] - 1
    assert link.bounding_box()["y"] >= button["y"] + button["height"] - 1
    size = "el => parseFloat(getComputedStyle(el).fontSize)"
    assert 11 <= credit.evaluate(size) < song.locator(".usciamo-song-title").evaluate(size)
    # Before a tap nothing has even been asked of the clip's host.
    assert page.clip_requests == []

    page.locator("#yes").tap()
    expect(song).to_have_attribute("data-state", "playing")
    assert page.clip_requests
    expect(page.locator(SONG_BUTTON)).to_have_text("Ferma la musica")
    page.locator(SONG_BUTTON).tap()
    expect(song).to_have_attribute("data-state", "paused")
    # Stopped by the recipient, it stays stopped whatever else is tapped.
    page.locator("input[name=slot][value=s1]").check()
    expect(song).to_have_attribute("data-state", "paused")
    page.locator(SONG_BUTTON).tap()
    expect(song).to_have_attribute("data-state", "playing")
    assert page.problems == []


def test_a_player_kept_out_of_sight_plays_nothing_and_the_author_is_told(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    expect(page.locator("#ask h1")).to_be_visible()
    page.add_style_tag(content=f"{SONG} {{ display: none !important; }}")
    page.locator("#ask h1").tap()
    # Said on the page, under the dev server, once the tap is over.
    expect(page.get_by_role("alert").filter(has_text="La canzone non parte")).to_be_visible()
    assert page.clip_requests == []
    expect(page.locator(SONG)).to_have_attribute("data-state", "waiting")


def test_senza_musica_declines_the_song_before_it_sounds(dev, phone):
    server = dev("starter")
    page = phone(server.url)
    song = page.locator(SONG)
    expect(page.locator(SONG_BUTTON)).to_have_text("Senza musica")
    page.locator(SONG_BUTTON).tap()
    expect(song).to_have_attribute("data-state", "paused")
    page.locator("#yes").tap()
    expect(page.locator("#pick")).to_be_visible()
    expect(song).to_have_attribute("data-state", "paused")
    assert page.clip_requests == []
    assert page.problems == []


def test_a_clip_that_cannot_be_played_takes_the_player_away(dev, phone, chrome):
    server = dev("starter")
    page = phone(server.url)
    # Registered last, so it answers in place of the silent clip.
    page.context.route("https://audio-ssl.itunes.apple.com/**", lambda route: route.fulfill(status=404))
    page.locator("#yes").tap()
    expect(page.locator(SONG)).to_be_hidden()
    # The invite itself goes on.
    expect(page.locator("#pick")).to_be_visible()


def test_a_long_title_fits_a_narrow_phone(dev, phone):
    server = dev("starter", sample="limits")
    page = phone(server.url, viewport=NARROW)
    expect(page.locator(SONG)).to_be_visible()
    assert fits_the_width(page)


@pytest.mark.parametrize("template", ["bigliettino", "pookie", "elegante"])
def test_every_template_keeps_the_credit_in_sight(dev, phone, template):
    server = dev(template)
    page = phone(server.url, viewport=NARROW)
    song = page.locator(SONG)
    if template == "pookie":
        # Its heart knocks alone: the player comes with the question.
        page.locator("#open").tap()
    expect(song).to_be_visible()
    for piece in ("toggle", "title", "artist", "link", "credit"):
        expect(song.locator(f".usciamo-song-{piece}")).to_be_visible()
    credit = song.locator(".usciamo-song-credit")
    assert credit.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 11
    # Side by side on the last line, the two never run into each other.
    c, link = credit.bounding_box(), song.locator(".usciamo-song-link").bounding_box()
    assert c["x"] + c["width"] <= link["x"] + 1
    assert fits_the_width(page)
