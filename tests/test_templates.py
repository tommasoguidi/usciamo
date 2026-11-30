"""Invite templates: the starter is valid, the rules catch broken bundles, and
the CLI creates, lists and validates templates."""

import re
import shutil
from pathlib import Path

import pytest

from usciamo import cli
from usciamo.config import TEMPLATES_DIR
from usciamo.landing import registry

STARTER = TEMPLATES_DIR / "_starter"


@pytest.fixture
def tpl(tmp_path) -> Path:
    """A valid template folder named "sample", copied from the starter, with a
    version of its own so that the tests do not follow the starter's."""
    folder = tmp_path / "sample"
    shutil.copytree(STARTER, folder)
    manifest = folder / registry.MANIFEST
    text = manifest.read_text(encoding="utf-8").replace('slug = "starter"', 'slug = "sample"')
    manifest.write_text(re.sub(r'^version = ".*"$', 'version = "1.2.3"', text, flags=re.MULTILINE), encoding="utf-8")
    return folder


def set_manifest(folder: Path, old: str, new: str) -> None:
    manifest = folder / registry.MANIFEST
    text = manifest.read_text(encoding="utf-8")
    assert old in text, old
    manifest.write_text(text.replace(old, new), encoding="utf-8")


def test_every_template_in_the_repo_is_valid():
    folders = [p for p in TEMPLATES_DIR.iterdir() if p.is_dir()]
    assert STARTER in folders
    for folder in folders:
        assert registry.validate(folder) == [], folder


def test_the_templates_offered_to_creators():
    offered = registry.discover([TEMPLATES_DIR])
    assert set(offered) == {"bigliettino", "elegante", "pookie"}
    features = {
        slug: (t.tone, t.answers, t.no_gag_limit, t.gendered_copy, sorted(credit.name for credit in t.credits))
        for slug, t in offered.items()
    }
    assert features == {
        "bigliettino": ("scherzoso", ("yes", "no"), 5, False, ["Caveat", "Patrick Hand"]),
        "pookie": ("dolce", ("yes", "no"), 5, True, ["Fredoka"]),
        "elegante": ("formale", ("yes", "no", "maybe"), 0, False, ["Cormorant Garamond", "Pinyon Script"]),
    }
    # All three have a place for the song's player and a picture for the picker.
    assert all(t.song and t.preview for t in offered.values())


def test_bundled_fonts_come_with_their_license():
    # The OFL asks that its text travel with the fonts.
    for folder in (p for p in TEMPLATES_DIR.iterdir() if p.is_dir()):
        if any(folder.rglob("*.woff2")):
            licenses = list(folder.rglob("OFL*.txt"))
            assert licenses, folder
            assert all("SIL Open Font License" in text.read_text(encoding="utf-8") for text in licenses)


def test_starter_is_hidden_from_creators():
    assert "starter" not in registry.discover([TEMPLATES_DIR])
    info = registry.discover([TEMPLATES_DIR], include_hidden=True)["starter"]
    assert info.hidden and info.answers == ("yes", "no") and info.no_gag_limit == 4
    assert info.gendered_copy and info.song and not info.preview


def test_copy_of_the_starter_loads(tpl):
    info = registry.load(tpl)
    assert info.slug == "sample" and not info.hidden
    assert registry.discover([tpl.parent]) == {"sample": info}


def test_gendered_copy_is_off_unless_declared(tpl):
    set_manifest(tpl, "gendered_copy = true", "")
    assert not registry.load(tpl).gendered_copy


def test_playing_the_song_is_off_unless_declared(tpl):
    assert registry.load(tpl).song
    set_manifest(tpl, "song = true", "")
    assert not registry.load(tpl).song


# --- The song: the SDK plays it, the template gives its player a place ---


def test_a_template_that_plays_the_song_marks_a_place_for_the_player(tpl):
    page = tpl / "index.html"
    page.write_text(page.read_text().replace(" data-usciamo-song", ""))
    assert registry.validate(tpl) == [
        "index.html: song = true needs a place for the player, an element with data-usciamo-song"
    ]
    # Without the feature there is nothing to place.
    set_manifest(tpl, "song = true", "song = false")
    assert registry.validate(tpl) == []


@pytest.mark.parametrize(
    "file, code, problem",
    [
        ("index.html", '<audio src="ding.m4a"></audio>', "index.html: <audio> element (the SDK plays the invite's song)"),
        ("main.js", "const ding = new Audio();", "main.js: uses Audio (the SDK plays the invite's song)"),
    ],
)
def test_a_template_brings_no_audio_of_its_own(tpl, file, code, problem):
    with open(tpl / file, "a", encoding="utf-8") as f:
        f.write(f"\n{code}\n")
    assert problem in registry.validate(tpl)


# --- Fonts and the preview picture ---


def test_bundled_fonts_need_credits(tpl):
    (tpl / "fonts").mkdir()
    (tpl / "fonts" / "caveat.woff2").write_bytes(b"wOF2")
    problems = registry.validate(tpl)
    assert len(problems) == 1 and problems[0].startswith("credits: a bundle that ships fonts")
    with open(tpl / registry.MANIFEST, "a", encoding="utf-8") as manifest:
        manifest.write('\n[[credits]]\nname = "Caveat"\nlicense = "OFL-1.1"\nsource = "the Caveat project"\n')
    assert registry.validate(tpl) == []


def test_a_preview_picture_is_noticed(tpl):
    assert not registry.load(tpl).preview
    (tpl / "preview.webp").write_bytes(b"RIFF")
    assert registry.load(tpl).preview


# --- What the page's policy would refuse, said before a browser does ---


def test_the_entry_page_must_load_the_sdk(tpl):
    page = tpl / "index.html"
    page.write_text(page.read_text().replace('<script src="/sdk/v1/usciamo.js"></script>', ""))
    assert any("must load the SDK" in p for p in registry.validate(tpl))


@pytest.mark.parametrize(
    "markup, problem",
    [
        ("<script>alert(1)</script>", "inline <script>"),
        ('<script type="module">import "./x.js"</script>', "inline <script>"),
        ('<button onclick="go()">Sì</button>', "onclick= attribute"),
        ('<img src="a.png" onError = "x()">', "onerror= attribute"),
        ('<a href="javascript:go()">Sì</a>', "javascript: address"),
    ],
)
def test_markup_the_policy_would_not_run_is_rejected(tpl, markup, problem):
    page = tpl / "index.html"
    page.write_text(page.read_text().replace("</main>", f"{markup}</main>"))
    problems = registry.validate(tpl)
    assert any(p == f"index.html: {problem}" or p.startswith(f"index.html: {problem} ") for p in problems), problems


def test_scripts_from_the_bundle_and_plain_words_pass(tpl):
    page = tpl / "index.html"
    page.write_text(
        page.read_text().replace(
            "</main>", '<script src="extra.js" defer></script><p>Rispondi online, once e solo una volta.</p></main>'
        )
    )
    (tpl / "extra.js").write_text("const one = 1;\n")
    assert registry.validate(tpl) == []


@pytest.mark.parametrize(
    "code, found",
    [
        ('localStorage.setItem("a", 1);', "uses localStorage (keep state in memory)"),
        ("const c = document.cookie;", "uses cookie (keep state in memory)"),
        ('await fetch("data.json");', "uses fetch (talk to the app only through the SDK)"),
        ("new XMLHttpRequest();", "uses XMLHttpRequest (talk to the app only through the SDK)"),
        ('window.open("x.html");', "uses window.open (open no windows)"),
        ('eval("1 + 1");', "uses eval (the page's policy will not run it)"),
    ],
)
def test_code_that_steps_outside_the_sdk_is_rejected(tpl, code, found):
    with open(tpl / "main.js", "a", encoding="utf-8") as script:
        script.write(f"\n{code}\n")
    assert f"main.js: {found}" in registry.validate(tpl)


def test_the_dev_sample_may_hold_addresses_code_may_not(tpl):
    (tpl / "sample.json").write_text('{"song": {"preview_url": "https://audio-ssl.itunes.apple.com/x.m4a"}}')
    assert registry.validate(tpl) == []
    (tpl / "data.json").write_text('{"font": "https://fonts.example/x.woff2"}')
    assert any(p.startswith("data.json: external URL") for p in registry.validate(tpl))


def test_a_bundle_with_file_problems_still_loads_by_its_manifest(tpl):
    # What the dev server needs: the manifest is enough to serve work in progress.
    (tpl / "index.html").write_text("<script>broken()</script>")
    with pytest.raises(registry.TemplateError):
        registry.load(tpl)
    assert registry.load(tpl, files=False).slug == "sample"
    set_manifest(tpl, 'tone = "dolce"', 'tone = "piccante"')
    with pytest.raises(registry.TemplateError):
        registry.load(tpl, files=False)


@pytest.mark.parametrize(
    "old, new, problem",
    [
        ('slug = "sample"', 'slug = "other"', "slug: must match"),
        ("schema = 1", "schema = 2", "schema: must be 1"),
        ('tone = "dolce"', 'tone = "piccante"', "tone: one of"),
        ('version = "1.2.3"', 'version = "1.0"', "version: MAJOR.MINOR.PATCH"),
        ('answers = ["yes", "no"]', 'answers = ["yes"]', "must include both yes and no"),
        ('answers = ["yes", "no"]', 'answers = ["yes", "no", "boh"]', "features.answers"),
        ('authors = ["usciamo"]', "authors = []", "authors:"),
        ("no_gag_limit = 4", "no_gag_limit = 11", "features.no_gag_limit"),
        ("no_gag_limit = 4", "no_gag_limit = true", "features.no_gag_limit"),
        ("gendered_copy = true", 'gendered_copy = "f"', "features.gendered_copy"),
        ("song = true", "song = 1", "features.song"),
    ],
)
def test_manifest_rules(tpl, old, new, problem):
    set_manifest(tpl, old, new)
    problems = registry.validate(tpl)
    assert any(problem in p for p in problems), problems
    with pytest.raises(registry.TemplateError):
        registry.load(tpl)


def test_credits_need_all_fields(tpl):
    (tpl / registry.MANIFEST).write_text(
        (tpl / registry.MANIFEST).read_text(encoding="utf-8")
        + '\n[[credits]]\nname = "Caveat"\nlicense = "OFL-1.1"\n',
        encoding="utf-8",
    )
    assert any("credits[0]" in p for p in registry.validate(tpl))


def test_missing_entry_page(tpl):
    (tpl / "index.html").unlink()
    assert "index.html: missing" in registry.validate(tpl)


def test_external_urls_are_rejected_but_namespaces_pass(tpl):
    (tpl / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    assert registry.validate(tpl) == []
    with open(tpl / "style.css", "a", encoding="utf-8") as f:
        f.write('\n@import url("https://fonts.googleapis.com/css2?family=Caveat");\n')
    assert any("external URL" in p for p in registry.validate(tpl))


def test_file_types_and_sizes(tpl):
    (tpl / "server.py").write_text("print('no')", encoding="utf-8")
    (tpl / "big.png").write_bytes(b"\0" * (registry.MAX_FILE_BYTES + 1))
    problems = registry.validate(tpl)
    assert "server.py: file type not allowed" in problems
    assert any(p.startswith("big.png: larger than") for p in problems)


def test_invalid_templates_are_skipped_not_fatal(tpl, tmp_path):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / registry.MANIFEST).write_text("schema = [", encoding="utf-8")
    assert list(registry.discover([tmp_path])) == ["sample"]


def test_first_folder_wins_a_slug_clash(tpl, tmp_path):
    other = tmp_path / "extra"
    shutil.copytree(tpl, other / "sample")
    found = registry.discover([tpl.parent, other])
    assert found["sample"].path == tpl


def test_cli_new_copies_the_starter(tmp_path, capsys):
    assert cli.main(["templates", "new", "my-template", "--dest", str(tmp_path)]) == 0
    info = registry.load(tmp_path / "my-template")
    assert info.slug == "my-template" and info.name == "My template"
    # The starter's version is the starter's: a copy begins its own count.
    assert info.version == "0.1.0" != registry.load(STARTER).version
    assert cli.main(["templates", "new", "my-template", "--dest", str(tmp_path)]) == 1
    assert cli.main(["templates", "new", "Bad_Slug", "--dest", str(tmp_path)]) == 2


def test_cli_validate_reports_failures(tpl, capsys):
    assert cli.main(["templates", "validate", str(tpl)]) == 0
    (tpl / "index.html").unlink()
    assert cli.main(["templates", "validate", str(tpl)]) == 1
    assert "index.html: missing" in capsys.readouterr().out


def test_cli_list_shows_the_starter(capsys):
    assert cli.main(["templates", "list"]) == 0
    assert "starter" in capsys.readouterr().out
