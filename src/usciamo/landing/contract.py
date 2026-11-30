"""The runtime contract with templates, as far as it is built: the invite data
a template receives from the SDK. The shape is the one templates/README.md
documents ("Invite data"), and a test holds the two together.

Next to it travels what only the SDK reads: where the invite's song is. The
SDK plays it and draws its player, so a template never needs the addresses.
"""

from __future__ import annotations

from usciamo.database.models import Invite
from usciamo.landing.registry import TemplateInfo

LOCALE = "it-IT"


def _plays(invite: Invite, template: TemplateInfo) -> bool:
    """The invite has a song and its template a player for it."""
    return template.song and invite.has_song


def invite_data(invite: Invite, template: TemplateInfo) -> dict:
    """The invite as its template sees it. Ids are opaque strings to templates;
    they stay valid because a published invite is frozen."""
    response = invite.response
    return {
        "recipient": invite.recipient_name,
        "recipient_gender": invite.recipient_gender if template.gendered_copy else None,
        "sender": invite.sender_name,
        "message": invite.message,
        "slots": [
            {
                "id": f"s{slot.id}",
                "date": slot.date.isoformat(),
                "time": slot.time.strftime("%H:%M") if slot.time else None,
                "label": slot.label,
            }
            for slot in invite.slots
        ],
        "options": [
            {
                "id": f"o{option.id}",
                "kind": option.kind,
                "title": option.title,
                "note": option.note,
                "address": option.address,
            }
            for option in invite.options
        ],
        "allow_custom_slot": invite.allow_custom_slot,
        "allow_custom_option": invite.allow_custom_option,
        # The limit is the template's; the creator can only switch the gag off.
        "no_gag": {
            "enabled": invite.gag_enabled and template.no_gag_limit > 0,
            "limit": template.no_gag_limit,
        },
        "locale": LOCALE,
        "song": {"title": invite.song_title, "artist": invite.song_artist} if _plays(invite, template) else None,
        "previous_answer": None
        if response is None
        else {
            "answer": response.answer,
            "slot_id": f"s{response.slot_id}" if response.slot_id else None,
            "custom_slot": response.custom_slot,
            "option_id": f"o{response.option_id}" if response.option_id else None,
            "custom_option": response.custom_option,
            "note": response.note,
            "no_attempts": invite.no_attempts,
            # A proposal the creator has not agreed to yet: nothing is settled.
            "pending": response.pending,
        },
    }


def player_data(invite: Invite, template: TemplateInfo) -> dict | None:
    """For the SDK alone: where the invite's song is, the clip to play and the
    page to link, or None when there is nothing to play."""
    if not _plays(invite, template):
        return None
    return {"preview_url": invite.song_preview_url, "store_url": invite.song_store_url}
