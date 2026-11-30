"""The invite pages: the wizard that saves a draft step by step, the review
that publishes it, the page of a published invite, and the list on the home."""

import datetime as dt
import re

import pytest
from conftest import login, make_invite, make_user, starter_template

from usciamo.database.models import Invite, InviteOption, InviteSlot
from usciamo.landing import catalog
from usciamo.services import invites

pytestmark = pytest.mark.usefixtures("today")

WIZARD_PAGES = ("who", "when", "what", "style", "review")
# The publish button's own attribute, right after its disabled: classes.
PUBLISH_DISABLED = 'disabled:shadow-none" disabled'


@pytest.fixture
def alice(client, db):
    user = make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    return user


def post(client, path, **data):
    return client.post(path, data=data, follow_redirects=False)


def only_invite(db) -> Invite:
    db.expire_all()
    return db.query(Invite).one()


# --- Step 1: per chi ---


def test_opening_the_wizard_creates_nothing(client, db, alice):
    page = client.get("/invites/new")
    assert page.status_code == 200 and 'action="/invites"' in page.text
    assert db.query(Invite).count() == 0


def test_first_step_creates_the_draft_and_leads_to_the_dates(client, db, alice):
    resp = post(client, "/invites", recipient_name=" Giulia ", sender_name="Ale", message="Ciao")
    invite = only_invite(db)
    assert resp.headers["location"] == f"/invites/{invite.id}/when"
    assert (invite.owner_id, invite.recipient_name, invite.sender_name, invite.message) == (
        alice.id, "Giulia", "Ale", "Ciao",
    )
    assert invite.is_draft


def test_signature_is_prefilled_from_the_latest_invite(client, db, alice):
    assert 'name="sender_name" id="sender_name" value=' not in client.get("/invites/new").text
    make_invite(db, alice, sender_name="Ale")
    make_invite(db, alice, sender_name="Alessandro")
    assert 'value="Alessandro"' in client.get("/invites/new").text


def test_a_text_too_long_is_refused_and_given_back(client, db, alice):
    page = post(client, "/invites", recipient_name="G" * 41, sender_name="Ale")
    assert "troppo lungo" in page.text and "G" * 41 in page.text
    assert db.query(Invite).count() == 0

    invite = make_invite(db, alice)
    page = post(client, f"/invites/{invite.id}/who", recipient_name="Sara", sender_name="A" * 41)
    assert "troppo lungo" in page.text
    assert only_invite(db).recipient_name == "Giulia"


def test_editing_who_saves_and_moves_on(client, db, alice):
    invite = make_invite(db, alice)
    page = client.get(f"/invites/{invite.id}/who").text
    assert 'value="Giulia"' in page and "Ho una domanda per te." in page
    resp = post(client, f"/invites/{invite.id}/who", recipient_name="Sara", sender_name="Ale", message="")
    assert resp.headers["location"] == f"/invites/{invite.id}/when"
    invite = only_invite(db)
    assert invite.recipient_name == "Sara" and invite.message is None


# --- Step 2: quando ---


def test_dates_are_saved_row_by_row(client, db, alice):
    invite = make_invite(db, alice)
    # Empty times and labels must keep their place, or they would slide onto
    # the wrong day.
    resp = client.post(
        f"/invites/{invite.id}/when",
        data={
            "slot_date": ["2026-12-06", "2026-12-04", "2026-12-04"],
            "slot_time": ["", "20:30", ""],
            "slot_label": ["aperitivo", "", "dopocena"],
        },
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/invites/{invite.id}/what"
    invite = only_invite(db)
    assert [(s.date.day, s.time and s.time.strftime("%H:%M"), s.label) for s in invite.slots] == [
        (4, "20:30", None), (4, None, "dopocena"), (6, None, "aperitivo"),
    ]
    # The checkbox was not sent: the recipient cannot propose another day.
    assert not invite.allow_custom_slot

    page = client.get(f"/invites/{invite.id}/when").text
    assert page.count('class="slot-row') == 4  # three rows and the script's template
    assert 'data-date="2026-12-04"' in page and 'value="20:30"' in page
    assert '<option value="dopocena" selected>' in page
    assert 'var TODAY = "2026-11-29"' in page


def test_no_dates_is_a_valid_choice(client, db, alice):
    invite = make_invite(db, alice)
    post(client, f"/invites/{invite.id}/when", allow_custom="on")
    invite = only_invite(db)
    assert invite.slots == [] and invite.allow_custom_slot


@pytest.mark.parametrize(
    "dates, message",
    [
        (["2026-11-28"], "già passata"),
        (["domani"], "non è valida"),
        ([f"2026-12-{day:02d}" for day in range(1, 8)], "al massimo 6"),
    ],
)
def test_bad_dates_are_refused_and_the_rows_stay_on_the_page(client, db, alice, dates, message):
    invite = make_invite(db, alice)
    page = client.post(f"/invites/{invite.id}/when", data={"slot_date": dates})
    assert message in page.text
    assert f'data-date="{dates[0]}"' in page.text
    assert len(only_invite(db).slots) == 2


def test_a_bad_time_is_refused(client, db, alice):
    invite = make_invite(db, alice)
    page = post(client, f"/invites/{invite.id}/when", slot_date="2026-12-04", slot_time="sera")
    assert "orari non è valido" in page.text


# --- Step 3: dove o cosa ---


def test_places_and_ideas_are_saved_in_order_and_blank_rows_dropped(client, db, alice):
    invite = make_invite(db, alice)
    resp = client.post(
        f"/invites/{invite.id}/what",
        data={
            "option_kind": ["activity", "place", "activity"],
            "option_title": ["Cinema", "Osteria", ""],
            "option_note": ["", "i pici", ""],
            "option_address": ["", "Via di Città", ""],
            "allow_custom": "on",
        },
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/invites/{invite.id}/style"
    invite = only_invite(db)
    assert [(o.kind, o.title, o.note, o.address) for o in invite.options] == [
        ("activity", "Cinema", None, None), ("place", "Osteria", "i pici", "Via di Città"),
    ]
    assert invite.allow_custom_option
    page = client.get(f"/invites/{invite.id}/what").text
    assert 'value="Osteria"' in page and 'value="Via di Città"' in page


def test_a_proposal_needs_a_name(client, db, alice):
    invite = make_invite(db, alice)
    page = client.post(
        f"/invites/{invite.id}/what",
        data={"option_kind": ["place"], "option_title": [""], "option_note": ["bello"], "option_address": [""]},
    )
    assert "Dai un nome" in page.text and 'value="bello"' in page.text
    assert len(only_invite(db).options) == 2


def test_too_many_proposals_are_refused(client, db, alice):
    invite = make_invite(db, alice)
    page = client.post(
        f"/invites/{invite.id}/what",
        data={
            "option_kind": ["activity"] * 7,
            "option_title": [f"Idea {n}" for n in range(7)],
            "option_note": [""] * 7,
            "option_address": [""] * 7,
        },
    )
    assert "al massimo 6" in page.text


# --- Step 4: stile ---


def test_style_offers_the_templates_and_saves_the_choice(client, db, alice):
    invite = make_invite(db, alice)
    page = client.get(f"/invites/{invite.id}/style").text
    assert 'value="starter"' in page and "Il No scappa 4 volte" in page
    assert 'data-gendered="yes"' in page

    resp = post(client, f"/invites/{invite.id}/style", template="starter", sincere="on", gender="m")
    assert resp.headers["location"] == f"/invites/{invite.id}/review"
    invite = only_invite(db)
    assert (invite.template_slug, invite.gag_enabled, invite.recipient_gender) == ("starter", False, "m")
    # Neutral is the empty value: nothing is stored.
    post(client, f"/invites/{invite.id}/style", template="starter", gender="")
    invite = only_invite(db)
    assert invite.gag_enabled and invite.recipient_gender is None


def test_style_needs_a_template_that_is_offered(client, db, alice):
    invite = make_invite(db, alice)
    for data in ({}, {"template": "non-esiste"}, {"template": "starter", "gender": "x"}):
        page = client.post(f"/invites/{invite.id}/style", data=data)
        assert "Scegli uno stile" in page.text or "non valida" in page.text, data


def test_style_shows_a_templates_own_picture_when_it_has_one(client, db, alice, monkeypatch):
    invite = make_invite(db, alice)
    # The real templates carry one; the starter does not.
    page = client.get(f"/invites/{invite.id}/style").text
    bigliettino = catalog.get("bigliettino")
    assert f'<img src="/t/bigliettino/{bigliettino.revision}/preview.webp"' in page
    assert "/t/starter/" not in page
    assert client.get(f"/t/bigliettino/{bigliettino.revision}/preview.webp").headers["content-type"] == "image/webp"

    pictured = starter_template(preview=True)
    monkeypatch.setattr(catalog, "offered", lambda: {"starter": pictured})
    page = client.get(f"/invites/{invite.id}/style").text
    assert f'<img src="/t/starter/{pictured.revision}/preview.webp"' in page


def test_with_no_template_to_offer_the_page_says_so(client, db, alice, monkeypatch):
    # Production before the first templates ship: the starter stays hidden.
    monkeypatch.setattr(catalog, "offered", lambda: {})
    invite = make_invite(db, alice)
    page = client.get(f"/invites/{invite.id}/style").text
    assert "nessuno stile" in page and 'name="template"' not in page
    # The stored slug no longer resolves: the review asks for a style again.
    assert "Scegli uno stile" in client.get(f"/invites/{invite.id}/review").text


# --- Leaving a draft's steps ---


def back_arrow(page: str) -> str:
    return re.search(r'<a href="([^"]+)"[^>]*aria-label="Indietro"', page).group(1)


def test_walking_the_steps_a_draft_can_be_saved_and_left_at_any_of_them(client, db, alice):
    # A new invite has no draft yet: one button, and the arrow goes to the list.
    new = client.get("/invites/new").text
    assert ">Avanti</button>" in new and "Salva e vai al riepilogo" not in new and back_arrow(new) == "/"

    invite = make_invite(db, alice)
    review = f"/invites/{invite.id}/review"
    for step, before in (("who", review), ("when", f"/invites/{invite.id}/who"), ("what", f"/invites/{invite.id}/when")):
        page = client.get(f"/invites/{invite.id}/{step}").text
        assert ">Avanti</button>" in page and ">Salva e vai al riepilogo</button>" in page, step
        assert back_arrow(page) == before, step
    # The last step leads to the review anyway.
    style = client.get(f"/invites/{invite.id}/style").text
    assert ">Avanti</button>" in style and "Salva e vai al riepilogo" not in style

    # The second button posts then=review after the form's own empty "then": it
    # wins, in the steps read field by field and in those read as rows.
    resp = client.post(
        f"/invites/{invite.id}/who",
        data={"recipient_name": "Sara", "sender_name": "Ale", "then": ["", "review"]},
        follow_redirects=False,
    )
    assert resp.headers["location"] == review and only_invite(db).recipient_name == "Sara"
    resp = client.post(
        f"/invites/{invite.id}/when",
        data={"slot_date": "2026-12-08", "slot_time": "", "slot_label": "", "then": ["", "review"]},
        follow_redirects=False,
    )
    assert resp.headers["location"] == review and [slot.date.isoformat() for slot in only_invite(db).slots] == ["2026-12-08"]
    # "Avanti" still leads on.
    resp = post(client, f"/invites/{invite.id}/who", recipient_name="Sara", sender_name="Ale", then="")
    assert resp.headers["location"] == f"/invites/{invite.id}/when"


def test_a_step_opened_from_the_review_saves_and_goes_back_there(client, db, alice):
    invite = make_invite(db, alice)
    review = f"/invites/{invite.id}/review"
    for step in WIZARD_PAGES[:-1]:
        page = client.get(f"/invites/{invite.id}/{step}?then=review").text
        # One button, which says what it does; the arrow leaves without saving.
        assert ">Salva</button>" in page and ">Avanti</button>" not in page, step
        assert "Salva e vai al riepilogo" not in page
        assert back_arrow(page) == review, step
        # Moving to another step stays in this way of editing.
        for other in WIZARD_PAGES[:-1]:
            if other != step:
                assert f'href="/invites/{invite.id}/{other}?then=review"' in page, (step, other)
    # A step refused comes back still as an edit from the review.
    page = client.post(f"/invites/{invite.id}/who", data={"recipient_name": "x" * 99, "sender_name": "Ale", "then": "review"}).text
    assert "troppo lungo" in page and ">Salva</button>" in page and back_arrow(page) == review


# --- Review and publication ---


def test_a_step_reached_from_the_review_goes_back_to_it(client, db, alice):
    invite = make_invite(db, alice)
    review = client.get(f"/invites/{invite.id}/review").text
    assert f'href="/invites/{invite.id}/when?then=review"' in review
    assert 'name="then" value="review"' in client.get(f"/invites/{invite.id}/when?then=review").text
    for step, data in (
        ("who", {"recipient_name": "Giulia", "sender_name": "Ale"}),
        ("when", {}),
        ("what", {}),
    ):
        resp = client.post(f"/invites/{invite.id}/{step}", data={**data, "then": "review"}, follow_redirects=False)
        assert resp.headers["location"] == f"/invites/{invite.id}/review", step


def test_review_shows_the_invite_and_publishes_it(client, db, alice):
    invite = make_invite(db, alice)
    page = client.get(f"/invites/{invite.id}/review").text
    for text in ("Giulia", "Ale", "ven 4 dic, 20:30, cena", "Aperitivo in Piazza del Campo", "Starter", "femminile"):
        assert text in page, text
    assert "Prima di pubblicare" not in page and PUBLISH_DISABLED not in page

    resp = post(client, f"/invites/{invite.id}/publish")
    assert resp.headers["location"] == f"/invites/{invite.id}"
    invite = only_invite(db)
    assert invite.status == "sent" and invite.template_version

    page = client.get(f"/invites/{invite.id}").text
    assert f"http://localhost:8000/i/{invite.token}" in page
    assert "Copia" in page and "Condividi" in page and "Inviato" in page
    assert "Modifica" not in page


def test_an_unfinished_draft_is_not_published(client, db, alice):
    post(client, "/invites", recipient_name="Sara")
    invite = only_invite(db)
    page = client.get(f"/invites/{invite.id}/review").text
    assert "Manca la tua firma" in page and "Scegli uno stile" in page
    assert PUBLISH_DISABLED in page
    # A hand-made request gets no further than the button.
    resp = post(client, f"/invites/{invite.id}/publish")
    assert resp.headers["location"] == f"/invites/{invite.id}/review"
    assert only_invite(db).is_draft
    # The page of a draft is its review.
    assert client.get(f"/invites/{invite.id}", follow_redirects=False).headers["location"].endswith("/review")


def test_on_a_sunday_the_draft_stays_a_draft(client, db, alice, sunday, monkeypatch):
    invite = make_invite(db, alice)
    review = f"/invites/{invite.id}/review"
    # Nothing gives it away: the button is there as on any other day.
    page = client.get(review).text
    assert "domenica" not in page and PUBLISH_DISABLED not in page

    resp = post(client, f"/invites/{invite.id}/publish")
    assert resp.headers["location"] == f"{review}?rest=1"
    assert only_invite(db).is_draft
    page = client.get(f"{review}?rest=1").text
    assert "Certe cose non si fanno la domenica" in page and "resta in bozza" in page
    assert PUBLISH_DISABLED not in page

    # The same address opened on Monday says nothing, and the button works.
    monkeypatch.setattr(invites, "today_local", lambda: sunday + dt.timedelta(days=1))
    assert "domenica" not in client.get(f"{review}?rest=1").text
    resp = post(client, f"/invites/{invite.id}/publish")
    assert resp.headers["location"] == f"/invites/{invite.id}"
    assert only_invite(db).status == "sent"


def test_a_draft_with_something_missing_hears_of_that_on_a_sunday_too(client, db, alice, sunday):
    post(client, "/invites", recipient_name="Sara")
    invite = only_invite(db)
    resp = post(client, f"/invites/{invite.id}/publish")
    assert resp.headers["location"] == f"/invites/{invite.id}/review"
    page = client.get(f"/invites/{invite.id}/review").text
    assert "Manca la tua firma" in page and "domenica" not in page


def test_the_invites_page_says_when_the_recipient_last_came_back(client, db, alice):
    invite = make_invite(db, alice, opened=True)
    assert "Riaperto" not in client.get(f"/invites/{invite.id}").text
    # One opening so far: the first is also the last, and is told already.
    invite.first_opened_at = invite.last_opened_at = dt.datetime(2026, 11, 26, 19, 0)
    db.commit()
    assert "Riaperto" not in client.get(f"/invites/{invite.id}").text
    invite.last_opened_at = dt.datetime(2026, 11, 27, 21, 14)
    db.commit()
    assert "Riaperto l'ultima volta ven 27 nov alle 22:14." in client.get(f"/invites/{invite.id}").text


def test_a_published_invite_cannot_be_edited_from_the_pages(client, db, alice):
    invite = make_invite(db, alice, published=True)
    here = f"/invites/{invite.id}"
    for page in WIZARD_PAGES:
        assert client.get(f"{here}/{page}", follow_redirects=False).headers["location"] == here, page
    for step, data in (
        ("who", {"recipient_name": "Sara", "sender_name": "X"}),
        ("when", {"slot_date": "2026-12-20"}),
        ("what", {"option_kind": "activity", "option_title": "Altro"}),
        ("style", {"template": "starter", "sincere": "on"}),
        ("publish", {}),
    ):
        assert client.post(f"{here}/{step}", data=data, follow_redirects=False).headers["location"] == here, step
    invite = only_invite(db)
    assert invite.recipient_name == "Giulia" and len(invite.slots) == 2 and invite.gag_enabled
    assert [o.title for o in invite.options][1] == "Gelato e passeggiata"


# --- Whose invite it is ---


def test_invite_pages_require_login(client, db):
    invite = make_invite(db, make_user(db))
    for path in ("/invites/new", f"/invites/{invite.id}", *(f"/invites/{invite.id}/{p}" for p in WIZARD_PAGES)):
        assert client.get(path, follow_redirects=False).headers["location"] == "/login", path
    assert post(client, "/invites", recipient_name="Sara").headers["location"] == "/login"
    assert db.query(Invite).count() == 1


def test_someone_elses_invite_is_a_404_everywhere(client, db, alice):
    theirs = make_invite(db, make_user(db, username="bob"), published=False)
    here = f"/invites/{theirs.id}"
    for path in (here, *(f"{here}/{p}" for p in WIZARD_PAGES)):
        assert client.get(path).status_code == 404, path
    for action in ("who", "when", "what", "style", "publish", "delete"):
        assert client.post(f"{here}/{action}", data={"recipient_name": "Mia"}).status_code == 404, action
    invite = only_invite(db)
    assert invite.recipient_name == "Giulia" and invite.is_draft


# --- Deleting, and the list ---


def test_deleting_an_invite_from_its_page(client, db, alice):
    draft = make_invite(db, alice)
    published = make_invite(db, alice, answer="yes")
    assert f'action="/invites/{draft.id}/delete"' in client.get(f"/invites/{draft.id}/review").text
    assert f'action="/invites/{published.id}/delete"' in client.get(f"/invites/{published.id}").text
    for invite in (draft, published):
        assert post(client, f"/invites/{invite.id}/delete").headers["location"] == "/"
    assert db.query(Invite).count() == 0
    assert db.query(InviteSlot).count() == 0 and db.query(InviteOption).count() == 0


def test_home_lists_my_invites_with_their_status(client, db, alice):
    assert "Crea il primo invito" in client.get("/").text
    make_invite(db, alice, recipient_name="Giulia", answer="yes")
    make_invite(db, alice, recipient_name="Chiara", opened=True)
    make_invite(db, alice, recipient_name="Sara", published=True)
    post(client, "/invites", sender_name="Ale")
    make_invite(db, make_user(db, username="bob"), recipient_name="Elena")
    page = client.get("/").text
    for text in ("Giulia", "Ha detto sì", "Chiara", "Visto", "Sara", "Inviato", "Bozza senza nome", "Bozza"):
        assert text in page, text
    assert "Elena" not in page and "Ancora nessun invito" not in page
    # Newest first.
    assert page.index("Bozza senza nome") < page.index("Sara") < page.index("Chiara") < page.index("Giulia")


def test_nuovo_tab_leads_to_the_wizard(client, db, alice):
    page = client.get("/invites/new").text
    def bar_tab(page, href):
        return page[page.index(f'href="{href}" class="flex flex-col'):][:300]

    assert 'aria-current="page"' in bar_tab(page, "/invites/new") and "bg-blush" in bar_tab(page, "/invites/new")
    # The pill is on one tab at a time: Nuovo wears it only here.
    assert "bg-blush" not in bar_tab(page, "/") and "bg-blush" not in bar_tab(page, "/settings")
    # An existing invite belongs to the Inviti tab.
    invite = make_invite(db, alice)
    page = client.get(f"/invites/{invite.id}/when").text
    assert 'aria-current="page"' in bar_tab(page, "/") and "bg-blush" in bar_tab(page, "/")
    assert "bg-blush" not in bar_tab(page, "/invites/new")


def test_long_words_break_instead_of_widening_the_page(client, db, alice):
    # What people type may hold a word longer than a phone is wide (a pasted
    # address): the panel breaks it, and a fieldset, which by itself is never
    # narrower than its content, is told it may be.
    invite = make_invite(db, alice)
    assert "[overflow-wrap:anywhere]" in re.search(r"<body[^>]*>", client.get("/").text).group()
    page = client.get(f"/invites/{invite.id}/style").text
    assert all("min-w-0" in tag for tag in re.findall(r"<fieldset[^>]*>", page))


# --- Privacy ---


def test_privacy_covers_invites_recipients_and_the_server_log(client):
    page = client.get("/privacy").text
    for text in (
        "Se crei inviti",
        "Se hai ricevuto un invito",
        "momento della prima apertura",
        "Registro tecnico",
        "indirizzo IP",
        "alle loro risposte",
        "La canzone",
        "Apple dal nostro server",
        "Senza musica",
    ):
        assert text in page, text
