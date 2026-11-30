"""A template's dev server: `usciamo-admin templates dev <template>`.

It serves one template folder at the same addresses the app uses, with sample
invite data in place of a real invite and no database. The SDK runs as it does
live, in "dev" mode: what the page reports is checked by the same rules and
printed here, and an accepted answer is remembered until the server stops, so
a reload shows how the template greets someone who already answered. A yes that
proposes its own date or place stays pending, as it would until the creator
agrees: opening /accept plays that part.

The sample is the file given with `--sample`, or `sample.json` in the
template's folder when there is one (the "Invite data" shape of
templates/README.md), otherwise the spec's own example.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse, RedirectResponse, Response

from usciamo.landing import registry, routes
from usciamo.landing.registry import TemplateInfo
from usciamo.services import invites
from usciamo.services.invites import InviteError

# The token the dev server answers to: the template opens at ...#dev.
TOKEN = "dev"

# The example of templates/README.md ("Invite data"); a test keeps them equal.
SAMPLE = {
    "recipient": "Giulia",
    "recipient_gender": "f",
    "sender": "Ale",
    "message": "Ho una domanda per te.",
    "slots": [
        {"id": "s1", "date": "2026-12-04", "time": "20:30", "label": "cena"},
        {"id": "s2", "date": "2026-12-05", "time": None, "label": "aperitivo"},
    ],
    "options": [
        {
            "id": "o1",
            "kind": "place",
            "title": "Aperitivo in Piazza del Campo",
            "note": "il bar con i tavolini al sole",
            "address": "Piazza del Campo, Siena",
        },
        {"id": "o2", "kind": "activity", "title": "Gelato e passeggiata", "note": None, "address": None},
    ],
    "allow_custom_slot": True,
    "allow_custom_option": True,
    "no_gag": {"enabled": True, "limit": 5},
    "locale": "it-IT",
    "song": None,
    "previous_answer": None,
}

# The example of templates/README.md ("Song"), for templates that have a place
# for the player, and the real clip the SDK plays for it.
SAMPLE_SONG = {"title": "Nel blu dipinto di blu (Volare)", "artist": "Domenico Modugno"}
SAMPLE_PLAYER = {
    "preview_url": (
        "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4/78/d3/81/"
        "78d381bb-af05-4fb6-72b2-2ceb5df2b152/mzaf_4003358858270177185.plus.aac.p.m4a"
    ),
    "store_url": "https://music.apple.com/it/album/nel-blu-dipinto-di-blu-volare/41663230?i=41663237",
}


class SampleError(ValueError):
    """A sample.json the dev server cannot use; the message says why."""


def _follow_manifest(sample: dict, template: TemplateInfo) -> dict:
    """What the manifest decides in real data, it decides in a sample too: the
    gag's limit (the sample can only switch the gag off, as a creator does),
    and whether a gender and a song reach the template at all."""
    gag = sample.get("no_gag")
    switched_on = gag.get("enabled", True) is not False if isinstance(gag, dict) else True
    sample["no_gag"] = {"enabled": switched_on and template.no_gag_limit > 0, "limit": template.no_gag_limit}
    if not template.gendered_copy:
        sample["recipient_gender"] = None
    if not template.song:
        sample["song"] = None
    return sample


def load_sample(folder: Path, template: TemplateInfo, path: Path | None = None) -> dict:
    """The invite data the template will receive: the file at `path`, the
    folder's own sample, or the built-in one with a song added. Whichever it
    is, it follows the manifest as real data does."""
    if path is not None and not path.is_file():
        raise SampleError(f"{path}: no such file")
    path = path or folder / registry.SAMPLE
    if path.is_file():
        try:
            sample = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise SampleError(f"{path.name}: not valid JSON ({e})") from None
        missing = sorted(SAMPLE.keys() - sample.keys()) if isinstance(sample, dict) else ["everything"]
        if missing:
            raise SampleError(f"{path.name}: missing {', '.join(missing)} (see templates/README.md, Invite data)")
        return _follow_manifest(sample, template)
    sample = json.loads(json.dumps(SAMPLE))
    sample["song"] = dict(SAMPLE_SONG)
    return _follow_manifest(sample, template)


def _stand_in(sample: dict) -> SimpleNamespace:
    """What `check_answer` needs of an invite, built from the sample."""

    def rows(items: list, prefix: str) -> list:
        for item in items:
            if not str(item.get("id", "")).startswith(prefix):
                raise SampleError(f'sample: ids look like "{prefix}1" (found {item.get("id")!r})')
        return [SimpleNamespace(id=item["id"][len(prefix):]) for item in items]

    return SimpleNamespace(
        slots=rows(sample["slots"], "s"),
        options=rows(sample["options"], "o"),
        allow_custom_slot=bool(sample["allow_custom_slot"]),
        allow_custom_option=bool(sample["allow_custom_option"]),
    )


def create_app(folder: Path, sample_path: Path | None = None) -> FastAPI:
    template = registry.load(folder, files=False)
    sample = load_sample(folder, template, sample_path)
    invite = _stand_in(sample)
    # Whatever song the sample names, the clip played is the built-in one.
    player = dict(SAMPLE_PLAYER) if template.song and sample["song"] else None
    state = {"answer": sample["previous_answer"]}
    app = FastAPI(title=f"usciamo template dev: {template.slug}")
    start = f"/t/{template.slug}/dev/{registry.ENTRY}#{TOKEN}"

    def say(text: str) -> None:
        print(f"[{template.slug}] {text}", flush=True)

    @app.get("/")
    def open_template():
        return RedirectResponse(start)

    @app.get("/accept")
    def accept_proposal():
        """Plays the creator agreeing to a pending proposal, then reopens the template."""
        if state["answer"] and state["answer"].get("pending"):
            state["answer"]["pending"] = False
            say("proposal accepted")
        return RedirectResponse(start)

    @app.get("/t/{slug}/{revision}/{path:path}")
    def template_file(slug: str, revision: str, path: str):
        # Never cached: the next reload must show the file as it is now.
        return routes.bundle_file(folder, path, "no-store")

    app.get("/sdk/v1/usciamo.js")(routes.sdk)

    @app.get(f"/i/{TOKEN}/data")
    def data():
        return JSONResponse(
            {"mode": "dev", "invite": {**sample, "previous_answer": state["answer"]}, "player": player, "panel": None},
            headers={"Cache-Control": "no-store"},
        )

    @app.post(f"/i/{TOKEN}/seen")
    def seen():
        say("seen")
        return Response(status_code=204)

    @app.post(f"/i/{TOKEN}/dodge")
    def dodge(body: object = Depends(routes.json_body)):
        if isinstance(body, Response):
            return body
        say(f"dodge {json.dumps(body, ensure_ascii=False)}")
        return Response(status_code=204)

    @app.post(f"/i/{TOKEN}/answer")
    def answer(body: object = Depends(routes.json_body)):
        if isinstance(body, Response):
            say("answer refused: shape (not JSON, or too large)")
            return body
        try:
            checked = invites.check_answer(invite, template, body)
        except InviteError as e:
            say(f"answer refused: {e.code}  {json.dumps(body, ensure_ascii=False)}")
            return JSONResponse({"error": e.code}, status_code=422)
        say(f"answer accepted  {json.dumps(body, ensure_ascii=False)}")
        pending = checked.answer == "yes" and bool(checked.custom_slot or checked.custom_option)
        if pending:
            say("it proposes its own date or place: pending until you open /accept")
        state["answer"] = {
            "answer": checked.answer,
            "slot_id": f"s{checked.slot_id}" if checked.slot_id else None,
            "custom_slot": checked.custom_slot,
            "option_id": f"o{checked.option_id}" if checked.option_id else None,
            "custom_option": checked.custom_option,
            "note": checked.note,
            "no_attempts": checked.no_attempts or 0,
            "pending": pending,
        }
        return Response(status_code=204)

    return app


def _lan_address() -> str | None:
    """This machine's address on the local network, to type on a phone."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # No packet leaves: connecting a UDP socket only picks the route.
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return None


def run(folder: Path, port: int, host: str = "127.0.0.1", sample: Path | None = None) -> int:
    """Check the template, say what is wrong with it, and serve it anyway when
    its manifest can be read: a bundle under work is rarely valid all the time.
    A host other than this machine's own (0.0.0.0 for every interface) lets a
    phone on the same network open it."""
    import uvicorn

    problems = registry.validate(folder)
    try:
        app = create_app(folder, sample)
    except (registry.TemplateError, SampleError) as e:
        for problem in e.args[0] if isinstance(e, registry.TemplateError) else [str(e)]:
            print(f"     {problem}")
        print("The manifest and the sample must be right before the template can be served.")
        return 1
    for problem in problems:
        print(f"WARN {problem}")
    shown = (_lan_address() or host) if host in ("0.0.0.0", "::") else host
    print(f"Serving {folder} at http://{shown}:{port}/  (Ctrl+C to stop)")
    if shown != host:
        print("Open that address from any device on this network.")
    print("What the page reports is printed here; an accepted answer lasts until you stop.", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0
