# Invite templates

Every folder here is one invite template: the page the recipient opens from the
link, with its look, its jokes and its flow. Templates are self-contained static
bundles, independent of each other and of the app, so anyone can add one
without touching the app's code.

> **Status: draft, and working.** Everything below is what the app does today:
> the starter runs end to end. Small changes are still possible until
> `schema = 1` is declared stable, which will happen once the first three real
> templates have been written against it.

## Layout

```
templates/
  README.md            this file
  _starter/            the template to copy; folders starting with "_" are never offered to creators
  bigliettino/         one folder per template, named after its slug
    template.toml      the manifest
    index.html         the entry page
    style.css          everything else is up to you: CSS, JS, images, fonts
    main.js
    fonts/...
    sample.json        optional: your own invite data for the dev server
```

Start a new one from the starter, work on it in a browser, then validate it:

```bash
uv run usciamo-admin templates new my-template        # copy the starter
uv run usciamo-admin templates dev my-template        # serve it with sample data
uv run usciamo-admin templates validate templates/my-template
uv run usciamo-admin templates list
```

`templates dev` serves the one template at http://127.0.0.1:8010/ exactly as the
app would, with sample data in place of a real invite and no database. What the
page reports (seen, each dodge, the answer) is checked by the app's own rules
and printed in the terminal, and an accepted answer is kept until you stop the
server, so a reload shows how your template greets someone who already
answered; after a yes with a proposal, open http://127.0.0.1:8010/accept to
play the creator agreeing to it. Anything the page's policy blocks is shown in
a red bar at the top.
The sample is the example under "Invite data" below, adapted to your manifest;
put a `sample.json` of the same shape in your folder to try other cases (no
dates, long names, the gag switched off). The command also lists what the
validator would reject, and serves the template anyway while you fix it.

Private templates that should never enter the repo can live in any folder
listed in `EXTRA_TEMPLATES_DIRS` (separated by `:`): they work on that instance
only. A private template cannot take the slug of one in this folder.

## The manifest: `template.toml`

```toml
schema = 1                      # contract version the template targets
slug = "bigliettino"            # must equal the folder name (minus a leading "_")
name = "Bigliettino"            # shown to creators in the picker, max 40 chars
description = "Il biglietto delle medie: sì, no, forse."
tone = "scherzoso"              # scherzoso | dolce | formale
version = "1.0.0"               # MAJOR.MINOR.PATCH, bump it on every change
license = "MIT"                 # an open license compatible with the repo's MIT
authors = ["your name or handle"]

[features]
answers = ["yes", "no"]         # answers the template can send: yes and no always, maybe optional
no_gag_limit = 5                # dodges before the No gives in, 0 = no gag (max 10)
gendered_copy = false           # true if some words follow the recipient's gender, see Content rules
song = false                    # true if the template plays the invite's song, see Song

[[credits]]                     # one entry per third-party asset you bundle
name = "Caveat"
license = "OFL-1.1"
source = "https://fonts.google.com/specimen/Caveat"
```

## File rules (checked by the validator)

- `index.html` exists; every file is one of: html, css, js, json, svg, png, jpg,
  jpeg, webp, gif, woff2, woff, ttf, otf, toml, md, txt. No dotfiles, no symlinks.
- At most 1 MB per file and 3 MB per template.
- No absolute URLs in html, css, js, json or svg (XML namespaces excepted, and
  `sample.json`): bundle every font and image. URLs for credits go in the
  manifest, not in code.
- `index.html` loads the SDK with `<script src="/sdk/v1/usciamo.js">`.
- No inline `<script>`, no `onclick=` and other `on...=` attributes, no
  `javascript:` addresses: code lives in `.js` files of the bundle.
- In `.js` files: no `localStorage`, `sessionStorage`, `indexedDB` or
  `document.cookie`; no `fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`
  or `sendBeacon`; no `window.open`; no `eval` or `new Function`. The check
  reads the text, so it also trips on these words in a comment.

## Runtime contract (draft)

### How a template is served

The link the recipient opens (`/i/<token>`) answers with an empty page that hands
the browser over to your template's own `index.html`, served with the rest of
your bundle exactly as it is on disk, at an address that changes whenever the
bundle changes. The template is then the whole page: there is no frame around
it, and nothing is injected into your HTML.

A Content-Security-Policy applies to it: scripts, styles, images and fonts load
only from your bundle, and no other site can be reached. In practice: no inline
`<script>` and no `onclick=` attributes (put your code in `.js` files), no
assets from other sites. Inline styles are allowed.

Two details of being the whole page. The tab shows your `<title>`. And unless
you declare an icon the browser asks the server for one: ship your own, or
write `<link rel="icon" href="data:,">` as the starter does.

Your code is not isolated from the app by the browser. It runs on the app's
own address, and the policy keeps it away from other sites, not from the app
itself: what stands between a template and the app is the review of its code.
So that isolation can be added later without rewriting templates, behave as if
it were already there: keep state in memory (no cookies, no `localStorage`),
make no requests of your own, open no windows. The only way in or out is the
SDK, and the server validates what a template sends before storing it.

### The SDK

```html
<script src="/sdk/v1/usciamo.js"></script>
```

```js
const invite = await usciamo.ready();   // the invite data, see below
usciamo.track("no_attempt");            // count one dodge of the No button
await usciamo.answer({ ... });          // send the answer, see below
```

`ready()` rejects when there is no invite behind the address (a wrong link, a
deleted invite): show something kinder than an empty page. Draw nothing that
depends on the invite before it resolves.

You never need to know in which mode the SDK runs, it behaves the same in all
three. For a recipient everything is recorded. When the invite's creator looks
at their own invite (the wizard's "Anteprima") nothing is, and the SDK says so
with a small label at the bottom of the page. Under `templates dev` the data is
the sample. The invite counts as seen when the SDK reports that your page is on
screen, shortly after `ready()` resolves: you do nothing for it.

### Invite data

```json
{
  "recipient": "Giulia",
  "recipient_gender": "f",
  "sender": "Ale",
  "message": "Ho una domanda per te.",
  "slots": [
    {"id": "s1", "date": "2026-12-04", "time": "20:30", "label": "cena"},
    {"id": "s2", "date": "2026-12-05", "time": null, "label": "aperitivo"}
  ],
  "options": [
    {"id": "o1", "kind": "place", "title": "Aperitivo in Piazza del Campo",
     "note": "il bar con i tavolini al sole", "address": "Piazza del Campo, Siena"},
    {"id": "o2", "kind": "activity", "title": "Gelato e passeggiata", "note": null, "address": null}
  ],
  "allow_custom_slot": true,
  "allow_custom_option": true,
  "no_gag": {"enabled": true, "limit": 5},
  "locale": "it-IT",
  "song": null,
  "previous_answer": null
}
```

`no_gag.limit` is the template's own `no_gag_limit`; `no_gag.enabled` is false
when that limit is 0 or the creator turned the gag off for a sincere ask.
`recipient_gender` is `"f"`, `"m"` or null: the creator is asked only when the
manifest says `gendered_copy = true`, and may still leave it unsaid.
`message`, `note`, `address`, `time` and `label` may be null. `slots` and
`options` may be empty lists. `song` is described below. `previous_answer`
holds the stored answer when the recipient comes back, so the template can show
it and offer to change it: the keys under "Answer", plus `pending`. `pending`
is true while the answer is a yes that proposes its own date or place and the
creator has not agreed to it yet.

What to design for: at most 6 slots and 6 options; `recipient` and `sender` up
to 40 characters, `message` 300, a slot's `label` 30, an option's `title` 80,
`note` 140 and `address` 120.

### Song

`song` is null, or the song the creator attached to the invite:

```json
{
  "title": "Nel blu dipinto di blu (Volare)",
  "artist": "Domenico Modugno",
  "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4/78/d3/81/78d381bb-af05-4fb6-72b2-2ceb5df2b152/mzaf_4003358858270177185.plus.aac.p.m4a",
  "store_url": "https://music.apple.com/it/album/nel-blu-dipinto-di-blu-volare/41663230?i=41663237"
}
```

Only a template whose manifest says `song = true` ever receives one.
`preview_url` is a 30-second clip served by Apple, to play with an `<audio>`
element: it is the one address outside your bundle that the page's policy lets
media load from. `store_url` is the song's page on Apple Music. How to play it
is under Content rules.

Creators cannot attach a song yet, so for now a real invite always carries
null. The dev server hands the sample song above to templates that declare
`song = true`, so the player can be built already.

### Answer

```json
{
  "answer": "yes",
  "slot_id": "s1",
  "custom_slot": null,
  "option_id": "o2",
  "custom_option": null,
  "note": "ok, ma offri tu",
  "no_attempts": 4
}
```

`answer` is one of the template's declared `answers`. `slot_id` and `option_id`
are ids from the invite data; `custom_slot` and `custom_option` are the
recipient's own proposals (at most 200 characters), accepted only when
`allow_custom_slot` and `allow_custom_option` say so. Never send both an id and
a proposal for the same question. `note` takes at most 500 characters. Every
key but `answer` may be left out.

What a yes must carry, for the date and for the place alike:

| The invite lists choices | Proposals allowed | A yes sends |
| --- | --- | --- |
| yes | no | one of the listed ids |
| yes | yes | a listed id, or a proposal |
| no | yes | nothing, or a proposal |
| no | no | nothing |

A maybe may pick or propose, under the same checks, but need not. A no carries
only the note: whatever was picked before it is dropped.

`usciamo.answer()` rejects with an `Error` whose `code` says why: `slot` or
`option` (that part of the answer breaks the table above), `answer`, `too_long`,
`no_attempts`, `shape` (not the object above), `not_found` (the invite is
gone) or `network` (the request did not get through: let the recipient try
again). The recipient can answer again later: the new answer replaces the old.

## Content rules

- **A real No.** Whatever the gag, the recipient must be able to say no. With
  `no_gag.enabled`, the gag ends after `no_gag.limit` attempts and the No works;
  with it disabled, the No works at once. The limit belongs to the template:
  pick it to match the jokes you wrote, one per dodge. Report every dodge with
  `usciamo.track("no_attempt")` and send the total in `no_attempts`.
- **Do not call it settled before it is.** A yes that carries `custom_slot` or
  `custom_option` is a proposal, and the creator has to agree to it: end on
  "proposal sent", not on "it's a date". When the recipient comes back,
  `previous_answer.pending` says which of the two endings is true by then.
- **Nothing hardcoded about people.** Names, dates and places come from the
  invite data. Insert them as text (`textContent`), never as HTML.
- **Gender only from the data.** Italian declines words like "sicura" and
  "sicuro". A template whose copy does so sets `gendered_copy = true` and
  writes each such line three ways: for `"f"`, for `"m"`, and a neutral one
  ("davvero?") for null. A template that leaves the flag off never receives a
  gender, so its copy must be neutral throughout.
- **Sound on a tap, and a way to stop it.** A browser plays nothing before the
  first tap, so start the song on it (an opening screen makes that natural),
  let it loop, and keep a visible control to stop it. Next to the player show
  the title and the artist, a link to `store_url` (`target="_blank"
  rel="noopener noreferrer"`) and the words "provided courtesy of iTunes",
  which Apple asks of whoever plays its previews.
- **Phones first.** It must work from 320 px wide, with touch, mouse and keyboard.
- **Accessible.** Real `<button>`s and `<label>`s, visible focus, text contrast
  of at least 4.5:1, and `prefers-reduced-motion` respected.
- **Italian copy** for now; the invite's `locale` is there for later.
- **Only what you may share.** Your code is published under the template's
  license; every bundled font or image needs a license that allows it, credited
  in the manifest. No GIFs from Tenor or Giphy, no commercial music, no
  characters or artwork you do not own.

## Contributing a template

Open a pull request that adds one folder. The validator runs on it, then a human
reviews the code: the review is the gate for what the public instance offers.
Templates are never uploaded at runtime.
