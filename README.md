# usciamo?

Personal, invite-only web app for playful date invitations. A creator builds an
invite (who it is for, a few dates and times, some places or things to do, a
template from jokey to formal), sends the link by hand, and the recipient opens
a little interactive page to answer: yes, no, or maybe, picking when and where.

Built with FastAPI, Jinja2, Tailwind and SQLite, deployed with docker compose
behind a shared Traefik edge. Sibling of
[lesgoski](https://github.com/tommasoguidi/lesgoski) and poghiamo, whose
architecture it mirrors.

**Status:** early. Accounts, settings, admin pages, backups and the template
registry work; the invite wizard and the recipient's page are next.

## Development

```bash
uv sync                                   # create .venv and install deps
cp .env.example .env                      # then edit: SECRET_KEY, admin creds,
                                          # and SESSION_HTTPS_ONLY=false for http dev
uv run usciamo-web                        # http://127.0.0.1:8000, auto-reload
npm install && npm run watch:css          # optional: real Tailwind instead of the CDN fallback
uv run pytest                             # tests
```

## Invite templates

Each template is a self-contained static bundle in its own folder under
[`templates/`](templates/README.md), isolated from the app and from the other
templates. The README there is the spec: manifest, file rules, runtime contract
and content rules. To start a new one:

```bash
uv run usciamo-admin templates new my-template
uv run usciamo-admin templates validate templates/my-template
```

Contributions are welcome as pull requests that add one folder.

## Deployment

GitHub is the source of truth; the server holds a clone. TLS, HTTP→HTTPS
redirect, security headers and auth rate limiting are handled by the shared
Traefik edge via the labels in `docker-compose.yml`.

1. `cp .env.example .env` in the clone, then set a generated `SECRET_KEY`,
   `ADMIN_USERNAME`/`ADMIN_PASSWORD`, `WEBAPP_URL=https://<domain>`,
   `APP_DOMAIN=<domain>`, and keep `SESSION_HTTPS_ONLY=true`.
2. `docker compose up -d --build`, then verify locally:
   `curl -s http://127.0.0.1:8002/login`.

Updates: commit + push locally, `git pull` on the server,
`docker compose up -d --build`.

Forgotten passwords: there is no email, so an admin creates a reset link from
Impostazioni › Utenti and sends it by hand (valid 72 hours, shown once). A
locked-out admin gets one on the server:
`docker compose exec web usciamo-admin reset-link <username>`.

Nightly gzip'd SQLite backups land in the `backup-data` volume with two weeks
of retention. They live on the same disk as the database: copy them elsewhere
if the data ever becomes hard to rebuild.

## License

MIT, see [LICENSE](LICENSE). Templates carry their own (open) license in their
manifest, and credit every third-party asset they bundle.
