"""The recipient's side, read path: the bare shell behind an invite's link, the
data the SDK fetches, who may see what, and how a template's files are served."""

import base64
import hashlib
import logging
import re
import shutil

import pytest
from conftest import login, make_invite, make_user, starter_template

from usciamo.config import TEMPLATES_DIR
from usciamo.database.models import Invite
from usciamo.landing import catalog, contract, registry, routes
from usciamo.services import invites
from usciamo.webapp.app import _RedactSecrets

pytestmark = pytest.mark.usefixtures("today")

STARTER = starter_template()


def as_user(client, db, username):
    """Log in as a freshly made creator, on this client."""
    user = make_user(db, username=username, password="testpass123")
    login(client, username, "testpass123")
    return user


# --- The shell ---


def test_the_link_answers_with_a_bare_shell_that_hands_over_to_the_template(client, db):
    invite = make_invite(db, make_user(db), published=True)
    resp = client.get(f"/i/{invite.token}")
    assert resp.status_code == 200
    page = resp.text
    assert f'data-go="/t/starter/{STARTER.revision}/index.html#{invite.token}"' in page
    # Nothing a chat app could turn into a preview of the invite.
    assert "<title></title>" in page and '<link rel="icon" href="data:,">' in page
    for spoiler in ("Giulia", "Ale", "og:", "twitter:", "description", "<img", "uscire"):
        assert spoiler not in page, spoiler
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["referrer-policy"] == "no-referrer"
    # Opening the link leaves no cookie: the key of the device comes with
    # what the page reports (test_one_device.py).
    assert "set-cookie" not in resp.headers


def test_the_shells_policy_allows_exactly_its_own_script(client, db):
    invite = make_invite(db, make_user(db), published=True)
    resp = client.get(f"/i/{invite.token}")
    script = re.search(r"<script>(.*?)</script>", resp.text, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = resp.headers["content-security-policy"]
    assert f"script-src 'sha256-{digest}'" in policy and "default-src 'none'" in policy
    # The empty icon is an image to the browser: without this it is blocked and logged.
    assert "img-src data:" in policy
    # The script only reads the address the server wrote next to it.
    assert script == "location.replace(document.body.dataset.go)"


def test_fetching_the_link_never_marks_it_seen(client, db):
    invite = make_invite(db, make_user(db), published=True)
    client.get(f"/i/{invite.token}")
    client.get(f"/i/{invite.token}/data")
    db.expire_all()
    assert db.get(Invite, invite.id).status == "sent"


# --- Who may see what ---


def test_a_link_with_nothing_behind_it_looks_the_same_whatever_the_reason(client, db):
    owner = make_user(db)
    draft = make_invite(db, owner)
    deleted = make_invite(db, owner, published=True)
    gone = deleted.token
    db.delete(deleted)
    db.commit()
    as_user(client, db, "bob")  # another creator is a stranger too

    pages = [client.get(f"/i/{token}") for token in (draft.token, gone, "A" * 22, "no")]
    assert {p.status_code for p in pages} == {404}
    assert len({p.text for p in pages}) == 1
    assert "non esiste" in pages[0].text and "<title></title>" in pages[0].text
    for token in (draft.token, gone):
        data = client.get(f"/i/{token}/data")
        assert data.status_code == 404 and data.json() == {"error": "not_found"}


def test_a_draft_answers_to_its_owner_as_a_preview(client, db):
    owner = as_user(client, db, "alice")
    draft = make_invite(db, owner)
    assert f"#{draft.token}" in client.get(f"/i/{draft.token}").text
    assert client.get(f"/i/{draft.token}/data").json()["mode"] == "preview"


def test_a_preview_knows_the_way_back_to_the_panel(client, db):
    # Opened from the app on a Home Screen it has no browser around it: the
    # SDK's "Chiudi" needs somewhere to go. Only the creator is told.
    owner = as_user(client, db, "alice")
    draft, sent = make_invite(db, owner), make_invite(db, owner, published=True)
    for invite in (draft, sent):
        assert client.get(f"/i/{invite.token}/data").json()["panel"] == f"/invites/{invite.id}"
    # A draft's own address leads on to its review.
    assert client.get(f"/invites/{draft.id}", follow_redirects=False).headers["location"] == f"/invites/{draft.id}/review"
    client.post("/logout")
    assert client.get(f"/i/{sent.token}/data").json()["panel"] is None
    sdk = client.get("/sdk/v1/usciamo.js").text
    assert '"Chiudi"' in sdk and "data.panel" in sdk


def test_a_notice_gives_a_logged_in_creator_a_way_out(client, db):
    gone = "A" * 22
    anonymous = client.get(f"/i/{gone}")
    assert anonymous.status_code == 404 and "<a " not in anonymous.text
    as_user(client, db, "alice")
    mine = client.get(f"/i/{gone}")
    assert mine.status_code == 404 and '<a href="/"' in mine.text and "Torna a usciamo" in mine.text
    # Still under the notices' policy, which loads nothing.
    assert mine.headers["content-security-policy"] == anonymous.headers["content-security-policy"]


def test_a_page_of_the_panel_that_is_not_there_is_still_a_page(client, db):
    as_user(client, db, "alice")
    for path in ("/invites/999", "/nessuna-pagina"):
        page = client.get(path, headers={"accept": "text/html,application/xhtml+xml"})
        assert page.status_code == 404 and "Torna agli inviti" in page.text and 'href="/"' in page.text, path
    # What a script asks for, and what is not a page, keeps the plain answer.
    assert client.get("/invites/999", headers={"accept": "application/json"}).json() == {"detail": "Not Found"}
    assert client.post("/invites/999/delete", headers={"accept": "text/html"}).json() == {"detail": "Not Found"}
    assert "Torna agli inviti" not in client.get("/static/nothing.png", headers={"accept": "text/html"}).text
    assert "Torna agli inviti" not in client.get("/t/nothing/1/index.html", headers={"accept": "text/html"}).text


def test_a_draft_with_no_style_sends_its_owner_back_to_the_review(client, db):
    owner = as_user(client, db, "alice")
    draft = invites.create_draft(db, owner, recipient_name="Sara")
    db.commit()
    resp = client.get(f"/i/{draft.token}", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == f"/invites/{draft.id}/review"


def test_the_mode_is_preview_for_the_owner_and_live_for_everyone_else(client, db):
    owner = make_user(db, username="alice", password="testpass123")
    invite = make_invite(db, owner, published=True)
    assert client.get(f"/i/{invite.token}/data").json()["mode"] == "live"
    login(client, "alice", "testpass123")
    assert client.get(f"/i/{invite.token}/data").json()["mode"] == "preview"
    client.post("/logout")
    as_user(client, db, "bob")
    assert client.get(f"/i/{invite.token}/data").json()["mode"] == "live"


# --- The data ---


def test_the_data_is_the_contracts_invite_data(client, db):
    invite = make_invite(db, make_user(db), answer="yes")
    resp = client.get(f"/i/{invite.token}/data")
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    # "player" and "panel" are for the SDK alone: where the song is (this
    # invite has none), and where a creator's preview goes back to.
    assert body == {"mode": "live", "invite": contract.invite_data(invite, STARTER), "player": None, "panel": None}
    assert body["invite"]["recipient"] == "Giulia" and body["invite"]["song"] is None
    assert body["invite"]["previous_answer"]["answer"] == "yes"


def test_an_invite_keeps_working_when_its_template_is_no_longer_offered(client, db, monkeypatch):
    # Production after phase 3: the starter goes back to being hidden.
    invite = make_invite(db, make_user(db), published=True)
    monkeypatch.setattr(catalog, "OFFER_HIDDEN_TEMPLATES", False)
    assert catalog.get("starter") is None and catalog.resolve("starter") is not None
    assert client.get(f"/i/{invite.token}").status_code == 200
    assert client.get(f"/i/{invite.token}/data").status_code == 200


def test_a_template_gone_from_disk_is_an_outage_not_a_missing_invite(client, db, caplog):
    invite = make_invite(db, make_user(db), published=True)
    invite.template_slug = "scomparso"
    db.commit()
    with caplog.at_level(logging.ERROR):
        resp = client.get(f"/i/{invite.token}")
    assert resp.status_code == 503 and "non è disponibile" in resp.text
    # The log names the invite, never its token.
    assert f"Invite {invite.id}" in caplog.text and invite.token not in caplog.text
    assert client.get(f"/i/{invite.token}/data").status_code == 404


# --- Template files and the SDK ---


def test_a_templates_document_is_static_cached_for_good_and_under_the_policy(client):
    resp = client.get(f"/t/starter/{STARTER.revision}/index.html")
    assert resp.status_code == 200
    assert resp.text == (TEMPLATES_DIR / "_starter" / "index.html").read_text(encoding="utf-8")
    assert resp.headers["content-type"] == "text/html; charset=utf-8"
    assert resp.headers["cache-control"] == "public, max-age=31536000, immutable"
    policy = resp.headers["content-security-policy"]
    for directive in (
        "default-src 'none'", "script-src 'self'", "connect-src 'self'", "form-action 'none'",
        "media-src https://audio-ssl.itunes.apple.com", "frame-ancestors 'self'",
    ):
        assert directive in policy, directive
    assert "unsafe-inline" not in policy.split("script-src")[1].split(";")[0]


def test_bundle_files_are_served_with_their_types(client):
    script = client.get(f"/t/starter/{STARTER.revision}/main.js")
    assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
    assert script.headers["x-content-type-options"] == "nosniff"
    style = client.get(f"/t/starter/{STARTER.revision}/style.css")
    assert style.headers["content-type"].startswith("text/css")
    assert "content-security-policy" not in style.headers


def test_an_old_revisions_address_still_answers_but_is_not_cached_for_good(client):
    resp = client.get("/t/starter/000000000000/style.css")
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    "path",
    [
        "template.toml",  # the manifest is not part of what a browser needs
        "missing.css",
        "%2e%2e/%2e%2e/pyproject.toml",
        "%2e%2e/README.md",
        "..%2f..%2fpyproject.toml",
        "",
    ],
)
def test_nothing_but_the_bundles_web_files_is_served(client, path):
    assert client.get(f"/t/starter/{STARTER.revision}/{path}").status_code == 404
    assert client.get(f"/t/nessuno/{STARTER.revision}/index.html").status_code == 404


def test_the_sdk_is_served_and_revalidated(client):
    resp = client.get("/sdk/v1/usciamo.js")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/javascript")
    assert resp.headers["cache-control"] == "no-cache"
    assert "window.usciamo = { ready, track, answer }" in resp.text
    # The starter loads it from this address.
    assert '<script src="/sdk/v1/usciamo.js"></script>' in (TEMPLATES_DIR / "_starter" / "index.html").read_text()


def test_a_bundles_revision_follows_its_content(tmp_path):
    folder = tmp_path / "sample"
    shutil.copytree(TEMPLATES_DIR / "_starter", folder)
    manifest = folder / registry.MANIFEST
    manifest.write_text(manifest.read_text().replace('slug = "starter"', 'slug = "sample"'))
    first = registry.load(folder).revision
    assert re.fullmatch(r"[0-9a-f]{12}", first) and registry.load(folder).revision == first
    with open(folder / "style.css", "a") as css:
        css.write("\n/* changed */\n")
    assert registry.load(folder).revision != first


# --- Secrets in addresses ---


@pytest.mark.parametrize(
    "path, logged",
    [
        ("/i/U-Ad789my4uYXX7g6Td9EA", "/i/[redacted]"),
        ("/i/U-Ad789my4uYXX7g6Td9EA/data", "/i/[redacted]/data"),
        ("/i/U-Ad789my4uYXX7g6Td9EA/answer", "/i/[redacted]/answer"),
        ("/invites/3/review", "/invites/3/review"),
    ],
)
def test_access_log_redacts_invite_tokens(path, logged):
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", path, "1.1", 200), None,
    )
    _RedactSecrets().filter(record)
    assert f'"GET {logged} HTTP/1.1"' in record.getMessage()
    assert "U-Ad789my4uYXX7g6Td9EA" not in record.getMessage()


# --- The way in from the panel ---


def test_the_panel_links_to_the_preview(client, db):
    owner = as_user(client, db, "alice")
    draft = make_invite(db, owner)
    sent = make_invite(db, owner, recipient_name="Sara", published=True)
    bare = invites.create_draft(db, owner, recipient_name="Bea")
    db.commit()

    def previews(page: str, invite) -> bool:
        """Whether the page links the invite's preview, in the window the panel
        is in: a new tab would be a second window of the app on a Home Screen,
        with no way back from it."""
        link = re.search(rf'<a href="/i/{invite.token}"[^>]*>', page)
        assert link is None or "target=" not in link.group(), link.group()
        return link is not None

    assert previews(client.get(f"/invites/{draft.id}/review").text, draft)
    assert previews(client.get(f"/invites/{sent.id}").text, sent)
    # A draft with no style has nothing to preview.
    assert "Anteprima" not in client.get(f"/invites/{bare.id}/review").text
    home = client.get("/").text
    assert previews(home, sent) and not previews(home, draft)


def test_the_routes_module_serves_only_known_file_types():
    # Every type the validator lets into a bundle is either served or kept on disk on purpose.
    kept_on_disk = {".toml", ".md", ".txt"}
    assert set(routes.MEDIA_TYPES) == registry.ALLOWED_SUFFIXES - kept_on_disk
