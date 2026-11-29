"""The template dev server: one template folder at the app's own addresses,
with sample data, the real rules, and no database."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from usciamo import cli
from usciamo.config import TEMPLATES_DIR
from usciamo.landing import devserver, registry, routes

STARTER = TEMPLATES_DIR / "_starter"


@pytest.fixture
def folder(tmp_path):
    """A copy of the starter to change freely, still named after its slug."""
    target = tmp_path / "_starter"
    shutil.copytree(STARTER, target)
    return target


@pytest.fixture
def dev(folder):
    with TestClient(devserver.create_app(folder)) as client:
        yield client


def readme_example(heading: str) -> dict:
    text = (TEMPLATES_DIR / "README.md").read_text(encoding="utf-8")
    section = text.split(f"### {heading}\n", 1)[1]
    return json.loads(section.split("```json", 1)[1].split("```", 1)[0])


def set_manifest(folder, old, new):
    manifest = folder / registry.MANIFEST
    text = manifest.read_text(encoding="utf-8")
    assert old in text
    manifest.write_text(text.replace(old, new), encoding="utf-8")


def test_the_built_in_sample_is_the_specs_example():
    assert devserver.SAMPLE == readme_example("Invite data")
    assert devserver.SAMPLE_SONG == readme_example("Song")


def test_it_opens_the_template_at_the_apps_addresses(dev):
    start = dev.get("/", follow_redirects=False)
    assert start.headers["location"] == "/t/starter/dev/index.html#dev"
    page = dev.get("/t/starter/dev/index.html")
    assert page.status_code == 200 and "Ti va di uscire con me?" in page.text
    # The same policy as live, and never a cached file.
    assert page.headers["content-security-policy"] == routes.TEMPLATE_CSP
    assert page.headers["cache-control"] == "no-store"
    assert dev.get("/t/starter/dev/main.js").status_code == 200
    assert dev.get("/t/starter/dev/template.toml").status_code == 404
    assert "window.usciamo" in dev.get("/sdk/v1/usciamo.js").text


def test_the_sample_follows_the_templates_manifest(dev, folder):
    data = dev.get("/i/dev/data").json()
    assert data["mode"] == "dev"
    invite = data["invite"]
    # The starter's own limit, its gendered copy, and a song for its player:
    # title and artist for the template, the addresses for the SDK alone.
    assert invite["no_gag"] == {"enabled": True, "limit": 4}
    assert invite["recipient_gender"] == "f" and invite["song"] == devserver.SAMPLE_SONG
    assert data["player"] == devserver.SAMPLE_PLAYER
    assert invite["slots"] == devserver.SAMPLE["slots"]

    set_manifest(folder, "gendered_copy = true", "gendered_copy = false")
    set_manifest(folder, "song = true", "song = false")
    set_manifest(folder, "no_gag_limit = 4", "no_gag_limit = 0")
    with TestClient(devserver.create_app(folder)) as other:
        data = other.get("/i/dev/data").json()
    invite = data["invite"]
    assert invite["recipient_gender"] is None and invite["no_gag"] == {"enabled": False, "limit": 0}
    assert invite["song"] is None and data["player"] is None


def test_reports_are_checked_by_the_real_rules_and_printed(dev, capsys):
    assert dev.post("/i/dev/seen").status_code == 204
    assert dev.post("/i/dev/dodge", json={"count": 2}).status_code == 204
    refused = dev.post("/i/dev/answer", json={"answer": "yes", "slot_id": "s9", "option_id": "o1"})
    assert refused.status_code == 422 and refused.json() == {"error": "slot"}
    accepted = dev.post(
        "/i/dev/answer",
        json={"answer": "yes", "slot_id": "s2", "custom_option": "una pizza", "note": "ok", "no_attempts": 2},
    )
    assert accepted.status_code == 204
    printed = capsys.readouterr().out
    for line in ("[starter] seen", '[starter] dodge {"count": 2}', "[starter] answer refused: slot",
                 "[starter] answer accepted"):
        assert line in printed, line


def test_an_accepted_answer_is_there_at_the_next_load(dev):
    assert dev.get("/i/dev/data").json()["invite"]["previous_answer"] is None
    dev.post("/i/dev/answer", json={"answer": "yes", "slot_id": "s2", "custom_option": "una pizza", "no_attempts": 3})
    assert dev.get("/i/dev/data").json()["invite"]["previous_answer"] == {
        "answer": "yes", "slot_id": "s2", "custom_slot": None, "option_id": None,
        "custom_option": "una pizza", "note": None, "no_attempts": 3, "pending": True,
    }
    # A refused answer leaves the stored one alone.
    dev.post("/i/dev/answer", json={"answer": "forse"})
    assert dev.get("/i/dev/data").json()["invite"]["previous_answer"]["answer"] == "yes"


def test_a_sample_of_ones_own_replaces_the_built_in_one(folder):
    sample = {**devserver.SAMPLE, "recipient": "Sara", "slots": [], "allow_custom_slot": False}
    (folder / "sample.json").write_text(json.dumps(sample))
    with TestClient(devserver.create_app(folder)) as client:
        invite = client.get("/i/dev/data").json()["invite"]
        assert invite["recipient"] == "Sara" and invite["slots"] == []
        # The gag's limit is the manifest's, whatever the sample says, as in real data.
        assert invite["no_gag"] == {"enabled": True, "limit": 4}
        # No dates listed and none to propose: a yes needs only its place.
        assert client.post("/i/dev/answer", json={"answer": "yes", "option_id": "o2"}).status_code == 204
        assert client.post("/i/dev/answer", json={"answer": "yes", "custom_slot": "x", "option_id": "o2"}).json() == {"error": "slot"}


def test_a_sample_can_be_named_on_the_command_line(folder, tmp_path, capsys):
    elsewhere = tmp_path / "long-names.json"
    elsewhere.write_text(json.dumps({**devserver.SAMPLE, "recipient": "Maria Vittoria"}))
    with TestClient(devserver.create_app(folder, elsewhere)) as client:
        data = client.get("/i/dev/data").json()
    # It carries no song, so there is nothing for the SDK to play either.
    assert data["invite"]["recipient"] == "Maria Vittoria" and data["player"] is None
    assert devserver.run(folder, 8010, sample=tmp_path / "nessuno.json") == 1
    assert "no such file" in capsys.readouterr().out


@pytest.mark.parametrize(
    "content, message",
    [
        ("{not json", "not valid JSON"),
        ('{"recipient": "Sara"}', "missing"),
        (json.dumps({**devserver.SAMPLE, "slots": [{"id": "first", "date": "2026-12-04", "time": None, "label": None}]}),
         'ids look like "s1"'),
    ],
)
def test_a_broken_sample_is_named_not_served(folder, content, message):
    (folder / "sample.json").write_text(content)
    with pytest.raises(devserver.SampleError, match=message):
        devserver.create_app(folder)


def test_work_in_progress_is_served_with_its_problems_listed(folder, capsys, monkeypatch):
    served = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: served.update(app=app, **kwargs))
    with open(folder / "main.js", "a") as script:
        script.write('\nlocalStorage.setItem("a", 1);\n')
    assert devserver.run(folder, 8010) == 0
    out = capsys.readouterr().out
    assert "WARN main.js: uses localStorage" in out and "http://127.0.0.1:8010/" in out
    assert served["host"] == "127.0.0.1" and served["port"] == 8010

    # For a phone on the same network: every interface, and the address to type.
    monkeypatch.setattr(devserver, "_lan_address", lambda: "192.168.1.20")
    assert devserver.run(folder, 8010, host="0.0.0.0") == 0
    assert served["host"] == "0.0.0.0"
    assert "http://192.168.1.20:8010/" in capsys.readouterr().out

    # A manifest that cannot be read is where it stops.
    set_manifest(folder, 'tone = "dolce"', 'tone = "piccante"')
    assert devserver.run(folder, 8010) == 1
    assert "tone: one of" in capsys.readouterr().out


def test_the_cli_finds_a_template_by_slug_or_by_path(folder, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(devserver, "run", lambda path, port, **options: calls.append((path, port, options)) or 0)
    assert cli.main(["templates", "dev", "starter"]) == 0
    assert cli.main(["templates", "dev", str(folder), "--port", "9000", "--host", "0.0.0.0", "--sample", "x.json"]) == 0
    assert calls == [
        (STARTER, 8010, {"host": "127.0.0.1", "sample": None}),
        (folder, 9000, {"host": "0.0.0.0", "sample": Path("x.json")}),
    ]
    assert cli.main(["templates", "dev", "nessuno"]) == 1
    assert "No template folder" in capsys.readouterr().err
