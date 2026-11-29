"""A yes that proposes another date or place: it waits for the creator, who can
agree to it from the invite's page."""

import shutil

import pytest
from conftest import login, make_invite, make_user, starter_template
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from usciamo.config import TEMPLATES_DIR
from usciamo.database import engine as db_engine
from usciamo.database.models import Invite
from usciamo.landing import contract, devserver
from usciamo.services import invites
from usciamo.services.invites import InviteError

pytestmark = pytest.mark.usefixtures("today")

STARTER = starter_template()
WITH_MAYBE = starter_template(answers=("yes", "no", "maybe"))


def proposing(invite, **changes) -> dict:
    """A yes that keeps the first listed place and proposes its own day."""
    return {"answer": "yes", "custom_slot": "domenica a pranzo", "option_id": f"o{invite.options[0].id}", **changes}


@pytest.fixture
def alice(client, db):
    user = make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    return user


# --- The state ---


def test_a_yes_with_a_proposal_waits_for_the_creator(db):
    invite = make_invite(db, make_user(db), published=True)
    invites.record_answer(invite, STARTER, proposing(invite))
    db.commit()
    assert invite.status == "proposal"
    assert invite.response.has_proposal and invite.response.pending
    # It is an answer, so it shows among the answered, not among those still waiting for one.
    assert invites.in_view(invite, "answered") and not invites.in_view(invite, "waiting")


def test_only_a_yes_that_proposes_is_a_proposal(db):
    owner = make_user(db)
    picked = make_invite(db, owner, published=True)
    invites.record_answer(picked, STARTER, {
        "answer": "yes", "slot_id": f"s{picked.slots[0].id}", "option_id": f"o{picked.options[0].id}",
    })
    unsure = make_invite(db, owner, published=True)
    invites.record_answer(unsure, WITH_MAYBE, {"answer": "maybe", "custom_slot": "più avanti"})
    db.commit()
    assert (picked.status, picked.response.pending) == ("yes", False)
    # A maybe is already an open question: there is nothing precise to agree to.
    assert (unsure.status, unsure.response.pending) == ("maybe", False)


def test_agreeing_settles_it_as_a_yes(db):
    invite = make_invite(db, make_user(db), published=True)
    invites.record_answer(invite, STARTER, proposing(invite))
    invites.accept_proposal(invite)
    db.commit()
    assert invite.status == "yes" and not invite.response.pending
    assert invite.response.has_proposal and invite.response.accepted_at is not None
    assert invite.response.custom_slot == "domenica a pranzo"


def test_there_is_nothing_to_agree_to_without_a_pending_proposal(db):
    owner = make_user(db)
    for invite in (
        make_invite(db, owner, published=True),
        make_invite(db, owner, answer="yes"),
        make_invite(db, owner, answer="no"),
    ):
        with pytest.raises(InviteError) as raised:
            invites.accept_proposal(invite)
        assert raised.value.code == "no_proposal"
    settled = make_invite(db, owner, published=True)
    invites.record_answer(settled, STARTER, proposing(settled))
    invites.accept_proposal(settled)
    with pytest.raises(InviteError):
        invites.accept_proposal(settled)


def test_a_new_answer_reopens_the_question(db):
    invite = make_invite(db, make_user(db), published=True)
    invites.record_answer(invite, STARTER, proposing(invite))
    invites.accept_proposal(invite)
    # She changes her mind about the day: the creator's yes was to the old one.
    invites.record_answer(invite, STARTER, proposing(invite, custom_slot="lunedì sera"))
    db.commit()
    assert invite.status == "proposal" and invite.response.accepted_at is None
    invites.record_answer(invite, STARTER, proposing(invite, custom_slot=None, slot_id=f"s{invite.slots[0].id}"))
    assert invite.status == "yes"


def test_the_template_is_told_whether_the_answer_still_waits(db):
    invite = make_invite(db, make_user(db), published=True)
    invites.record_answer(invite, STARTER, proposing(invite))
    db.commit()
    assert contract.invite_data(invite, STARTER)["previous_answer"]["pending"] is True
    invites.accept_proposal(invite)
    db.commit()
    previous = contract.invite_data(invite, STARTER)["previous_answer"]
    assert previous["pending"] is False and previous["custom_slot"] == "domenica a pranzo"


# --- In the panel ---


def test_the_creator_sees_the_proposal_and_agrees_to_it(client, db, alice):
    invite = make_invite(db, alice, published=True)
    assert client.post(f"/i/{invite.token}/answer", json=proposing(invite)).status_code == 204  # owner: dropped
    client.post("/logout")
    assert client.post(f"/i/{invite.token}/answer", json=proposing(invite, note="ti va?")).status_code == 204
    login(client, "alice", "testpass123")

    home = client.get("/").text
    assert "Ha proposto" in home and "Propone: domenica a pranzo" in home and "Ha detto sì" not in home
    assert "Giulia" in client.get("/?f=answered").text and "Giulia" not in client.get("/?f=waiting").text

    here = f"/invites/{invite.id}"
    page = client.get(here).text
    assert "Ha detto sì, con una proposta" in page and f'action="{here}/accept"' in page
    assert "Va bene, è deciso" in page

    resp = client.post(f"{here}/accept", follow_redirects=False)
    assert resp.headers["location"] == here
    page = client.get(here).text
    assert "Ha detto sì" in page and "con una proposta" not in page and f'action="{here}/accept"' not in page
    assert "l'hai accettata oggi alle" in page
    # Agreed, it reads as the date, no longer as something she proposes.
    home = client.get("/").text
    assert "Ha detto sì" in home and "domenica a pranzo" in home and "Propone:" not in home
    # And she finds it settled when she opens the link again.
    client.post("/logout")
    assert client.get(f"/i/{invite.token}/data").json()["invite"]["previous_answer"]["pending"] is False


def test_agreeing_twice_or_to_nothing_changes_nothing(client, db, alice):
    plain = make_invite(db, alice, answer="yes")
    resp = client.post(f"/invites/{plain.id}/accept", follow_redirects=False)
    assert resp.headers["location"] == f"/invites/{plain.id}"
    db.expire_all()
    assert db.get(Invite, plain.id).response.accepted_at is None


def test_only_the_owner_can_agree(client, db, alice):
    theirs = make_invite(db, make_user(db, username="bob"), published=True)
    invites.record_answer(theirs, STARTER, proposing(theirs))
    db.commit()
    assert client.post(f"/invites/{theirs.id}/accept").status_code == 404
    db.expire_all()
    assert db.get(Invite, theirs.id).status == "proposal"


# --- Around it ---


def test_the_migration_adds_the_column_to_a_database_made_before_it():
    with db_engine.engine.begin() as connection:
        connection.execute(text("ALTER TABLE invite_responses DROP COLUMN accepted_at"))
    assert "accepted_at" not in {c["name"] for c in inspect(db_engine.engine).get_columns("invite_responses")}
    db_engine._run_migrations()
    db_engine._run_migrations()  # running it again finds nothing to do
    assert "accepted_at" in {c["name"] for c in inspect(db_engine.engine).get_columns("invite_responses")}


def test_the_dev_server_plays_the_creator_agreeing(tmp_path, capsys):
    folder = tmp_path / "_starter"
    shutil.copytree(TEMPLATES_DIR / "_starter", folder)
    with TestClient(devserver.create_app(folder)) as dev:
        dev.post("/i/dev/answer", json={"answer": "yes", "custom_slot": "domenica", "option_id": "o1"})
        assert dev.get("/i/dev/data").json()["invite"]["previous_answer"]["pending"] is True
        back = dev.get("/accept", follow_redirects=False)
        assert back.headers["location"] == "/t/starter/dev/index.html#dev"
        assert dev.get("/i/dev/data").json()["invite"]["previous_answer"]["pending"] is False
        # A yes that picks from the list is settled at once.
        dev.post("/i/dev/answer", json={"answer": "yes", "slot_id": "s1", "option_id": "o1"})
        assert dev.get("/i/dev/data").json()["invite"]["previous_answer"]["pending"] is False
    printed = capsys.readouterr().out
    assert "pending until you open /accept" in printed and "[starter] proposal accepted" in printed
