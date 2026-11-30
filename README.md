# usciamo?

"Usciamo?" is Italian for "shall we go out?". This is a small self-hosted web
app for asking exactly that, with a bit of theatre: you build a date invitation,
send the link yourself, and the other person answers on a playful interactive
page.

<p align="center">
  <img src="templates/bigliettino/preview.webp" width="250" alt="Bigliettino: a note on squared paper that asks 'Ti va di uscire con me?', with boxes to tick for sì and no, and a crossed-out forse">
  <img src="templates/pookie/preview.webp" width="250" alt="Pookie: a smiling pink heart above 'Giulia, vuoi uscire con me?', a pink Sì button and a white No">
  <img src="templates/elegante/preview.webp" width="250" alt="Elegante: a cream envelope closed with a wax seal, 'Riservato a Giulia' in script above it">
</p>

<!-- TODO(media): a hero GIF of a recipient answering an invite, and a
     screenshot of the creator's panel. Suggested location: docs/media/. -->

**Status: early, and usable.** An invite can be built, sent and answered end to
end, with three templates to choose from (above: Bigliettino, Pookie,
Elegante), and the creator's list follows it. [Features](#features) lists what
is there and what is coming.

## How it works

For the person you invite:

1. **A link arrives**, in whatever chat the two of you already use. It shows no
   preview there: nothing gives the question away before they open it.
2. **It opens a little interactive page.** No account, no app to install.
   Depending on the template the page is a note passed in class, a pleading
   meme or a formal card, and the No button may run away a few times before it
   gives in.
3. **They answer**: yes, no, or maybe where the template offers it. With a yes
   they pick one of the proposed dates and one of the places or activities, or
   suggest their own, and can leave a couple of lines.

For you, the creator: a short wizard (who it is for, a few concrete dates and
times, some places or things to do, an opening line, a template that sets the
tone), then a link to send by hand. Your panel shows whether the invite has
been opened, the answer, the chosen date and place, and how many times the No
was dodged.

All of this works today; the next section lists it piece by piece, with what
is still to come.

## Features

Working today:

- [x] Creator accounts with closed signup: a new creator needs a single-use
      signup code from an admin. No email anywhere.
- [x] Login, "log out everywhere", password change, admin-issued password reset
      links.
- [x] Admin pages for signup codes and users, self-serve account deletion.
- [x] Nightly SQLite backups with retention.
- [x] Template toolchain: registry, validator, a starter to copy, a dev server
      with sample data, all behind the `usciamo-admin templates` CLI.
- [x] A privacy page in plain language.
- [x] Invite wizard, saved step by step as a draft: who, when (a calendar to
      tap, with a time or a named moment such as "aperitivo"), where or what,
      style. Publishing gives the link, with copy and share.
- [x] Invite list with its statuses (draft, sent, seen, answered) and views,
      the invite's page with the answer, duplicate, archive and delete. When
      the recipient proposes another date or place, the invite waits for the
      creator to agree.
- [x] The recipient's page: the link opens the chosen template, and "seen",
      the dodges of the No and the answer reach the creator's list. In a chat
      the link shows no preview, so nothing spoils the question. The creator
      can preview an invite, also before publishing, without anything being
      recorded.
- [x] Three templates: Bigliettino (the note passed in class, with a "no" box
      that runs from the pen), Pookie (a little heart that pleads while the
      Yes grows) and Elegante (a formal card in its envelope, answered with
      pleasure, maybe or regretfully no, and no gag).
- [x] A song for the invite: a 30-second preview from Apple Music, found by
      search in the wizard (the creator can listen before choosing) and
      played on the recipient's page at their first tap, with a button to
      keep it silent.
- [x] Notifications for the creator each time the invite is opened and when
      the answer arrives (Web Push, switched on device by device), and a panel
      that can be kept on the phone's Home Screen like an app. A notification
      says that an answer came, never which: that is for the creator to open.
- [x] One device per invite: the link opens only in the first browser that
      opens it, and a forwarded link shows anyone else the door. The creator
      is told when that happens, and can untie the invite for another device.

On the way, roughly in this order:

- [ ] CI validation of template pull requests, and a local MCP server for
      writing templates with an AI assistant.

A few principles hold throughout:

- **Minimal data.** Creators have a username and a password hash. Recipients
  have only the first name the creator typed and what they answer, and their
  browser keeps one cookie: a random key that ties the invite to it. No email, no
  analytics, no trackers, no third-party assets. The one exception is the
  song, when the creator wants one: its preview is streamed from Apple by the
  browser that plays it, and only after a tap. Notifications, off until a
  creator turns them on, travel through the push service of the browser's
  maker, encrypted for the device alone.
- **A real No.** Whatever the joke, the recipient can always decline. Every
  template must respect this, and the creator can switch the gag off for a
  sincere ask.
- **Nothing is sent for you.** The app produces a link and a share button. It
  never contacts the recipient and stores no address or phone number.
- **No paid services.** Everything runs on one small server.

## Templates, and how to contribute one

The page a recipient sees is drawn by a **template**: a self-contained static
bundle (a manifest, an `index.html`, its own CSS, JS, images and fonts) in its
own folder under [`templates/`](templates/). Templates never run on the
server: their files are served as they are, under a Content-Security-Policy
that lets a template load only its own bundle, and they reach the app through
a small SDK. Adding one does not touch the app's code: **a new template is a
pull request that adds one folder**, reviewed before the public instance
offers it.

> [!TIP]
> Want to design an invite? Everything you need is in
> **[templates/README.md](templates/README.md)**: the manifest, the file rules,
> the runtime contract and the content rules. It is written for people and for
> coding agents alike, so you can also hand it to your AI assistant.

```bash
uv run usciamo-admin templates new my-template                  # copy the starter
uv run usciamo-admin templates dev my-template                  # work on it in a browser, with sample data
uv run usciamo-admin templates validate templates/my-template   # check it against the rules
uv run usciamo-admin templates list
```

The rules in short:

- static files only, every asset bundled, no external URLs (at most 1 MB per
  file and 3 MB per template);
- code in `.js` files, with the SDK as its only channel: no storage, no
  requests of its own;
- the recipient can always say no, however long the gag lasts;
- names, dates and places come from the invite data, nothing about people is
  hardcoded;
- phones first, accessible, and only fonts and images you are allowed to share,
  credited in the manifest.

The contract is stable (`schema = 1`): a template that is valid today keeps
working, and a change that would break it becomes a new version served next to
the old one. Feedback on the spec is as welcome as templates.

Templates you would rather keep to yourself can live outside the repository,
in any folder listed in `EXTRA_TEMPLATES_DIRS`: they work on your instance only.

## Self-hosting

usciamo is one Docker image run as two containers (web and scheduler) sharing
one SQLite file. The provided `docker-compose.yml` expects a
[Traefik](https://traefik.io/) edge on an external Docker network named `edge`,
which terminates TLS and rate-limits the auth endpoints. Behind a different
reverse proxy, drop the labels and expose port 8000 your own way.

```bash
git clone https://github.com/tommasoguidi/usciamo.git && cd usciamo
cp .env.example .env
```

Set at least these in `.env`:

| Variable | Value |
| --- | --- |
| `SECRET_KEY` | generated with `python -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | the first admin, created at first start (the password is not re-applied on restart) |
| `WEBAPP_URL` | `https://<your domain>`, used to build the links |
| `APP_DOMAIN` | `<your domain>`, the host Traefik routes to the app |
| `SESSION_HTTPS_ONLY` | keep `true` |

```bash
docker compose up -d --build
curl -s http://127.0.0.1:8002/login    # loopback-only debug port
```

Then log in as the admin and create signup codes for the other creators from
Impostazioni › Codici di registrazione.

Good to know:

- **Updates**: `git pull`, then `docker compose up -d --build`.
- **Forgotten passwords**: there is no email, so an admin creates a reset link
  from Impostazioni › Utenti and sends it by hand (valid 72 hours, shown once).
  A locked-out admin gets one on the server with
  `docker compose exec web usciamo-admin reset-link <username>`.
- **Backups**: nightly gzip'd copies of the database land in the `backup-data`
  volume, two weeks of them by default. They live on the same disk as the
  database: copy them elsewhere if the data matters to you.
- **Private templates**: mount a folder into the web container and list it in
  `EXTRA_TEMPLATES_DIRS`.
- **Notifications**: off until the server has a VAPID key pair. Make one with
  `docker compose run --rm web usciamo-admin vapid-keys`, paste its two lines
  into `.env` and run `docker compose up -d`. Do it once: a new pair cuts off
  every device subscribed so far. They need the site on HTTPS; an iPhone
  accepts them only from the app added to the Home Screen.

## Development

Python 3.12 managed with [uv](https://docs.astral.sh/uv/); Node is needed only
to build the Tailwind CSS.

```bash
uv sync                              # create .venv and install the dependencies
cp .env.example .env                 # set SECRET_KEY and the admin credentials,
                                     # and SESSION_HTTPS_ONLY=false for plain http
uv run usciamo-web                   # http://127.0.0.1:8000, with auto-reload
npm install && npm run watch:css     # optional: the real Tailwind build instead of the CDN fallback
uv run pytest
uv run --with playwright pytest tests/browser   # optional: the templates in a real Chrome
```

Set `OFFER_HIDDEN_TEMPLATES=true` in `.env` to find the starter too in the
wizard's style step, next to the real templates: handy when working on the
contract itself.

The stack is FastAPI, Jinja2, Tailwind and SQLAlchemy on SQLite, with a small
scheduler container for the nightly jobs. Where things are:

| Path | What |
| --- | --- |
| `src/usciamo/webapp/` | the creator panel: routes, pages, static files |
| `src/usciamo/landing/` | template registry and validator |
| `src/usciamo/scheduler/`, `src/usciamo/services/` | nightly jobs: backups, cleanup |
| `templates/` | the invite templates and their spec |
| `tests/` | pytest suite |

The panel's copy is in Italian; code, comments and docs are in English.

usciamo is the third sibling of
[lesgoski](https://github.com/tommasoguidi/lesgoski) and poghiamo, two other
small personal apps sharing the same stack and the same server.

## License

MIT, see [LICENSE](LICENSE). Each template carries its own open license in its
manifest and credits every third-party asset it bundles.
