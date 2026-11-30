"""Pookie in a real browser: the heart that pleads, the Yes that grows, the No
that asks again."""

import pytest

from .conftest import NARROW, fits_the_width

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect

PLEAS = ["ehm...", "ma come no?", "ti offro anche il dolce", "*singhiozzo*", "va bene, rispetto"]
MOODS = ["preoccupato", "preoccupato", "in lacrime", "in lacrime", "in lacrime"]
# Two taps closer than this count as one.
APART = 450


def asked(dev, phone, viewport=None, **server):
    """Past the opening, on the question."""
    served = dev("pookie", **server)
    page = phone(served.url, **({"viewport": viewport} if viewport else {}))
    expect(page.locator("#opening")).to_be_visible()
    page.locator("#open").tap()
    expect(page.locator("#ask")).to_be_visible()
    return served, page


def yes_size(page) -> float:
    return page.locator("#yes").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")


def test_the_heart_knocks_then_asks(dev, phone):
    server = dev("pookie")
    page = phone(server.url)
    expect(page.locator("#opening .tag")).to_have_text("per Giulia")
    expect(page.locator("#message")).to_have_text("Ho una domanda per te.")
    expect(page.locator("#opening .from")).to_have_text("Ale")
    page.locator("#open").tap()
    expect(page.locator("#ask h1")).to_have_text("Giulia, vuoi uscire con me?")
    expect(page.locator("#mood")).to_have_attribute("aria-label", "Un cuoricino speranzoso")
    expect(page.locator("#no")).to_have_text("No")
    assert page.problems == []


def test_at_every_no_the_yes_grows_and_the_last_tap_does_not_answer(dev, phone):
    server, page = asked(dev, phone)
    no = page.locator("#no")
    sizes = [yes_size(page)]
    for label, plea, mood in zip(
        ["Sicura?", "Sicura sicura?", "Pensaci bene", "Guarda che piango", "Ok, davvero no"], PLEAS, MOODS
    ):
        no.tap()
        expect(no).to_have_text(label)
        expect(page.locator("#plea")).to_have_text(plea)
        expect(page.locator("#mood")).to_have_attribute("aria-label", f"Un cuoricino {mood}")
        page.wait_for_timeout(APART)
        sizes.append(yes_size(page))
    assert sizes == sorted(set(sizes)) and sizes[-1] == sizes[0] + 30
    # Five taps, five dodges, and the question is still open.
    expect(page.locator("#ask")).to_be_visible()
    assert server.answer() is None
    no.tap()
    expect(page.locator("#declined")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 5
    page.locator("#rethink").tap()
    expect(page.locator("#ask")).to_be_visible()
    assert page.problems == []


@pytest.mark.parametrize("gender, second, third", [("m", "Sicuro?", "Sicuro sicuro?"), (None, "Davvero?", "Davvero davvero?")])
def test_the_no_follows_the_recipients_gender(dev, phone, gender, second, third):
    server, page = asked(dev, phone, changes={"recipient_gender": gender})
    no = page.locator("#no")
    no.tap()
    expect(no).to_have_text(second)
    page.wait_for_timeout(APART)
    no.tap()
    expect(no).to_have_text(third)


def test_a_double_tap_is_one_dodge(dev, phone):
    server, page = asked(dev, phone)
    page.locator("#no").evaluate("no => { no.click(); no.click(); }")
    expect(page.locator("#no")).to_have_text("Sicura?")
    expect(page.locator("#plea")).to_have_text("ehm...")


def test_a_yes_with_picks_is_a_date(dev, phone):
    server, page = asked(dev, phone)
    page.locator("#yes").tap()
    expect(page.locator("#pick-intro")).to_have_text("Allora scegli tu quando e cosa.")
    first = page.locator("#slots .choice").first
    expect(first).to_contain_text("Venerdì 4 dicembre")
    expect(first).to_contain_text("20:30 · cena")
    # Titles with a note under them: one tile per row.
    expect(page.locator("#options .tiles")).to_have_class("tiles rows")
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o2]").check()
    page.locator("#note").fill("ok, ma offri tu")
    page.locator("#pick-form button[type=submit]").tap()

    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-when]")).to_have_text("Venerdì 4 dicembre, 20:30, cena")
    expect(done.locator("[data-what]")).to_have_text("Gelato e passeggiata")
    expect(page.locator("#countdown")).to_have_text("mancano 5 giorni")
    assert server.wait_for_answer() == {
        "answer": "yes", "slot_id": "s1", "custom_slot": None, "option_id": "o2", "custom_option": None,
        "note": "ok, ma offri tu", "no_attempts": 0, "pending": False,
    }

    # Coming back: straight to the answer, and the picker as it was left.
    page.reload()
    expect(done).to_be_visible()
    done.locator("[data-change]").tap()
    expect(page.locator("input[name=slot][value=s1]")).to_be_checked()
    expect(page.locator("input[name=option][value=o2]")).to_be_checked()
    expect(page.locator("#note")).to_have_value("ok, ma offri tu")
    assert page.problems == []


def test_a_proposal_is_not_called_a_date(dev, phone):
    server, page = asked(dev, phone)
    page.locator("#yes").tap()
    page.locator("input[name=slot][value=s2]").check()
    page.locator("#option-custom").fill("una pizza sul muretto")
    expect(page.locator("input[name=option][value=custom]")).to_be_checked()
    page.locator("#pick-form button[type=submit]").tap()

    proposed = page.locator("#proposed")
    expect(proposed).to_be_visible()
    expect(proposed.locator("h2")).to_have_text("Proposta inviata!")
    expect(proposed.locator("[data-what]")).to_have_text("una pizza sul muretto")
    assert server.wait_for_answer()["pending"] is True
    page.goto(f"{server.url}/accept")
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-what]")).to_have_text("una pizza sul muretto")
    expect(page.locator("#countdown")).to_have_text("mancano 6 giorni")
    assert page.problems == []


def test_a_missing_pick_is_asked_for(dev, phone):
    server, page = asked(dev, phone)
    page.locator("#yes").tap()
    send = page.locator("#pick-form button[type=submit]")
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("Mancano il quando e il cosa!")
    page.locator("input[name=option][value=o1]").check()
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("Manca il quando!")
    # Touching the line for a proposal chooses it; left blank, it is asked for.
    page.locator("#slot-custom").focus()
    expect(page.locator("input[name=slot][value=custom]")).to_be_checked()
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("Scrivi la tua proposta!")
    assert server.answer() is None


def test_short_choices_sit_two_by_two(dev, phone):
    options = [
        {"id": "o1", "kind": "place", "title": "Aperitivo", "note": None, "address": None},
        {"id": "o2", "kind": "activity", "title": "Gelato e passeggiata", "note": None, "address": None},
        {"id": "o3", "kind": "place", "title": "Pici in osteria", "note": None, "address": None},
    ]
    server, page = asked(dev, phone, changes={"options": options})
    page.locator("#yes").tap()
    expect(page.locator("#options .tiles")).to_have_class("tiles")
    first, second = (page.locator("#options .tile").nth(i).bounding_box() for i in (0, 1))
    assert abs(first["y"] - second["y"]) < 2 and second["x"] > first["x"]
    # The line for a proposal takes the whole width under them.
    own = page.locator("#options .tile.wide").bounding_box()
    assert own["width"] > first["width"] * 1.8


def test_with_the_gag_off_and_nothing_to_pick(dev, phone):
    server = dev("pookie", sample="bare")
    page = phone(server.url)
    # No message from the creator: the heart's own line.
    expect(page.locator("#message")).to_have_text("Ho una cosa da chiederti.")
    page.locator("#open").tap()
    page.locator("#no").tap()
    expect(page.locator("#declined")).to_be_visible()
    stored = server.wait_for_answer()
    assert stored["answer"] == "no" and stored["no_attempts"] == 0

    page.locator("#rethink").tap()
    expect(page.locator("#no")).to_have_text("No")
    page.locator("#yes").tap()
    expect(page.locator("#slots")).to_be_hidden()
    expect(page.locator("#options")).to_be_hidden()
    page.locator("#pick-form button[type=submit]").tap()
    done = page.locator("#done")
    expect(done).to_be_visible()
    expect(done.locator("[data-summary]")).to_be_hidden()
    assert page.problems == []


def test_an_invite_at_every_limit_fits_a_narrow_phone(dev, phone):
    server = dev("pookie", sample="limits")
    page = phone(server.url, viewport=NARROW)
    expect(page.locator("#opening")).to_be_visible()
    assert fits_the_width(page)
    page.locator("#open").tap()
    assert fits_the_width(page)
    for _ in range(5):
        page.locator("#no").tap()
        page.wait_for_timeout(APART)
    # The Yes at its biggest still fits.
    assert fits_the_width(page)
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
    server, page = asked(dev, phone)
    page.locator("#yes").tap()
    page.locator("input[name=slot][value=s1]").check()
    page.locator("input[name=option][value=o1]").check()
    page.route("**/i/dev/answer", lambda route: route.abort())
    send = page.locator("#pick-form button[type=submit]")
    send.tap()
    expect(page.locator("#pick-error")).to_have_text("Non è partita, riprova tra un attimo.")
    expect(send).to_be_enabled()
    page.unroute("**/i/dev/answer")
    send.tap()
    expect(page.locator("#done")).to_be_visible()


def test_the_heart_knocks_alone_and_the_song_comes_with_the_question(dev, phone):
    server = dev("pookie")
    page = phone(server.url)
    song = page.locator("[data-usciamo-song]")
    expect(page.locator("#opening")).to_be_visible()
    # No player on the opening, though the invite has a song.
    expect(song).to_be_hidden()
    expect(song).to_have_attribute("data-state", "waiting")
    page.locator("#open").tap()
    # It comes up with the question, still silent: the tap that brought it started nothing.
    expect(page.locator("#ask")).to_be_visible()
    expect(song).to_be_visible()
    expect(song.locator(".usciamo-song-toggle")).to_have_text("Senza musica")
    page.wait_for_timeout(600)
    assert page.clip_requests == []
    expect(song).to_have_attribute("data-state", "waiting")
    # Nothing an author should be told: the player is where it should be.
    expect(page.get_by_text("La canzone non parte")).to_have_count(0)
    # The first tap with the player in view starts it.
    page.locator("#ask .question").tap()
    expect(song).to_have_attribute("data-state", "playing")
    assert page.problems == []


def test_the_song_can_be_declined_before_it_sounds_and_stays_with_the_endings(dev, phone):
    server, page = asked(dev, phone)
    song = page.locator("[data-usciamo-song]")
    song.locator(".usciamo-song-toggle").tap()
    page.locator("#yes").tap()
    expect(page.locator("#pick")).to_be_visible()
    expect(song).to_be_visible()
    expect(song).to_have_attribute("data-state", "paused")
    assert page.clip_requests == []


def test_someone_coming_back_finds_the_player_with_their_answer(dev, phone):
    server, page = asked(dev, phone)
    page.locator("#no").tap()
    for _ in range(5):
        page.wait_for_timeout(APART)
        page.locator("#no").tap()
    expect(page.locator("#declined")).to_be_visible()
    server.wait_for_answer()
    page.reload()
    # No opening this time: the ending, and the player with it from the start.
    expect(page.locator("#declined")).to_be_visible()
    expect(page.locator("[data-usciamo-song]")).to_be_visible()
    expect(page.locator("[data-usciamo-song]")).to_have_attribute("data-state", "waiting")


def test_a_link_with_no_invite_behind_it_says_so(dev, phone):
    server = dev("pookie")
    page = phone(f"{server.url}/t/pookie/dev/index.html#nessuno")
    expect(page.locator("#unavailable h2")).to_have_text("Ops, qui non c'è niente.")
