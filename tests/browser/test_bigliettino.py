"""Bigliettino in a real browser: the folded note, the "no" box that runs
away, the lists to tick."""

import pytest

from .conftest import NARROW, fits_the_width

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

REMARKS = [
    "eh, ci hai provato",
    "il quadratino del no è timido",
    "dai, che ti stai divertendo",
    "ultimo tentativo, giuro",
    "ok, ok: adesso il no funziona",
]
# The box takes a moment to land, and ignores what reaches it meanwhile.
LANDED = 350


def opened(dev, phone, sample=None, viewport=None):
    """The note unfolded on the question."""
    server = dev("bigliettino", sample=sample)
    page = phone(server.url, **({"viewport": viewport} if viewport else {}))
    expect(page.locator("#closed")).to_be_visible()
    page.locator("#open").tap()
    expect(page.locator("#ask")).to_be_visible()
    return server, page


def inside_the_arena(page) -> bool:
    arena = page.locator("#arena").bounding_box()
    no = page.locator("#no").bounding_box()
    return (
        no["x"] >= arena["x"] - 1
        and no["y"] >= arena["y"] - 1
        and no["x"] + no["width"] <= arena["x"] + arena["width"] + 1
        and no["y"] + no["height"] <= arena["y"] + arena["height"] + 1
    )


def test_the_note_opens_and_a_yes_with_picks_is_a_date(dev, phone):
    server = dev("bigliettino")
    page = phone(server.url)
    expect(page.locator("#closed h1")).to_have_text("per Giulia")
    page.locator("#open").tap()
    expect(page.locator("#message")).to_have_text("Ho una domanda per te.")
    expect(page.locator(".signature")).to_have_text("Ale")
    page.locator("#yes").tap()
    expect(page.locator("#pick-intro")).to_have_text("Adesso spunta un quando e un cosa.")
    expect(page.locator("#slots .choice").first).to_contain_text("venerdì 4 dic, ore 20:30, cena")
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o2]").check()
    page.locator("#note").fill("ok, ma offri tu")
    page.locator("#pick-form button[type=submit]").tap()

    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_have_text("venerdì 4 dicembre, ore 20:30, cena")
    expect(done.locator("[data-what]")).to_have_text("Gelato e passeggiata")
    expect(page.locator("#countdown")).to_have_text("mancano 5 giorni")
    assert server.wait_for_answer() == {
        "answer": "yes", "slot_id": "s1", "custom_slot": None, "option_id": "o2", "custom_option": None,
        "note": "ok, ma offri tu", "no_attempts": 0, "pending": False,
    }

    # Coming back: no folded note again, the answer as it was, and the picker
    # as it was left.
    page.reload()
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_have_text("venerdì 4 dicembre, ore 20:30, cena")
    done.locator("[data-change]").tap()
    expect(page.locator("input[name=slot][value=s1]")).to_be_checked()
    expect(page.locator("input[name=option][value=o2]")).to_be_checked()
    expect(page.locator("#note")).to_have_value("ok, ma offri tu")
    assert page.problems == []


def test_a_proposal_is_not_called_a_date(dev, phone):
    server, page = opened(dev, phone)
    page.locator("#yes").tap()
    page.locator("#slot-custom").fill("domenica a pranzo")
    # Writing on the line is choosing it.
    expect(page.locator("input[name=slot][value=custom]")).to_be_checked()
    page.locator("input[name=option][value=o1]").check()
    page.locator("#pick-form button[type=submit]").tap()

    proposed = page.locator("#proposed")
    expect(proposed).to_be_visible()
    expect(proposed.locator("[data-when]")).to_have_text("domenica a pranzo")
    expect(proposed.locator("[data-what]")).to_have_text("Aperitivo in Piazza del Campo")
    assert server.wait_for_answer()["pending"] is True

    page.goto(f"{server.url}/accept")
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_have_text("domenica a pranzo")
    # Words have no date to count the days to.
    expect(page.locator("#countdown")).to_be_hidden()
    assert page.problems == []


def test_a_missing_tick_is_asked_for(dev, phone):
    server, page = opened(dev, phone)
    page.locator("#yes").tap()
    send = page.locator("#pick-form button[type=submit]")
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("mancano due spunte!")
    page.locator("input[name=slot][value=s2]").check()
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("manca una spunta!")
    page.locator("input[name=option][value=custom]").check()
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("scrivi la tua proposta!")
    expect(page.locator("#pick")).to_be_visible()
    assert server.answer() is None


def test_each_tap_on_the_no_is_one_dodge_and_the_last_does_not_answer(dev, phone):
    server, page = opened(dev, phone)
    no = page.locator("#no")
    for remark in REMARKS:
        no.tap()
        expect(page.locator("#remark")).to_have_text(remark)
        assert inside_the_arena(page)
        page.wait_for_timeout(LANDED)
    # Five taps, five dodges, and the question is still open.
    expect(page.locator("#ask")).to_be_visible()
    assert server.answer() is None
    no.tap()
    expect(page.locator("#declined")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 5

    # A change of mind finds the no already tamed, and a yes one tap away.
    page.locator("#rethink").tap()
    page.locator("#yes").tap()
    expect(page.locator("#pick")).to_be_visible()
    assert page.problems == []


def test_a_mouse_cannot_get_near_the_no(dev, phone):
    server, page = opened(dev, phone)
    no = page.locator("#no")
    for remark in REMARKS:
        no.hover()
        expect(page.locator("#remark")).to_have_text(remark)
        page.mouse.move(2, 2)
        page.wait_for_timeout(LANDED)
    assert server.answer() is None
    no.click()
    expect(page.locator("#declined")).to_be_visible()
    assert server.wait_for_answer()["no_attempts"] == 5


def test_the_keyboard_has_its_dodges_too(dev, phone):
    server, page = opened(dev, phone)
    no = page.locator("#no")
    for remark in REMARKS:
        no.press("Enter")
        expect(page.locator("#remark")).to_have_text(remark)
        page.wait_for_timeout(LANDED)
    assert server.answer() is None
    no.press("Enter")
    expect(page.locator("#declined")).to_be_visible()


def test_with_the_gag_off_and_nothing_to_pick(dev, phone):
    server, page = opened(dev, phone, sample="bare")
    # No message from the creator: the note's own line.
    expect(page.locator("#message")).to_contain_text("ti devo chiedere una cosa")
    page.locator("#yes").tap()
    expect(page.locator("#slots")).to_be_hidden()
    expect(page.locator("#options")).to_be_hidden()
    page.locator("#back-to-ask").tap()
    # The no is an ordinary box: one tap and it is said.
    page.locator("#no").tap()
    expect(page.locator("#declined")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 0

    page.locator("#rethink").tap()
    page.locator("#yes").tap()
    page.locator("#pick-form button[type=submit]").tap()
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when-block]")).to_be_hidden()
    assert server.wait_for_answer()["answer"] == "yes"
    assert page.problems == []


def test_an_invite_at_every_limit_fits_a_narrow_phone(dev, phone):
    server = dev("bigliettino", sample="limits")
    page = phone(server.url, viewport=NARROW)
    expect(page.locator("#closed")).to_be_visible()
    assert fits_the_width(page)
    page.locator("#open").tap()
    assert fits_the_width(page)
    page.locator("#no").tap()
    assert inside_the_arena(page) and fits_the_width(page)
    page.locator("#yes").tap()
    expect(page.locator("#slots input[type=radio]")).to_have_count(7)
    expect(page.locator("#options input[type=radio]")).to_have_count(7)
    assert fits_the_width(page)
    page.locator("input[name=slot][value=s3]").check()
    page.locator("#option-custom").fill("una proposta lunga " * 10)
    page.locator("#pick-form button[type=submit]").tap()
    expect(page.locator("#proposed")).to_be_visible()
    assert fits_the_width(page)
    assert page.problems == []


def test_a_send_that_fails_can_be_tried_again(dev, phone):
    server, page = opened(dev, phone)
    page.locator("#yes").tap()
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o1]").check()
    page.route("**/i/dev/answer", lambda route: route.abort())
    send = page.locator("#pick-form button[type=submit]")
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("Non è partito, riprova tra un attimo.")
    expect(page.locator("#pick")).to_be_visible()
    expect(send).to_be_enabled()
    page.unroute("**/i/dev/answer")
    send.tap()
    expect(page.locator("#done")).to_be_visible()
    assert server.wait_for_answer()["answer"] == "yes"


def test_the_song_starts_when_the_note_is_opened(dev, phone):
    server = dev("bigliettino")
    page = phone(server.url)
    song = page.locator("[data-usciamo-song]")
    # In view before the first tap, with its way out.
    expect(song).to_be_visible()
    expect(song).to_have_attribute("data-state", "waiting")
    expect(song.locator(".usciamo-song-toggle")).to_have_text("Senza musica")
    page.locator("#open").tap()
    expect(song).to_have_attribute("data-state", "playing")
    expect(song).to_be_visible()
    assert page.problems == []


def test_a_link_with_no_invite_behind_it_says_so(dev, phone):
    server = dev("bigliettino")
    page = phone(f"{server.url}/t/bigliettino/dev/index.html#nessuno")
    expect(page.locator("#unavailable")).to_be_visible()
    expect(page.locator("#unavailable h2")).to_have_text("Bigliettino smarrito.")
