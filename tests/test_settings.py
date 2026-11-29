"""Impostazioni: a short index plus one page per topic, admin pages for admins only."""

from conftest import login, make_code, make_user

ACCOUNT_PAGES = ("/settings/password", "/settings/delete")
ADMIN_PAGES = ("/settings/admin/codes", "/settings/admin/users")


def test_index_links_every_page(client, db):
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    page = client.get("/settings").text
    for href in ACCOUNT_PAGES + ("/privacy",):
        assert f'href="{href}"' in page, href
    assert 'action="/logout"' in page
    # No admin group for everyone else.
    for href in ADMIN_PAGES:
        assert href not in page


def test_admin_index_shows_summaries(client, db):
    admin = make_user(db, username="admin", password="testpass123", is_admin=True)
    member = make_user(db, username="bob")
    make_code(db, creator=admin)
    make_code(db, creator=admin, used_by=member.id)  # used: not counted as active
    login(client, "admin", "testpass123")
    page = client.get("/settings").text
    for href in ADMIN_PAGES:
        assert f'href="{href}"' in page, href
    assert "1 attivo" in page
    assert "2 registrati" in page


def test_settings_pages_require_login(client):
    for path in ACCOUNT_PAGES + ADMIN_PAGES:
        resp = client.get(path, follow_redirects=False)
        assert resp.headers["location"] == "/login", path


def test_admin_pages_are_admin_only(client, db):
    make_user(db, username="bob", password="testpass123")
    login(client, "bob", "testpass123")
    for path in ACCOUNT_PAGES:
        assert client.get(path).status_code == 200, path
    for path in ADMIN_PAGES:
        assert client.get(path).status_code == 403, path


def test_subpages_keep_the_settings_tab_active(client, db):
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    page = client.get("/settings/password").text
    assert 'aria-label="Indietro"' in page
    # The tab bar marks Impostazioni, with its pill, on every settings page.
    tab = page[page.index('href="/settings" class="flex flex-col'):][:300]
    assert 'aria-current="page"' in tab and "bg-blush" in tab


def test_errors_come_from_codes_only(client, db):
    make_user(db, username="admin", password="testpass123", is_admin=True)
    login(client, "admin", "testpass123")
    assert "Password errata" in client.get("/settings/admin/users?e=password").text
    page = client.get("/settings/admin/users?e=<b>made up</b>").text
    assert "made up" not in page


def test_admin_actions_ask_password_in_the_popup(client, db):
    make_user(db, username="admin", password="testpass123", is_admin=True)
    make_user(db, username="bob")
    login(client, "admin", "testpass123")
    page = client.get("/settings/admin/users").text
    assert 'id="confirm-dialog"' in page
    assert page.count('type="submit" data-confirm-password') == 2  # Link reset and Elimina for bob


def test_codes_page_lists_and_generates(client, db):
    make_user(db, username="admin", password="testpass123", is_admin=True)
    login(client, "admin", "testpass123")
    assert "Nessun codice" in client.get("/settings/admin/codes").text
    resp = client.post("/admin/codes/generate", follow_redirects=False)
    assert resp.headers["location"] == "/settings/admin/codes"
    page = client.get("/settings/admin/codes").text
    assert "/signup?code=" in page and "Revoca" in page


def test_signup_link_prefills_the_code(client):
    page = client.get("/signup?code=bright-forest-42").text
    assert 'value="bright-forest-42"' in page


def test_home_shows_the_empty_state(client, db):
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    assert "Ancora nessun invito" in client.get("/").text
