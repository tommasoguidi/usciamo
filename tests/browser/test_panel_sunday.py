"""Publishing on a Sunday in a real browser: the button asks its question as on
any other day, and the answer to "Pubblica" is the review again, saying why."""

import pytest
from conftest import make_invite, make_user

from usciamo.database.models import Invite

expect = pytest.importorskip("playwright.sync_api", reason="needs Playwright").expect


def test_the_review_refuses_to_publish_on_a_sunday(panel, phone, db, sunday):
    invite = make_invite(db, make_user(db))
    page = phone(f"{panel.url}/login")
    page.locator("[name=username]").fill("alice")
    page.locator("[name=password]").fill("testpass123")
    page.locator("button[type=submit]").tap()
    page.wait_for_url(f"{panel.url}/")
    page.goto(f"{panel.url}/invites/{invite.id}/review")
    expect(page.get_by_text("domenica")).to_have_count(0)

    page.get_by_role("button", name="Pubblica e ottieni il link").tap()
    page.get_by_role("button", name="Pubblica", exact=True).tap()
    page.wait_for_url(f"{panel.url}/invites/{invite.id}/review?rest=1")
    expect(page.get_by_role("alert")).to_contain_text("Certe cose non si fanno la domenica")
    # Still a draft, with its button: the same try gets the same answer.
    expect(page.get_by_role("button", name="Pubblica e ottieni il link")).to_be_enabled()
    db.expire_all()
    assert db.get(Invite, invite.id).is_draft
    assert page.problems == []
