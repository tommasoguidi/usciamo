"""The invite's song: Apple's 30-second previews, found through the iTunes
Search API (no key, and about twenty calls a minute for the whole server).

Nothing is downloaded or stored but a song's id, its title and artist, and two
addresses: the clip, which the recipient's browser streams from Apple, and the
song's page in the store. Searches go out from this server, so Apple sees the
words searched and the server's address, never the creator's.

A creator only ever hands back a track id. The addresses stored with an invite
are the ones Apple gave to this server, never ones a browser sent.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, deque
from dataclasses import dataclass

logger = logging.getLogger(__name__)

SEARCH_URL = "https://itunes.apple.com/search"
LOOKUP_URL = "https://itunes.apple.com/lookup"
# The store the search looks in and its links lead to.
COUNTRY = "IT"
# The only hosts a song's addresses may be on: the first is the one the
# templates' policy lets media load from (landing/routes.py).
PREVIEW_HOST = "https://audio-ssl.itunes.apple.com/"
STORE_HOSTS = ("https://music.apple.com/", "https://itunes.apple.com/")

TERM_MAX = 80
RESULTS = 8
TEXT_MAX = 200
TIMEOUT = 6

# Apple allows about 20 calls a minute per address: stay under it, and answer
# a search made twice from memory.
MAX_CALLS = 15
PER_SECONDS = 60
CACHE_SECONDS = 6 * 3600
CACHE_SIZE = 300
KNOWN_SIZE = 2000


@dataclass(frozen=True)
class Song:
    track_id: int
    title: str
    artist: str
    preview_url: str
    store_url: str
    album: str | None = None


class SongError(Exception):
    """A search that could not be made; `code` says why: "busy" (too many
    calls for now), "unavailable" (Apple did not answer) or "gone" (no such
    song any more)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_lock = threading.Lock()
_calls: deque[float] = deque()
_searches: OrderedDict[str, tuple[float, list[Song]]] = OrderedDict()
# Songs seen in recent results, by id: choosing one costs no second call.
_known: OrderedDict[int, Song] = OrderedDict()


def reset() -> None:
    """Forget everything remembered (for tests)."""
    with _lock:
        _calls.clear()
        _searches.clear()
        _known.clear()


def _fetch(url: str) -> dict:
    """One GET to Apple, as JSON. The only place that touches the network for
    searches, and what tests replace."""
    with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
        return json.load(response)


def _call(url: str, params: dict) -> dict:
    now = time.monotonic()
    with _lock:
        while _calls and now - _calls[0] > PER_SECONDS:
            _calls.popleft()
        if len(_calls) >= MAX_CALLS:
            raise SongError("busy")
        _calls.append(now)
    try:
        data = _fetch(f"{url}?{urllib.parse.urlencode(params)}")
    except (OSError, ValueError) as e:
        # Unreachable, refused (Apple answers 403 or 429 when asked too much),
        # or not JSON. The words searched are not logged.
        logger.warning(f"Apple's search did not answer: {type(e).__name__}")
        raise SongError("unavailable") from None
    if not isinstance(data, dict):
        raise SongError("unavailable")
    return data


def _parse(item: object) -> Song | None:
    """A song out of one result, or None for anything that is not a song with
    a preview on the hosts we accept."""
    if not isinstance(item, dict) or item.get("kind") != "song":
        return None
    track_id, title, artist = item.get("trackId"), item.get("trackName"), item.get("artistName")
    preview, store = item.get("previewUrl"), item.get("trackViewUrl")
    if not isinstance(track_id, int) or isinstance(track_id, bool) or not all(
        isinstance(value, str) and value.strip() for value in (title, artist, preview, store)
    ):
        return None
    if not preview.startswith(PREVIEW_HOST) or not store.startswith(STORE_HOSTS):
        return None
    album = item.get("collectionName")
    return Song(
        track_id=track_id,
        title=title.strip()[:TEXT_MAX],
        artist=artist.strip()[:TEXT_MAX],
        preview_url=preview,
        store_url=store,
        album=album.strip()[:TEXT_MAX] if isinstance(album, str) and album.strip() else None,
    )


def _remember(songs: list[Song]) -> None:
    for song in songs:
        _known[song.track_id] = song
        _known.move_to_end(song.track_id)
    while len(_known) > KNOWN_SIZE:
        _known.popitem(last=False)


def search(term: str) -> list[Song]:
    """Up to RESULTS songs for these words; none for fewer than two characters."""
    term = " ".join(term.split())[:TERM_MAX]
    if len(term) < 2:
        return []
    key = term.casefold()
    now = time.monotonic()
    with _lock:
        cached = _searches.get(key)
        if cached and now - cached[0] < CACHE_SECONDS:
            _searches.move_to_end(key)
            return cached[1]
    data = _call(
        SEARCH_URL,
        # More than we show: some results carry no preview.
        {"term": term, "media": "music", "entity": "song", "country": COUNTRY, "limit": RESULTS * 2},
    )
    results = data.get("results")
    songs = [song for item in results if (song := _parse(item))][:RESULTS] if isinstance(results, list) else []
    with _lock:
        _searches[key] = (now, songs)
        while len(_searches) > CACHE_SIZE:
            _searches.popitem(last=False)
        _remember(songs)
    return songs


def lookup(track_id: int) -> Song | None:
    """The song with this id as Apple has it now, or None if it is gone."""
    data = _call(LOOKUP_URL, {"id": track_id, "country": COUNTRY})
    results = data.get("results")
    for item in results if isinstance(results, list) else []:
        song = _parse(item)
        if song and song.track_id == track_id:
            with _lock:
                _remember([song])
            return song
    return None


def pick(track_id: int) -> Song:
    """The song a creator chose, by its id: from the results just shown, or
    looked up. SongError("gone") if there is no such song."""
    with _lock:
        song = _known.get(track_id)
    song = song or lookup(track_id)
    if song is None:
        raise SongError("gone")
    return song


def still_plays(preview_url: str) -> bool | None:
    """Whether a clip is still where it was: True, False (Apple says it is
    not), or None when Apple could not be asked and nothing can be said."""
    if not preview_url.startswith(PREVIEW_HOST):
        return False
    request = urllib.request.Request(preview_url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status == 200
    except urllib.error.HTTPError as e:
        return False if e.code in (403, 404, 410) else None
    except OSError:
        return None
