"""One device per invite, with two real browsers: the first that opens the
link keeps opening it, the second is shown the door, on the link and on the
template's own address alike."""

import time

import pytest
from conftest import make_invite, make_user, starter_template

from usciamo.database.models import Invite

from .conftest import NARROW, fits_the_width

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect


def stored(db, invite, ready, timeout: float = 5) -> Invite:
    """The invite as the database has it, once `ready(invite)` holds."""
    deadline = time.monotonic() + timeout
    while True:
        db.expire_all()
        fresh = db.get(Invite, invite.id)
        if ready(fresh):
            return fresh
        assert time.monotonic() < deadline, "the server never got there"
        time.sleep(0.05)


def not_the_refusals(problems: list[str]) -> list[str]:
    """What went wrong on a page beyond the 403s it is expected to get, which
    the browser lists among the console's errors."""
    return [problem for problem in problems if "403" not in problem]


def test_the_first_phone_keeps_the_invite_and_the_second_is_shown_the_door(panel, phone, db):
    invite = make_invite(db, make_user(db), published=True)
    link = f"{panel.url}/i/{invite.token}"

    first = phone(link)
    expect(first.locator("#ask h1")).to_be_visible()
    opened = stored(db, invite, lambda i: i.is_tied).last_opened_at
    # The key came with the page's own report, and stays out of the page's reach.
    cookies = first.context.cookies()
    assert [(c["name"], c["path"], c["httpOnly"]) for c in cookies] == [("usciamo_device", f"/i/{invite.token}", True)]
    assert first.evaluate("document.cookie") == ""
    # Reloading stays on the template's address: the key still travels with its
    # calls, and the page reports this opening too.
    first.reload()
    expect(first.locator("#ask h1")).to_be_visible()
    stored(db, invite, lambda i: i.last_opened_at > opened)

    second = phone(link, viewport=NARROW)
    expect(second.get_by_role("heading", name="Pussa via!")).to_be_visible()
    expect(second.get_by_text("Questo invito non è per te.")).to_be_visible()
    assert fits_the_width(second)
    assert stored(db, invite, lambda i: i.turned_away_at is not None).status == "seen"
    assert not_the_refusals(second.problems) == []

    # A forwarded link is often the address in the bar, which is the template's.
    template = starter_template()
    second.goto(f"{panel.url}/t/{template.slug}/{template.revision}/index.html#{invite.token}")
    second.wait_for_url(link)
    expect(second.get_by_role("heading", name="Pussa via!")).to_be_visible()
    assert not_the_refusals(second.problems) == []

    # The first phone is where the answer still comes from.
    first.locator("#yes").tap()
    expect(first.locator("#pick-form")).to_be_visible()
    assert first.problems == []


def test_untied_by_the_creator_the_invite_goes_to_the_next_phone(panel, phone, db):
    invite = make_invite(db, make_user(db), published=True)
    link = f"{panel.url}/i/{invite.token}"
    first = phone(link)
    expect(first.locator("#ask h1")).to_be_visible()
    stored(db, invite, lambda i: i.is_tied)
    second = phone(link)
    expect(second.get_by_role("heading", name="Pussa via!")).to_be_visible()
    stored(db, invite, lambda i: i.turned_away_at is not None)

    creator = phone(f"{panel.url}/login")
    creator.locator("[name=username]").fill("alice")
    creator.locator("[name=password]").fill("testpass123")
    creator.locator("button[type=submit]").tap()
    creator.wait_for_url(f"{panel.url}/")
    creator.goto(f"{panel.url}/invites/{invite.id}")
    expect(creator.get_by_text("Qualcun altro ha provato ad aprirlo.")).to_be_visible()
    creator.get_by_role("button", name="Sblocca per un altro dispositivo").tap()
    creator.get_by_role("button", name="Sblocca", exact=True).tap()
    creator.wait_for_url(f"{panel.url}/invites/{invite.id}")
    expect(creator.get_by_text("il prossimo che lo apre")).to_be_visible()
    stored(db, invite, lambda i: not i.is_tied)

    second.goto(link)
    expect(second.locator("#ask h1")).to_be_visible()
    stored(db, invite, lambda i: i.is_tied)
    first.goto(link)
    expect(first.get_by_role("heading", name="Pussa via!")).to_be_visible()
