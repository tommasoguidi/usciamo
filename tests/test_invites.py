"""Invites, below the pages: the model, the rules of each stage of an invite's
life, and the data a template receives."""

import datetime as dt
import json

import pytest
from conftest import TODAY, login, make_invite, make_user, starter_template

from usciamo.config import TEMPLATES_DIR
from usciamo.database.models import Invite, InviteOption, InviteResponse, InviteSlot
from usciamo.landing import contract
from usciamo.services import invites
from usciamo.services.invites import InviteError

pytestmark = pytest.mark.usefixtures("today")


def error_code(call, *args, **kwargs) -> str:
    with pytest.raises(InviteError) as raised:
        call(*args, **kwargs)
    return raised.value.code


def readme_example(heading: str) -> dict:
    """The first JSON block under a heading of templates/README.md."""
    text = (TEMPLATES_DIR / "README.md").read_text(encoding="utf-8")
    section = text.split(f"### {heading}\n", 1)[1]
    return json.loads(section.split("```json", 1)[1].split("```", 1)[0])


# --- The model ---


def test_a_new_invite_is_a_draft_with_its_own_link(db):
    owner = make_user(db)
    first = invites.create_draft(db, owner, recipient_name="  Giulia ")
    second = invites.create_draft(db, owner)
    db.commit()
    assert first.status == "draft" and first.is_draft and not first.is_archived
    assert first.recipient_name == "Giulia"
    # A bare draft is allowed: the wizard fills it step by step.
    assert second.recipient_name is None and second.slots == [] and second.options == []
    assert len(first.token) >= 20 and first.token != second.token
    assert first.gag_enabled and first.allow_custom_slot and first.allow_custom_option


def test_status_follows_what_happened(db):
    owner = make_user(db)
    assert make_invite(db, owner).status == "draft"
    assert make_invite(db, owner, published=True).status == "sent"
    assert make_invite(db, owner, opened=True).status == "seen"
    for answer in ("yes", "no", "maybe"):
        assert make_invite(db, owner, answer=answer).status == answer


def test_archiving_is_apart_from_the_status(db):
    invite = make_invite(db, make_user(db), answer="yes")
    invites.set_archived(invite, True)
    assert invite.is_archived and invite.status == "yes"
    invites.set_archived(invite, False)
    assert not invite.is_archived


def test_deleting_an_invite_takes_everything_with_it(db):
    owner = make_user(db)
    invite = make_invite(db, owner, answer="yes")
    other = make_invite(db, owner, answer="no")
    db.delete(invite)
    db.commit()
    assert [i.id for i in db.query(Invite)] == [other.id]
    for table in (InviteSlot, InviteOption):
        assert {row.invite_id for row in db.query(table)} == {other.id}
    assert [r.invite_id for r in db.query(InviteResponse)] == [other.id]


def test_deleting_an_account_deletes_its_invites_and_their_answers(client, db):
    alice = make_user(db, username="alice", password="testpass123")
    bob = make_user(db, username="bob")
    make_invite(db, alice, answer="yes")
    make_invite(db, alice)
    kept = make_invite(db, bob, answer="maybe")
    login(client, "alice", "testpass123")
    client.post("/account/delete", data={"password": "testpass123"}, follow_redirects=False)
    db.expire_all()
    assert [i.id for i in db.query(Invite)] == [kept.id]
    for table in (InviteSlot, InviteOption, InviteResponse):
        assert {row.invite_id for row in db.query(table)} == {kept.id}


def test_someone_elses_invite_looks_missing(db):
    alice, bob = make_user(db, username="alice"), make_user(db, username="bob")
    invite = make_invite(db, alice)
    assert invites.get_owned(db, alice, invite.id).id == invite.id
    assert invites.get_owned(db, bob, invite.id) is None
    assert invites.get_owned(db, alice, invite.id + 1) is None


# --- A draft's content ---


def test_texts_are_trimmed_emptied_and_capped(db):
    invite = invites.create_draft(db, make_user(db))
    invites.set_who(invite, recipient_name=" Giulia ", sender_name="", message="   ")
    assert (invite.recipient_name, invite.sender_name, invite.message) == ("Giulia", None, None)
    invites.set_who(invite, recipient_name="G" * 40, sender_name="A", message="m" * 300)
    for field, length in (("recipient_name", 41), ("sender_name", 41), ("message", 301)):
        values = {"recipient_name": "G", "sender_name": "A", "message": "", field: "x" * length}
        assert error_code(invites.set_who, invite, **values) == "too_long"


def test_slots_parse_from_form_fields():
    slot = invites.parse_slot(" 2026-12-04 ", "20:30", " cena ")
    assert slot == invites.SlotInput(dt.date(2026, 12, 4), dt.time(20, 30), "cena")
    assert invites.parse_slot("2026-12-05") == invites.SlotInput(dt.date(2026, 12, 5))
    assert error_code(invites.parse_slot, "4 dicembre") == "slot_date"
    assert error_code(invites.parse_slot, "2026-02-30") == "slot_date"
    assert error_code(invites.parse_slot, "2026-12-04", "sera") == "slot_time"
    assert error_code(invites.parse_slot, "2026-12-04", "", "x" * 31) == "too_long"


def test_slots_are_kept_in_calendar_order_without_repeats(db):
    invite = invites.create_draft(db, make_user(db))
    invites.set_slots(
        invite,
        [
            invites.parse_slot("2026-12-05", "", "aperitivo"),
            invites.parse_slot("2026-12-04", "20:30"),
            invites.parse_slot("2026-12-04"),
            invites.parse_slot("2026-12-04", "18:00"),
            invites.parse_slot("2026-12-04", "20:30"),
        ],
        allow_custom=False,
    )
    db.commit()
    assert [(s.date.day, s.time, s.label, s.position) for s in invite.slots] == [
        (4, dt.time(18, 0), None, 0),
        (4, dt.time(20, 30), None, 1),
        (4, None, None, 2),
        (5, None, "aperitivo", 3),
    ]
    assert not invite.allow_custom_slot
    # Saving the step again replaces the list, it does not add to it.
    invites.set_slots(invite, [invites.parse_slot("2026-12-06")], allow_custom=True)
    db.commit()
    assert db.query(InviteSlot).count() == 1 and invite.allow_custom_slot


def test_slots_have_a_limit_and_cannot_be_in_the_past(db):
    invite = invites.create_draft(db, make_user(db))
    week = [invites.parse_slot(f"2026-12-{day:02d}") for day in range(1, 8)]
    assert error_code(invites.set_slots, invite, week, allow_custom=True) == "too_many_slots"
    invites.set_slots(invite, week[:6], allow_custom=True)
    yesterday = invites.SlotInput(TODAY - dt.timedelta(days=1))
    assert error_code(invites.set_slots, invite, [yesterday], allow_custom=True) == "slot_past"
    # Today itself is fine, whatever the hour.
    invites.set_slots(invite, [invites.SlotInput(TODAY, dt.time(0, 5))], allow_custom=True)


def test_options_rules(db):
    place = invites.parse_option("place", " Osteria ", " i pici ", " Via di Città ")
    assert place == invites.OptionInput("place", "Osteria", "i pici", "Via di Città")
    # Only a place has an address.
    assert invites.parse_option("activity", "Cinema", address="Via Roma").address is None
    assert error_code(invites.parse_option, "restaurant", "Osteria") == "option_kind"
    assert error_code(invites.parse_option, "place", "  ") == "option_title"
    assert error_code(invites.parse_option, "place", "x" * 81) == "too_long"

    invite = invites.create_draft(db, make_user(db))
    seven = [invites.parse_option("activity", f"Idea {n}") for n in range(7)]
    assert error_code(invites.set_options, invite, seven, allow_custom=True) == "too_many_options"
    invites.set_options(invite, [seven[2], place, seven[0]], allow_custom=False)
    db.commit()
    # The creator's order is the order.
    assert [o.title for o in invite.options] == ["Idea 2", "Osteria", "Idea 0"]
    assert not invite.allow_custom_option


def test_gender_is_kept_only_for_templates_that_use_it(db):
    invite = invites.create_draft(db, make_user(db))
    gendered, neutral = starter_template(), starter_template(gendered_copy=False)
    invites.set_style(invite, gendered, gag_enabled=False, recipient_gender="m")
    assert (invite.template_slug, invite.gag_enabled, invite.recipient_gender) == ("starter", False, "m")
    invites.set_style(invite, gendered, gag_enabled=True, recipient_gender=None)
    assert invite.recipient_gender is None
    assert error_code(invites.set_style, invite, gendered, gag_enabled=True, recipient_gender="x") == "gender"
    invites.set_style(invite, neutral, gag_enabled=True, recipient_gender="f")
    assert invite.recipient_gender is None


# --- Publishing ---


def test_publishing_makes_it_sent_and_stamps_the_template(db):
    invite = make_invite(db, make_user(db))
    template = starter_template()
    assert invites.publish_problems(invite, template) == []
    invites.publish(invite, template)
    db.commit()
    assert invite.status == "sent" and invite.published_at is not None
    assert invite.template_version == template.version


def test_a_draft_says_what_it_still_needs(db):
    owner = make_user(db)
    bare = invites.create_draft(db, owner)
    assert invites.publish_problems(bare, None) == ["recipient", "sender", "template"]
    assert error_code(invites.publish, bare, None) == "recipient"

    invite = make_invite(db, owner)
    # The template the creator picked is gone, or is not the one handed in.
    assert invites.publish_problems(invite, None) == ["template"]
    assert invites.publish_problems(invite, starter_template(slug="other")) == ["template"]
    # Dates and places are optional: an invite can be the bare question.
    invites.set_slots(invite, [], allow_custom=False)
    invites.set_options(invite, [], allow_custom=False)
    assert invites.publish_problems(invite, starter_template()) == []


def test_a_draft_left_until_its_dates_are_gone_cannot_be_published(db, monkeypatch):
    invite = make_invite(db, make_user(db))
    monkeypatch.setattr(invites, "today_local", lambda: dt.date(2026, 12, 5))
    assert invites.publish_problems(invite, starter_template()) == ["slot_past"]
    assert error_code(invites.publish, invite, starter_template()) == "slot_past"
    assert invite.is_draft


def test_nothing_is_published_on_a_sunday(db, sunday, monkeypatch):
    owner = make_user(db)
    invite = make_invite(db, owner)
    template = starter_template()
    # Not a problem of the draft: the review has nothing to say before the try.
    assert invites.publish_problems(invite, template) == []
    assert error_code(invites.publish, invite, template) == "day_of_rest"
    assert invite.is_draft and invite.published_at is None
    # What the draft lacks comes first: the day is not the answer to that.
    assert error_code(invites.publish, invites.create_draft(db, owner), None) == "recipient"

    monkeypatch.setattr(invites, "today_local", lambda: sunday + dt.timedelta(days=1))
    invites.publish(invite, template)
    assert not invite.is_draft


def test_the_day_of_rest_is_sunday_alone(sunday, monkeypatch):
    assert invites.is_day_of_rest()
    for days in range(1, 7):
        monkeypatch.setattr(invites, "today_local", lambda: sunday + dt.timedelta(days=days))
        assert not invites.is_day_of_rest(), days
    monkeypatch.setattr(invites, "today_local", lambda: sunday + dt.timedelta(days=7))
    assert invites.is_day_of_rest()


def test_a_published_invite_is_frozen(db):
    invite = make_invite(db, make_user(db), published=True)
    template = starter_template()
    frozen = [
        (invites.set_who, dict(recipient_name="Sara", sender_name="Ale", message="")),
        (invites.set_slots, dict(slots=[], allow_custom=True)),
        (invites.set_options, dict(options=[], allow_custom=True)),
        (invites.set_style, dict(template=template, gag_enabled=False, recipient_gender=None)),
        (invites.publish, dict(template=template)),
    ]
    for call, kwargs in frozen:
        assert error_code(call, invite, **kwargs) == "frozen", call.__name__
    db.commit()
    assert invite.recipient_name == "Giulia" and len(invite.slots) == 2
    # Archiving is not a change to the invite.
    invites.set_archived(invite, True)


def test_duplicating_gives_a_fresh_draft(db, monkeypatch):
    owner = make_user(db)
    original = make_invite(db, owner, answer="yes")
    original.no_attempts = 3
    # The first of the two dates has gone by since.
    monkeypatch.setattr(invites, "today_local", lambda: dt.date(2026, 12, 5))
    copy = invites.duplicate(db, original)
    db.commit()

    assert copy.id != original.id and copy.token != original.token
    assert copy.owner_id == owner.id and copy.status == "draft"
    assert copy.response is None and copy.no_attempts == 0 and copy.first_opened_at is None
    assert (copy.recipient_name, copy.sender_name, copy.message, copy.recipient_gender) == (
        "Giulia", "Ale", "Ho una domanda per te.", "f",
    )
    assert copy.template_slug == "starter" and copy.template_version is None
    assert [(s.date, s.position) for s in copy.slots] == [(dt.date(2026, 12, 5), 0)]
    assert [o.title for o in copy.options] == [o.title for o in original.options]
    # The original is untouched, and the copy has rows of its own.
    assert original.status == "yes" and len(original.slots) == 2
    assert {o.id for o in copy.options}.isdisjoint({o.id for o in original.options})
    invites.set_who(copy, recipient_name="Sara", sender_name="Ale", message="")


# --- What a template receives ---


def test_invite_data_is_the_readme_example(db):
    """The spec's example goes into the model and comes back out unchanged: the
    document templates are written against and the code cannot drift apart."""
    example = readme_example("Invite data")
    invite = invites.create_draft(
        db,
        make_user(db),
        recipient_name=example["recipient"],
        sender_name=example["sender"],
        message=example["message"],
    )
    invites.set_slots(
        invite,
        [invites.parse_slot(s["date"], s["time"] or "", s["label"] or "") for s in example["slots"]],
        allow_custom=example["allow_custom_slot"],
    )
    invites.set_options(
        invite,
        [
            invites.parse_option(o["kind"], o["title"], o["note"] or "", o["address"] or "")
            for o in example["options"]
        ],
        allow_custom=example["allow_custom_option"],
    )
    template = starter_template(no_gag_limit=example["no_gag"]["limit"])
    invites.set_style(
        invite,
        template,
        gag_enabled=example["no_gag"]["enabled"],
        recipient_gender=example["recipient_gender"],
    )
    db.commit()
    assert contract.invite_data(invite, template) == example


def test_invite_data_gag_and_gender_come_from_template_and_creator(db):
    invite = make_invite(db, make_user(db))
    assert contract.invite_data(invite, starter_template())["no_gag"] == {"enabled": True, "limit": 4}
    # A template without a gag, or a creator asking sincerely.
    plain = contract.invite_data(invite, starter_template(no_gag_limit=0))
    assert plain["no_gag"] == {"enabled": False, "limit": 0}
    invite.gag_enabled = False
    assert contract.invite_data(invite, starter_template())["no_gag"] == {"enabled": False, "limit": 4}
    # A gender stored for another template never reaches one that does not ask for it.
    assert contract.invite_data(invite, starter_template())["recipient_gender"] == "f"
    assert contract.invite_data(invite, starter_template(gendered_copy=False))["recipient_gender"] is None


def test_invite_data_carries_the_stored_answer_in_the_answer_shape(db):
    invite = make_invite(db, make_user(db), answer="yes")
    invite.response.note = "ok, ma offri tu"
    invite.no_attempts = 4
    db.commit()
    previous = contract.invite_data(invite, starter_template())["previous_answer"]
    assert previous == {
        "answer": "yes",
        "slot_id": f"s{invite.slots[0].id}",
        "custom_slot": None,
        "option_id": f"o{invite.options[0].id}",
        "custom_option": None,
        "note": "ok, ma offri tu",
        "no_attempts": 4,
        "pending": False,
    }
    # What the template sent, plus whether it still waits for the creator.
    assert previous.keys() == readme_example("Answer").keys() | {"pending"}
