"""The invite's song: searching Apple from the server, keeping a song with an
invite, handing it to the template and to the SDK, and checking at night that
its clip still plays. Apple is never reached: its answers are made up here."""

import urllib.error

import pytest
from conftest import login, make_invite, make_user, starter_template
from sqlalchemy import inspect, text

from usciamo.database import engine as db_engine
from usciamo.landing import contract
from usciamo.scheduler import runner
from usciamo.services import invites, songs
from usciamo.services.invites import InviteError
from usciamo.services.songs import Song, SongError

pytestmark = pytest.mark.usefixtures("today")

STARTER = starter_template()
CLIP = "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview125/v4/78/volare.m4a"
STORE = "https://music.apple.com/it/album/nel-blu-dipinto-di-blu-volare/41663230?i=41663237"
VOLARE = Song(41663237, "Nel blu dipinto di blu (Volare)", "Domenico Modugno", CLIP, STORE, "Il meglio")


def result(track_id=41663237, **changes) -> dict:
    """One song as Apple's search gives it."""
    item = {
        "wrapperType": "track", "kind": "song", "trackId": track_id,
        "trackName": "Nel blu dipinto di blu (Volare)", "artistName": "Domenico Modugno",
        "collectionName": "Il meglio", "previewUrl": CLIP, "trackViewUrl": STORE,
    }
    return {**item, **changes}


@pytest.fixture(autouse=True)
def apple(monkeypatch):
    """Apple's side, made up: `apple.answers` is what the next call gets (a
    dict, or an exception to raise), `apple.calls` the addresses asked."""
    songs.reset()

    class Apple:
        calls: list[str] = []
        answers: object = {"resultCount": 0, "results": []}

    Apple.calls = []

    def fetch(url):
        Apple.calls.append(url)
        if isinstance(Apple.answers, Exception):
            raise Apple.answers
        return Apple.answers

    monkeypatch.setattr(songs, "_fetch", fetch)
    yield Apple
    songs.reset()


# --- Searching ---


def test_a_search_gives_songs_with_a_clip_to_play(apple):
    apple.answers = {
        "results": [
            result(),
            result(2, kind="music-video"),
            result(3, previewUrl=None),
            result(4, previewUrl="https://example.com/clip.m4a"),
            result(5, trackViewUrl="https://example.com/song"),
            result(6, trackName="  Volare (2014)  ", collectionName=None),
            "not a result",
        ]
    }
    found = songs.search("volare modugno")
    assert found == [VOLARE, Song(6, "Volare (2014)", "Domenico Modugno", CLIP, STORE)]
    # In the Italian store, songs only, and the words in the query, nothing else.
    (asked,) = apple.calls
    assert asked.startswith("https://itunes.apple.com/search?term=volare+modugno&")
    assert "country=IT" in asked and "entity=song" in asked


def test_at_most_eight_results_and_nothing_for_a_letter(apple):
    apple.answers = {"results": [result(n) for n in range(1, 20)]}
    assert [song.track_id for song in songs.search("amore")] == list(range(1, 9))
    assert songs.search("a") == [] and songs.search("   ") == []
    assert len(apple.calls) == 1


def test_the_same_search_is_answered_from_memory(apple):
    apple.answers = {"results": [result()]}
    assert songs.search("Volare") == songs.search("  volare ") == songs.search("VOLARE") == [VOLARE]
    assert len(apple.calls) == 1


def test_too_many_searches_wait_their_turn(apple):
    for n in range(songs.MAX_CALLS):
        songs.search(f"canzone {n}")
    with pytest.raises(SongError) as refused:
        songs.search("una di troppo")
    assert refused.value.code == "busy" and len(apple.calls) == songs.MAX_CALLS
    # What is remembered is still answered.
    assert songs.search("canzone 3") == []


@pytest.mark.parametrize(
    "answer",
    [OSError("no route"), urllib.error.HTTPError("u", 403, "Forbidden", None, None), ValueError("not json"), ["a list"]],
)
def test_apple_not_answering_is_said_not_raised_raw(apple, answer):
    apple.answers = answer
    with pytest.raises(SongError) as failed:
        songs.search("volare")
    assert failed.value.code == "unavailable"


def test_a_song_is_chosen_by_its_id(apple):
    apple.answers = {"results": [result()]}
    songs.search("volare")
    # Just seen in the results: no second call.
    assert songs.pick(41663237) == VOLARE and len(apple.calls) == 1
    # Not seen (the server restarted meanwhile): looked up.
    songs.reset()
    assert songs.pick(41663237) == VOLARE
    assert apple.calls[-1].startswith("https://itunes.apple.com/lookup?id=41663237&")
    # No such song.
    apple.answers = {"resultCount": 0, "results": []}
    with pytest.raises(SongError) as gone:
        songs.pick(99)
    assert gone.value.code == "gone"


def test_whether_a_clip_still_plays(monkeypatch):
    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    asked = []

    def urlopen(request, timeout):
        asked.append((request.get_method(), request.full_url))
        if "gone" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)
        if "storm" in request.full_url:
            raise OSError("no route")
        return Answer()

    monkeypatch.setattr(songs.urllib.request, "urlopen", urlopen)
    assert songs.still_plays(CLIP) is True
    assert songs.still_plays(CLIP.replace("volare", "gone")) is False
    # Apple could not be asked: nothing can be said.
    assert songs.still_plays(CLIP.replace("volare", "storm")) is None
    assert asked[0] == ("HEAD", CLIP)
    # An address that is not Apple's is not even asked.
    assert songs.still_plays("https://example.com/clip.m4a") is False and len(asked) == 3


# --- A song with an invite ---


def test_a_draft_takes_a_song_and_gives_it_up(db):
    invite = make_invite(db, make_user(db))
    assert not invite.has_song
    invites.set_song(invite, VOLARE)
    db.commit()
    assert invite.has_song and (invite.song_title, invite.song_artist) == (VOLARE.title, VOLARE.artist)
    assert (invite.song_preview_url, invite.song_store_url) == (CLIP, STORE)
    invites.set_song(invite, None)
    assert not invite.has_song and invite.song_preview_url is None


def test_a_published_invite_keeps_its_song(db):
    invite = make_invite(db, make_user(db))
    invites.set_song(invite, VOLARE)
    invites.publish(invite, STARTER)
    with pytest.raises(InviteError):
        invites.set_song(invite, None)
    assert invite.has_song


def test_a_template_with_no_player_drops_the_song(db):
    invite = make_invite(db, make_user(db))
    invites.set_song(invite, VOLARE)
    invites.set_style(invite, STARTER, gag_enabled=True, recipient_gender=None)
    assert invite.has_song
    invites.set_style(invite, starter_template(song=False), gag_enabled=True, recipient_gender=None)
    assert not invite.has_song


def test_a_duplicate_plays_the_same_song(db):
    owner = make_user(db)
    with_song = make_invite(db, owner)
    invites.set_song(with_song, VOLARE)
    invites.publish(with_song, STARTER)
    copy = invites.duplicate(db, with_song)
    assert copy.is_draft
    assert (copy.song_track_id, copy.song_title, copy.song_preview_url) == (VOLARE.track_id, VOLARE.title, CLIP)
    assert not invites.duplicate(db, make_invite(db, owner, published=True)).has_song


# --- What the template and the SDK get ---


def test_the_template_gets_title_and_artist_the_sdk_the_addresses(client, db):
    invite = make_invite(db, make_user(db))
    assert contract.invite_data(invite, STARTER)["song"] is None and contract.player_data(invite, STARTER) is None
    invites.set_song(invite, VOLARE)
    invites.publish(invite, STARTER)
    db.commit()
    assert contract.invite_data(invite, STARTER)["song"] == {"title": VOLARE.title, "artist": VOLARE.artist}
    assert contract.player_data(invite, STARTER) == {"preview_url": CLIP, "store_url": STORE}
    # A template with no player for it gets neither.
    silent = starter_template(song=False)
    assert contract.invite_data(invite, silent)["song"] is None and contract.player_data(invite, silent) is None

    body = client.get(f"/i/{invite.token}/data").json()
    assert body["invite"]["song"] == {"title": VOLARE.title, "artist": VOLARE.artist}
    assert body["player"] == {"preview_url": CLIP, "store_url": STORE}
    # The addresses are for the SDK: the invite data never carries them.
    assert CLIP not in str(body["invite"]) and STORE not in str(body["invite"])


# --- The search, from the panel ---


def test_the_search_answers_the_logged_in_creator(client, db, apple):
    anonymous = client.post("/invites/songs/search", data={"q": "volare"}, follow_redirects=False)
    assert anonymous.status_code == 303 and anonymous.headers["location"].startswith("/login")
    assert apple.calls == []
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    apple.answers = {"results": [result()]}
    resp = client.post("/invites/songs/search", data={"q": "volare"})
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    assert resp.json() == {
        "songs": [
            {"id": 41663237, "title": VOLARE.title, "artist": VOLARE.artist, "album": "Il meglio", "preview_url": CLIP}
        ]
    }
    # The words go in the body: a GET, which would put them in the address, is not offered.
    assert client.get("/invites/songs/search?q=volare").status_code in (404, 405, 422)
    assert client.post("/invites/songs/search", data={}).json() == {"songs": []}


def test_the_search_says_when_it_cannot_answer(client, db, apple, monkeypatch):
    make_user(db, username="alice", password="testpass123")
    login(client, "alice", "testpass123")
    apple.answers = OSError("no route")
    resp = client.post("/invites/songs/search", data={"q": "volare"})
    assert (resp.status_code, resp.json()) == (503, {"error": "unavailable"})
    monkeypatch.setattr(songs, "MAX_CALLS", 1)
    resp = client.post("/invites/songs/search", data={"q": "un'altra"})
    assert (resp.status_code, resp.json()) == (429, {"error": "busy"})


# --- At night ---


def waiting_with_song(db, owner):
    invite = make_invite(db, owner)
    invites.set_song(invite, VOLARE)
    invites.publish(invite, STARTER)
    db.commit()
    return invite


def test_only_waiting_invites_with_a_song_are_checked(db):
    owner = make_user(db)
    waiting = waiting_with_song(db, owner)
    answered = waiting_with_song(db, owner)
    invites.record_answer(answered, STARTER, {"answer": "no"})
    archived = waiting_with_song(db, owner)
    invites.set_archived(archived, True)
    draft = make_invite(db, owner)
    invites.set_song(draft, VOLARE)
    make_invite(db, owner, published=True)
    db.commit()
    assert [invite.id for invite in invites.with_song_to_check(db)] == [waiting.id]


def test_a_clip_that_moved_is_found_again(db, monkeypatch):
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    owner = make_user(db)
    fine, moved, gone = (waiting_with_song(db, owner) for _ in range(3))
    moved.song_preview_url = CLIP.replace("volare", "old")
    gone.song_preview_url = CLIP.replace("volare", "lost")
    gone.song_track_id = 7
    db.commit()
    looked_up = []

    def lookup(track_id):
        looked_up.append(track_id)
        return VOLARE if track_id == VOLARE.track_id else None

    monkeypatch.setattr(songs, "still_plays", lambda url: url == CLIP)
    monkeypatch.setattr(songs, "lookup", lookup)
    runner.run_check_songs()
    db.expire_all()
    # Only the clips that no longer answer are looked up.
    assert sorted(looked_up) == [7, VOLARE.track_id]
    assert db.get(type(moved), moved.id).song_preview_url == CLIP
    # A song that left the store keeps what it had: its player hides itself.
    assert db.get(type(gone), gone.id).song_preview_url.endswith("lost.m4a")
    assert db.get(type(fine), fine.id).song_preview_url == CLIP


def test_a_night_without_apple_changes_nothing(db, monkeypatch):
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    invite = waiting_with_song(db, make_user(db))
    invite.song_preview_url = CLIP.replace("volare", "old")
    db.commit()
    # Apple cannot be asked about the clip: nothing is concluded.
    monkeypatch.setattr(songs, "still_plays", lambda url: None)
    monkeypatch.setattr(songs, "lookup", lambda track_id: pytest.fail("not to be called"))
    runner.run_check_songs()
    # The clip is gone but the lookup does not answer: tomorrow night.
    monkeypatch.setattr(songs, "still_plays", lambda url: False)

    def busy(track_id):
        raise SongError("busy")

    monkeypatch.setattr(songs, "lookup", busy)
    runner.run_check_songs()
    db.expire_all()
    assert db.get(type(invite), invite.id).song_preview_url.endswith("old.m4a")


def test_only_the_same_song_can_be_refreshed(db):
    invite = waiting_with_song(db, make_user(db))
    assert invites.refresh_song(invite, VOLARE) is False
    with pytest.raises(InviteError):
        invites.refresh_song(invite, Song(1, "Un'altra", "Altri", CLIP, STORE))


# --- A database made before the song ---


def test_the_migration_adds_the_song_columns():
    columns = ("song_track_id", "song_title", "song_artist", "song_preview_url", "song_store_url")
    with db_engine.engine.begin() as connection:
        for column in columns:
            connection.execute(text(f"ALTER TABLE invites DROP COLUMN {column}"))
    assert not set(columns) & {c["name"] for c in inspect(db_engine.engine).get_columns("invites")}
    db_engine._run_migrations()
    db_engine._run_migrations()  # running it again finds nothing to do
    assert set(columns) <= {c["name"] for c in inspect(db_engine.engine).get_columns("invites")}
