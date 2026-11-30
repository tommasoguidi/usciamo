"""The recipient's side, write path: the rules an answer must respect, and the
three things a page reports (seen, dodges, the answer)."""

import json

import pytest
from conftest import login, make_invite, make_user, starter_template

from usciamo.config import TEMPLATES_DIR
from usciamo.database.models import Invite, InviteResponse
from usciamo.services import invites
from usciamo.services.invites import InviteError

pytestmark = pytest.mark.usefixtures("today")

STARTER = starter_template()
WITH_MAYBE = starter_template(answers=("yes", "no", "maybe"))


def build(db, *, slots=True, options=True, custom_slot=True, custom_option=True, published=True):
    """An invite with or without listed dates and places, and with or without
    room for the recipient's own proposals."""
    invite = invites.create_draft(db, make_user(db), recipient_name="Giulia", sender_name="Ale")
    when = [invites.parse_slot("2026-12-04", "20:30"), invites.parse_slot("2026-12-05")]
    what = [invites.parse_option("place", "Osteria"), invites.parse_option("activity", "Gelato")]
    invites.set_slots(invite, when if slots else [], allow_custom=custom_slot)
    invites.set_options(invite, what if options else [], allow_custom=custom_option)
    invites.set_style(invite, STARTER, gag_enabled=True, recipient_gender=None)
    if published:
        invites.publish(invite, STARTER)
    db.commit()
    return invite


def yes(invite, **changes) -> dict:
    """A yes picking the first listed date and place, where there are any."""
    payload = {
        "answer": "yes",
        "slot_id": f"s{invite.slots[0].id}" if invite.slots else None,
        "option_id": f"o{invite.options[0].id}" if invite.options else None,
    }
    return {**payload, **changes}


def code_of(invite, payload, template=STARTER) -> str | None:
    """The error an answer raises, or None when it is accepted."""
    try:
        invites.check_answer(invite, template, payload)
    except InviteError as e:
        return e.code
    return None


def readme_example(heading: str) -> dict:
    text = (TEMPLATES_DIR / "README.md").read_text(encoding="utf-8")
    section = text.split(f"### {heading}\n", 1)[1]
    return json.loads(section.split("```json", 1)[1].split("```", 1)[0])


# --- The rules ---


def test_a_plain_yes_with_its_picks_is_accepted(db):
    invite = build(db)
    checked = invites.check_answer(invite, STARTER, yes(invite, note="  ok, ma offri tu ", no_attempts=2))
    assert (checked.answer, checked.slot_id, checked.option_id) == ("yes", invite.slots[0].id, invite.options[0].id)
    assert (checked.custom_slot, checked.custom_option) == (None, None)
    assert checked.note == "ok, ma offri tu" and checked.no_attempts == 2


@pytest.mark.parametrize(
    "payload",
    [None, "yes", ["yes"], 3, {"answer": "yes", "colour": "red"}, {"answer": "yes", "note": 5},
     {"answer": "yes", "slot_id": 1}, {"answer": "yes", "custom_option": ["x"]}],
)
def test_anything_that_is_not_the_answer_object_is_refused(db, payload):
    assert code_of(build(db), payload) == "shape"


def test_the_answer_must_be_one_the_template_offers(db):
    invite = build(db)
    assert code_of(invite, {"answer": "maybe"}) == "answer"
    assert code_of(invite, {"answer": "forse"}, WITH_MAYBE) == "answer"
    assert code_of(invite, {}) == "answer"
    assert code_of(invite, {"answer": "maybe"}, WITH_MAYBE) is None


# What a yes may send on one axis, for every kind of invite. Each row: are there
# listed choices, may the recipient propose, what is sent, is it accepted.
AXIS = [
    (True, False, "id", True),
    (True, False, "nothing", False),
    (True, False, "custom", False),
    (True, True, "id", True),
    (True, True, "custom", True),
    (True, True, "nothing", False),
    (True, True, "both", False),
    (False, True, "nothing", True),
    (False, True, "custom", True),
    (False, False, "nothing", True),
    (False, False, "custom", False),
]


@pytest.mark.parametrize("listed, custom_allowed, sent, accepted", AXIS)
@pytest.mark.parametrize("axis", ["slot", "option"])
def test_what_a_yes_must_send_on_each_axis(db, axis, listed, custom_allowed, sent, accepted):
    on_slot = axis == "slot"
    invite = build(
        db,
        slots=listed if on_slot else True,
        options=listed if not on_slot else True,
        custom_slot=custom_allowed if on_slot else True,
        custom_option=custom_allowed if not on_slot else True,
    )
    rows = invite.slots if on_slot else invite.options
    prefix = "s" if on_slot else "o"
    values = {
        "id": {f"{axis}_id": f"{prefix}{rows[0].id}" if rows else None},
        "custom": {f"{axis}_id": None, f"custom_{axis}": "domenica a pranzo"},
        "nothing": {f"{axis}_id": None},
        "both": {f"{axis}_id": f"{prefix}{rows[0].id}" if rows else None, f"custom_{axis}": "altro"},
    }[sent]
    assert code_of(invite, yes(invite, **values)) == (None if accepted else axis)


def test_an_id_must_be_one_of_this_invites(db):
    invite, other = build(db), make_invite(db, make_user(db, username="bob"), published=True)
    assert code_of(invite, yes(invite, slot_id=f"s{other.slots[0].id}")) == "slot"
    assert code_of(invite, yes(invite, option_id=f"o{other.options[0].id}")) == "option"
    # The other axis's id, a bare number, an invite with nothing listed.
    assert code_of(invite, yes(invite, slot_id=f"o{invite.options[0].id}")) == "slot"
    assert code_of(invite, yes(invite, slot_id=str(invite.slots[0].id))) == "slot"
    empty = invites.create_draft(db, make_user(db, username="carl"), recipient_name="G", sender_name="A")
    invites.set_style(empty, STARTER, gag_enabled=True, recipient_gender=None)
    db.commit()
    assert code_of(empty, {"answer": "yes", "slot_id": "s1"}) == "slot"


def test_a_maybe_may_pick_or_not_but_what_it_picks_must_be_valid(db):
    invite = build(db)
    assert code_of(invite, {"answer": "maybe", "note": "Scrivimi giovedì"}, WITH_MAYBE) is None
    assert code_of(invite, {"answer": "maybe", "custom_slot": "più avanti"}, WITH_MAYBE) is None
    assert code_of(invite, {"answer": "maybe", "slot_id": "s999"}, WITH_MAYBE) == "slot"


def test_a_no_keeps_the_note_and_drops_any_pick(db):
    invite = build(db)
    checked = invites.check_answer(
        invite, STARTER, {"answer": "no", "slot_id": "s999", "custom_option": "x" * 500, "note": "mi dispiace"}
    )
    assert checked == invites.AnswerInput("no", note="mi dispiace")


def test_texts_have_limits(db):
    invite = build(db)
    assert code_of(invite, yes(invite, slot_id=None, custom_slot="x" * 200)) is None
    assert code_of(invite, yes(invite, slot_id=None, custom_slot="x" * 201)) == "too_long"
    assert code_of(invite, yes(invite, note="x" * 500)) is None
    assert code_of(invite, yes(invite, note="x" * 501)) == "too_long"
    # Blank text is no text.
    assert code_of(invite, yes(invite, slot_id=None, custom_slot="   ")) == "slot"


@pytest.mark.parametrize("count", [-1, True, "3", 2.5])
def test_the_dodge_count_must_be_a_whole_number(db, count):
    invite = build(db)
    assert code_of(invite, yes(invite, no_attempts=count)) == "no_attempts"
    with pytest.raises(InviteError):
        invites.set_dodges(invite, STARTER, count)


def test_the_specs_answer_example_is_valid_for_its_invite_example(db):
    """The two examples in templates/README.md agree with each other and with the rules."""
    example = readme_example("Invite data")
    invite = invites.create_draft(db, make_user(db), recipient_name=example["recipient"], sender_name=example["sender"])
    invites.set_slots(
        invite,
        [invites.parse_slot(s["date"], s["time"] or "", s["label"] or "") for s in example["slots"]],
        allow_custom=example["allow_custom_slot"],
    )
    invites.set_options(
        invite,
        [invites.parse_option(o["kind"], o["title"], o["note"] or "", o["address"] or "") for o in example["options"]],
        allow_custom=example["allow_custom_option"],
    )
    db.commit()
    template = starter_template(no_gag_limit=example["no_gag"]["limit"])
    answer = readme_example("Answer")
    assert answer.keys() == invites.ANSWER_KEYS
    checked = invites.check_answer(invite, template, answer)
    assert checked.answer == "yes" and checked.slot_id and checked.option_id


# --- Storing ---


def test_dodges_only_grow_and_stop_at_the_templates_limit(db):
    invite = build(db)
    invites.set_dodges(invite, STARTER, 3)
    invites.set_dodges(invite, STARTER, 1)  # the page was reloaded and counts again
    assert invite.no_attempts == 3
    invites.set_dodges(invite, STARTER, 50)
    assert invite.no_attempts == STARTER.no_gag_limit == 4
    # A sincere ask, or a template with no gag, has no dodges to count.
    sincere = make_invite(db, make_user(db, username="bob"), published=True)
    sincere.gag_enabled = False
    invites.set_dodges(sincere, STARTER, 3)
    assert sincere.no_attempts == 0
    invites.set_dodges(invite, starter_template(no_gag_limit=0), 9)
    assert invite.no_attempts == 4


def test_an_answer_is_stored_marks_the_invite_seen_and_can_be_changed(db):
    invite = build(db)
    invites.record_answer(invite, STARTER, yes(invite, note="ok", no_attempts=2))
    db.commit()
    assert invite.status == "yes" and invite.first_opened_at is not None and invite.no_attempts == 2
    first_opened = invite.first_opened_at
    assert invite.response.slot_id == invite.slots[0].id and invite.response.note == "ok"

    invites.record_answer(invite, STARTER, {"answer": "no", "no_attempts": 4})
    db.commit()
    db.refresh(invite)
    assert db.query(InviteResponse).count() == 1
    assert invite.status == "no" and invite.no_attempts == 4 and invite.first_opened_at == first_opened
    # The date and place of the earlier yes do not linger on the no.
    r = invite.response
    assert (r.slot_id, r.option_id, r.custom_slot, r.custom_option, r.note) == (None, None, None, None, None)


def test_a_refused_answer_stores_nothing(db):
    invite = build(db)
    with pytest.raises(InviteError):
        invites.record_answer(invite, STARTER, yes(invite, slot_id="s999", no_attempts=3))
    db.rollback()
    db.refresh(invite)
    assert invite.response is None and invite.no_attempts == 0 and invite.first_opened_at is None


# --- What the page reports, over HTTP ---


def state(db, invite) -> tuple:
    db.expire_all()
    fresh = db.get(Invite, invite.id)
    return fresh.status, fresh.no_attempts


def test_seen_is_marked_by_the_pages_report_and_only_once(client, db):
    invite = build(db)
    resp = client.post(f"/i/{invite.token}/seen")
    assert resp.status_code == 204 and resp.content == b""
    assert resp.headers["cache-control"] == "no-store"
    assert state(db, invite) == ("seen", 0)
    first = db.get(Invite, invite.id).first_opened_at
    # The first report left this browser the invite's key (test_one_device.py);
    # the second has nothing to leave.
    assert "set-cookie" not in client.post(f"/i/{invite.token}/seen").headers
    db.expire_all()
    assert db.get(Invite, invite.id).first_opened_at == first


def test_every_opening_is_recorded_and_a_reload_is_not_a_new_one(db):
    invite = build(db)
    assert invites.mark_opened(invite) == "opened"
    first = invite.first_opened_at
    assert invite.last_opened_at == first
    # Drawn again at once: the same visit. After a while: a new one.
    assert invites.mark_opened(invite) is None
    invite.last_opened_at -= invites.REOPEN_QUIET
    assert invites.mark_opened(invite) == "reopened"
    assert invite.first_opened_at == first and invite.last_opened_at > first - invites.REOPEN_QUIET
    # An invite opened before openings were counted: the first one stands in.
    invite.last_opened_at = None
    invite.first_opened_at = first - invites.REOPEN_QUIET
    assert invites.mark_opened(invite) == "reopened"


def test_dodges_are_reported_as_a_running_count(client, db):
    invite = build(db)
    assert client.post(f"/i/{invite.token}/dodge", json={"count": 2}).status_code == 204
    # A dodge is proof the page was opened, should the seen report have been lost.
    assert state(db, invite) == ("seen", 2)
    client.post(f"/i/{invite.token}/dodge", json={"count": 99})
    assert state(db, invite) == ("seen", 4)
    for body in ({"count": -1}, {"count": "2"}, {}, [2], 2):
        resp = client.post(f"/i/{invite.token}/dodge", json=body)
        assert resp.status_code == 422 and resp.json()["error"] in ("no_attempts", "shape"), body


def test_an_answer_reaches_the_creators_panel(client, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    resp = client.post(
        f"/i/{invite.token}/answer",
        json={
            "answer": "yes", "slot_id": f"s{invite.slots[0].id}", "custom_slot": None,
            "option_id": None, "custom_option": "una pizza da me", "note": "ok, ma offri tu", "no_attempts": 3,
        },
    )
    assert resp.status_code == 204
    # She picked one of the dates but proposed her own place: not settled yet.
    assert state(db, invite) == ("proposal", 3)
    login(client, "alice", "testpass123")
    page = client.get("/").text
    for text in ("Ha proposto", "ven 4 dic, 20:30, cena", "Propone: una pizza da me", "“ok, ma offri tu”",
                 "Il no è scappato 3 volte prima del sì."):
        assert text in page, text


def test_a_refused_answer_says_why_and_stores_nothing(client, db):
    invite = build(db, custom_slot=False)
    resp = client.post(f"/i/{invite.token}/answer", json={"answer": "yes", "option_id": f"o{invite.options[0].id}"})
    assert resp.status_code == 422 and resp.json() == {"error": "slot"}
    assert state(db, invite) == ("sent", 0)
    assert client.post(f"/i/{invite.token}/answer", json={"answer": "boh"}).json() == {"error": "answer"}


def test_the_body_is_json_whatever_it_says_it_is_and_small(client, db):
    invite = build(db)
    url = f"/i/{invite.token}/answer"
    ok = client.post(url, content=json.dumps({"answer": "no"}), headers={"content-type": "text/plain"})
    assert ok.status_code == 204 and state(db, invite)[0] == "no"
    garbled = client.post(url, content=b"{not json", headers={"content-type": "application/json"})
    assert garbled.status_code == 422 and garbled.json() == {"error": "shape"}
    huge = client.post(url, json={"answer": "no", "note": "x" * 9000})
    assert huge.status_code == 413 and huge.json() == {"error": "too_large"}


def test_the_recipient_can_change_their_answer(client, db):
    invite = build(db)
    url = f"/i/{invite.token}/answer"
    client.post(url, json=yes(invite))
    client.post(url, json={"answer": "no", "note": "ci ho ripensato"})
    assert state(db, invite)[0] == "no"
    assert db.query(InviteResponse).count() == 1
    data = client.get(f"/i/{invite.token}/data").json()["invite"]["previous_answer"]
    assert (data["answer"], data["slot_id"], data["note"]) == ("no", None, "ci ho ripensato")


def test_nothing_the_owner_does_on_their_own_invite_is_recorded(client, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    login(client, "alice", "testpass123")
    base = f"/i/{invite.token}"
    assert client.post(f"{base}/seen").status_code == 204
    assert client.post(f"{base}/dodge", json={"count": 3}).status_code == 204
    assert client.post(f"{base}/answer", json=yes(invite, no_attempts=3)).status_code == 204
    assert state(db, invite) == ("sent", 0) and db.query(InviteResponse).count() == 0
    # The preview still learns that an answer would have been refused.
    refused = client.post(f"{base}/answer", json=yes(invite, slot_id="s999"))
    assert refused.status_code == 422 and refused.json() == {"error": "slot"}

    # Their draft too: the wizard's preview can be played through.
    draft = make_invite(db, owner)
    assert client.post(f"/i/{draft.token}/answer", json=yes(draft)).status_code == 204
    assert state(db, draft) == ("draft", 0)


def test_another_creator_is_a_recipient_like_any_other(client, db):
    invite = build(db)
    make_user(db, username="bob", password="testpass123")
    login(client, "bob", "testpass123")
    assert client.post(f"/i/{invite.token}/answer", json=yes(invite)).status_code == 204
    assert state(db, invite)[0] == "yes"


def test_reports_about_nothing_are_refused_alike(client, db):
    draft = build(db, published=False)
    for token in (draft.token, "A" * 22, "no"):
        for action, body in (("seen", None), ("dodge", {"count": 1}), ("answer", {"answer": "no"})):
            resp = client.post(f"/i/{token}/{action}", json=body)
            assert resp.status_code == 404 and resp.json() == {"error": "not_found"}, (token, action)
    assert state(db, draft) == ("draft", 0)


def test_a_missing_template_refuses_reports_as_an_outage(client, db):
    invite = build(db)
    invite.template_slug = "scomparso"
    db.commit()
    resp = client.post(f"/i/{invite.token}/answer", json={"answer": "no"})
    assert resp.status_code == 503 and resp.json() == {"error": "template"}
    assert state(db, invite)[0] == "sent"
