"""The list of a creator's invites and the page of a published one: views,
what each card tells, the answer, duplicating and archiving."""

import pytest
from conftest import login, make_invite, make_user

from usciamo.database.models import Invite
from usciamo.services import invites
from usciamo.services.clock import now_utc_naive

pytestmark = pytest.mark.usefixtures("today")


@pytest.fixture
def alice(client, db):
    user = make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    return user


def post(client, path, **data):
    return client.post(path, data=data, follow_redirects=False)


def names_on(page: str) -> set[str]:
    return {name for name in ("Bea", "Carla", "Dora", "Elsa", "Fede", "Gaia", "Ines") if name in page}


@pytest.fixture
def one_of_each(db, alice):
    """An invite in every stage, plus an archived one."""
    made = {
        "draft": make_invite(db, alice, recipient_name="Bea"),
        "sent": make_invite(db, alice, recipient_name="Carla", published=True),
        "seen": make_invite(db, alice, recipient_name="Dora", opened=True),
        "yes": make_invite(db, alice, recipient_name="Elsa", answer="yes"),
        "no": make_invite(db, alice, recipient_name="Fede", answer="no"),
        "maybe": make_invite(db, alice, recipient_name="Gaia", answer="maybe"),
        "archived": make_invite(db, alice, recipient_name="Ines", answer="yes"),
    }
    invites.set_archived(made["archived"], True)
    db.commit()
    return made


# --- Views ---


def test_views_pick_invites_by_status(one_of_each):
    def picked(view):
        return {key for key, invite in one_of_each.items() if invites.in_view(invite, view)}

    assert picked("all") == {"draft", "sent", "seen", "yes", "no", "maybe"}
    assert picked("waiting") == {"sent", "seen"}
    assert picked("answered") == {"yes", "no", "maybe"}
    assert picked("drafts") == {"draft"}
    assert picked("archived") == {"archived"}
    # An unknown view is the whole list.
    assert picked("boh") == picked("all")


def test_home_shows_one_view_at_a_time(client, one_of_each):
    everyone = {"Bea", "Carla", "Dora", "Elsa", "Fede", "Gaia"}
    assert names_on(client.get("/").text) == everyone
    assert names_on(client.get("/?f=waiting").text) == {"Carla", "Dora"}
    assert names_on(client.get("/?f=answered").text) == {"Elsa", "Fede", "Gaia"}
    assert names_on(client.get("/?f=drafts").text) == {"Bea"}
    assert names_on(client.get("/?f=archived").text) == {"Ines"}
    assert names_on(client.get("/?f=boh").text) == everyone


def test_the_chip_of_the_current_view_is_marked(client, one_of_each):
    page = client.get("/?f=waiting").text
    assert 'href="/?f=waiting" aria-current="page"' in page
    assert 'href="/" aria-current="page"' not in page
    assert "Archiviati (1)" in page
    archived = client.get("/?f=archived").text
    assert "Inviti archiviati" in archived and "Torna agli inviti" in archived


def test_an_empty_view_says_so(client, db, alice):
    make_invite(db, alice)
    page = client.get("/?f=answered").text
    assert "Nessun invito qui." in page and "Ancora nessun invito" not in page
    assert "Archiviati (" not in page


# --- What a card tells ---


def test_a_yes_shows_when_where_the_note_and_the_dodges(client, db, alice):
    invite = make_invite(db, alice, answer="yes")
    invite.response.note = "ok, ma offri tu"
    invite.no_attempts = 4
    db.commit()
    page = client.get("/").text
    for text in ("Ha detto sì", "ven 4 dic, 20:30, cena", "Aperitivo in Piazza del Campo",
                 "“ok, ma offri tu”", "Il no è scappato 4 volte prima del sì."):
        assert text in page, text
    # An answered invite needs no link to copy from the list.
    assert "Copia link" not in page


def test_a_counter_proposal_is_told_as_such(client, db, alice):
    invite = make_invite(db, alice, answer="yes")
    invite.response.slot_id = invite.response.option_id = None
    invite.response.custom_slot = "domenica a pranzo"
    invite.response.custom_option = "una pizza da me"
    db.commit()
    page = client.get("/").text
    assert "Propone: domenica a pranzo" in page and "Propone: una pizza da me" in page


def test_a_no_tells_how_the_dodging_ended(client, db, alice):
    invite = make_invite(db, alice, answer="no")
    invite.no_attempts = 1
    db.commit()
    page = client.get("/").text
    assert "Ha detto no" in page and "Il no è scappato 1 volta, poi si è fatto prendere." in page


def test_waiting_invites_say_whether_they_were_opened_and_offer_the_link(client, db, alice):
    sent = make_invite(db, alice, recipient_name="Carla", published=True)
    page = client.get("/").text
    assert "Non ancora aperto." in page and "Starter, creato il " in page
    assert f'data-text="http://localhost:8000/i/{sent.token}"' in page and "Copia link" in page

    sent.first_opened_at = now_utc_naive()
    sent.no_attempts = 2
    db.commit()
    page = client.get("/").text
    assert "Aperto oggi alle " in page and "nessuna risposta per ora" in page
    assert "Il no è scappato 2 volte." in page


def test_a_draft_card_counts_what_it_proposes(client, db, alice):
    make_invite(db, alice)
    post(client, "/invites", sender_name="Ale")
    page = client.get("/?f=drafts").text
    assert "Starter, 2 date, 2 proposte" in page
    assert "Bozza senza nome" in page and "Senza stile, 0 date, 0 proposte" in page
    assert "Copia link" not in page


def test_the_list_shows_only_my_invites(client, db, alice):
    make_invite(db, make_user(db, username="bob"), recipient_name="Elsa", answer="yes")
    assert "Ancora nessun invito" in client.get("/").text


# --- The page of a published invite ---


def test_the_invite_page_shows_the_answer(client, db, alice):
    invite = make_invite(db, alice, answer="maybe")
    invite.response.note = "Scrivimi giovedì"
    db.commit()
    page = client.get(f"/invites/{invite.id}").text
    assert "Ha detto forse" in page and "“Scrivimi giovedì”" in page
    assert "Risposta di oggi alle " in page
    assert f"/i/{invite.token}" in page


def test_the_invite_page_tells_the_wait(client, db, alice):
    invite = make_invite(db, alice, published=True)
    page = client.get(f"/invites/{invite.id}").text
    assert "In attesa" in page and "Non ancora aperto." in page and "Il link è pronto" in page


def test_duplicating_opens_a_new_draft_on_its_review(client, db, alice):
    original = make_invite(db, alice, answer="yes")
    resp = post(client, f"/invites/{original.id}/duplicate")
    copy = db.query(Invite).filter(Invite.id != original.id).one()
    assert resp.headers["location"] == f"/invites/{copy.id}/review"
    assert copy.is_draft and copy.token != original.token and copy.response is None
    assert copy.recipient_name == "Giulia" and len(copy.slots) == 2 and len(copy.options) == 2
    db.refresh(original)
    assert original.status == "yes"
    # The copy can be edited, the original cannot.
    post(client, f"/invites/{copy.id}/who", recipient_name="Sara", sender_name="Ale")
    db.expire_all()
    assert db.get(Invite, copy.id).recipient_name == "Sara"
    assert db.get(Invite, original.id).recipient_name == "Giulia"


def test_archiving_hides_from_the_list_and_restoring_brings_back(client, db, alice):
    invite = make_invite(db, alice, answer="no")
    here = f"/invites/{invite.id}"
    assert f'action="{here}/archive"' in client.get(here).text

    assert post(client, f"{here}/archive").headers["location"] == "/"
    assert "Giulia" not in client.get("/").text and "Archiviati (1)" in client.get("/").text
    assert "Giulia" in client.get("/?f=archived").text
    # The page still answers, says it is archived, and offers the way back.
    page = client.get(here).text
    assert "archiviato" in page and f'action="{here}/unarchive"' in page
    assert f'action="{here}/archive"' not in page

    assert post(client, f"{here}/unarchive").headers["location"] == here
    assert "Giulia" in client.get("/").text and "Archiviati (" not in client.get("/").text


def test_someone_elses_invite_cannot_be_duplicated_or_archived(client, db, alice):
    theirs = make_invite(db, make_user(db, username="bob"), answer="yes")
    for action in ("duplicate", "archive", "unarchive"):
        assert post(client, f"/invites/{theirs.id}/{action}").status_code == 404, action
    db.expire_all()
    assert db.query(Invite).count() == 1 and not db.query(Invite).one().is_archived
