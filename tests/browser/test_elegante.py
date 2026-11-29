"""Elegante in a real browser: the envelope, the card, and its three answers."""

import pytest

from .conftest import NARROW, fits_the_width

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

PLACES = [
    {"id": "o1", "kind": "place", "title": "Aperitivo in Piazza del Campo", "note": None, "address": None},
    {"id": "o2", "kind": "place", "title": "Cena in un'osteria del centro", "note": None, "address": None},
]


def card(dev, phone, viewport=None, **server):
    """The envelope opened, on the invitation."""
    served = dev("elegante", **server)
    page = phone(served.url, **({"viewport": viewport} if viewport else {}))
    expect(page.locator("#envelope")).to_be_visible()
    page.locator("#open").tap()
    expect(page.locator("#card")).to_be_visible()
    return served, page


def test_the_envelope_opens_on_the_invitation(dev, phone):
    server = dev("elegante")
    page = phone(server.url)
    expect(page.locator("#envelope h1")).to_have_text("Giulia")
    expect(page.locator("#envelope .from")).to_have_text("da parte di Ale")
    page.locator("#open").tap()
    expect(page.locator("#card h1")).to_have_text("Giulia")
    # The creator's own words, signed.
    expect(page.locator("#message")).to_have_text("Ho una domanda per te.")
    expect(page.locator("#signed")).to_have_text("Ale")
    expect(page.locator("#slots legend")).to_have_text("Il giorno")
    # A place and something to do: not "Il luogo".
    expect(page.locator("#options legend")).to_have_text("Il programma")
    expect(page.locator("#slots .row").first).to_contain_text("Venerdì 4 dicembre, ore 20:30, cena")
    assert page.problems == []


def test_with_pleasure_and_picks_it_is_settled(dev, phone):
    server, page = card(dev, phone)
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o2]").check()
    page.locator("#note").fill("Con molto piacere.")
    page.locator("#rsvp button[type=submit]").tap()

    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("h2")).to_have_text("Ci vediamo")
    expect(done.locator("[data-when]")).to_have_text("Venerdì 4 dicembre, ore 20:30, cena")
    expect(done.locator("[data-what]")).to_have_text("Gelato e passeggiata")
    expect(page.locator("#countdown")).to_have_text("Mancano 5 giorni")
    assert server.wait_for_answer() == {
        "answer": "yes", "slot_id": "s1", "custom_slot": None, "option_id": "o2", "custom_option": None,
        "note": "Con molto piacere.", "no_attempts": 0, "pending": False,
    }

    # Coming back: no envelope again, the answer as it was, the card as it was left.
    page.reload()
    expect(done).to_be_visible()
    done.locator("[data-change]").tap()
    expect(page.locator("input[name=slot][value=s1]")).to_be_checked()
    expect(page.locator("input[name=option][value=o2]")).to_be_checked()
    expect(page.locator("#note")).to_have_value("Con molto piacere.")
    assert page.problems == []


def test_another_date_is_a_proposal_not_an_appointment(dev, phone):
    server, page = card(dev, phone)
    field = page.locator("#slot-custom")
    expect(field).to_be_hidden()
    # Choosing the row opens its line and goes to it.
    page.locator("input[name=slot][value=custom]").check()
    expect(field).to_be_focused()
    field.fill("domenica a pranzo")
    page.locator("input[name=option][value=o1]").check()
    page.locator("#rsvp button[type=submit]").tap()

    proposed = page.locator("#proposed")
    expect(proposed).to_be_visible()
    expect(proposed.locator("h2")).to_have_text("La tua idea")
    expect(proposed.locator("[data-when]")).to_have_text("domenica a pranzo")
    assert server.wait_for_answer()["pending"] is True

    page.goto(f"{server.url}/accept")
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_have_text("domenica a pranzo")
    expect(page.locator("#countdown")).to_be_hidden()
    assert page.problems == []


def test_a_maybe_takes_a_few_lines(dev, phone):
    server, page = card(dev, phone)
    page.locator("#maybe").tap()
    expect(page.locator("#unsure")).to_be_visible()
    page.locator("#unsure-note").fill("Questa settimana sono in viaggio.")
    page.locator("#unsure-form button[type=submit]").tap()

    noted = page.locator("#noted")
    expect(noted).to_be_visible()
    expect(noted.locator("[data-note]")).to_have_text("“Questa settimana sono in viaggio.”")
    stored = server.wait_for_answer()
    assert (stored["answer"], stored["note"], stored["slot_id"], stored["pending"]) == (
        "maybe", "Questa settimana sono in viaggio.", None, False,
    )
    page.reload()
    expect(noted).to_be_visible()
    noted.locator("[data-change]").tap()
    expect(page.locator("#card")).to_be_visible()
    assert page.problems == []


def test_regretfully_no_is_said_at_once(dev, phone):
    server, page = card(dev, phone)
    page.locator("#decline").tap()
    declined = page.locator("#declined")
    expect(declined).to_be_visible()
    expect(declined.locator(".lead")).to_have_text("per aver risposto con sincerità, Giulia.")
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 0
    # And it can be taken back.
    declined.locator("[data-change]").tap()
    expect(page.locator("#card")).to_be_visible()
    assert page.problems == []


def test_a_missing_pick_is_asked_for_politely(dev, phone):
    server, page = card(dev, phone)
    accept = page.locator("#rsvp button[type=submit]")
    accept.tap()
    expect(page.locator("#card-error")).to_have_text("Scegli il giorno e il programma, per favore.")
    page.locator("input[name=slot][value=s2]").check()
    accept.tap()
    expect(page.locator("#card-error")).to_have_text("Scegli il programma, per favore.")
    page.locator("input[name=option][value=custom]").check()
    accept.tap()
    expect(page.locator("#card-error")).to_have_text("Scrivi la tua proposta, per favore.")
    assert server.answer() is None


def test_only_places_are_called_il_luogo(dev, phone):
    server, page = card(dev, phone, changes={"options": PLACES})
    expect(page.locator("#options legend")).to_have_text("Il luogo")
    page.locator("#rsvp button[type=submit]").tap()
    expect(page.locator("#card-error")).to_have_text("Scegli il giorno e il luogo, per favore.")


def test_a_bare_invite_is_still_an_invitation(dev, phone):
    server, page = card(dev, phone, sample="bare")
    # No message from the creator: the card's own line, which names the sender.
    expect(page.locator("#message")).to_have_text("Leo sarebbe felice di passare del tempo con te.")
    expect(page.locator("#signed")).to_be_hidden()
    expect(page.locator("#slots")).to_be_hidden()
    expect(page.locator("#options")).to_be_hidden()
    page.locator("#rsvp button[type=submit]").tap()
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_be_hidden()
    expect(done.locator("[data-what]")).to_be_hidden()
    assert server.wait_for_answer()["answer"] == "yes"
    assert page.problems == []


def test_an_invite_at_every_limit_fits_a_narrow_phone(dev, phone):
    server = dev("elegante", sample="limits")
    page = phone(server.url, viewport=NARROW)
    expect(page.locator("#envelope")).to_be_visible()
    assert fits_the_width(page)
    page.locator("#open").tap()
    expect(page.locator("#slots input[type=radio]")).to_have_count(7)
    expect(page.locator("#options input[type=radio]")).to_have_count(7)
    assert fits_the_width(page)
    page.locator("input[name=slot][value=s3]").check()
    page.locator("input[name=option][value=custom]").check()
    page.locator("#option-custom").fill("una proposta lunga " * 10)
    page.locator("#rsvp button[type=submit]").tap()
    expect(page.locator("#proposed")).to_be_visible()
    assert fits_the_width(page)
    assert page.problems == []


def test_a_send_that_fails_can_be_tried_again(dev, phone):
    server, page = card(dev, phone)
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o1]").check()
    page.route("**/i/dev/answer", lambda route: route.abort())
    accept = page.locator("#rsvp button[type=submit]")
    accept.tap()
    expect(page.locator("#card-error")).to_have_text("L'invio non è riuscito. Riprova tra un momento.")
    expect(accept).to_be_enabled()
    page.unroute("**/i/dev/answer")
    accept.tap()
    expect(page.locator("#done")).to_be_visible()


def test_the_song_starts_when_the_envelope_is_opened(dev, phone):
    server = dev("elegante")
    page = phone(server.url)
    song = page.locator("[data-usciamo-song]")
    expect(song).to_be_visible()
    expect(song).to_have_attribute("data-state", "waiting")
    page.locator("#open").tap()
    expect(song).to_have_attribute("data-state", "playing")
    assert page.problems == []


def test_a_link_with_no_invite_behind_it_says_so(dev, phone):
    server = dev("elegante")
    page = phone(f"{server.url}/t/elegante/dev/index.html#nessuno")
    expect(page.locator("#unavailable h2")).to_have_text("Spiacenti")
