"""Invite templates: the starter is valid, the rules catch broken bundles, and
the CLI creates, lists and validates templates."""

import shutil
from pathlib import Path

import pytest

from usciamo import cli
from usciamo.config import TEMPLATES_DIR
from usciamo.landing import registry

STARTER = TEMPLATES_DIR / "_starter"


@pytest.fixture
def tpl(tmp_path) -> Path:
    """A valid template folder named "sample", copied from the starter."""
    folder = tmp_path / "sample"
    shutil.copytree(STARTER, folder)
    manifest = folder / registry.MANIFEST
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('slug = "starter"', 'slug = "sample"'),
        encoding="utf-8",
    )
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


def test_starter_is_hidden_from_creators():
    assert "starter" not in registry.discover([TEMPLATES_DIR])
    info = registry.discover([TEMPLATES_DIR], include_hidden=True)["starter"]
    assert info.hidden and info.answers == ("yes", "no") and info.no_gag_limit == 4
    assert info.gendered_copy


def test_copy_of_the_starter_loads(tpl):
    info = registry.load(tpl)
    assert info.slug == "sample" and not info.hidden
    assert registry.discover([tpl.parent]) == {"sample": info}


def test_gendered_copy_is_off_unless_declared(tpl):
    set_manifest(tpl, "gendered_copy = true", "")
    assert not registry.load(tpl).gendered_copy


@pytest.mark.parametrize(
    "old, new, problem",
    [
        ('slug = "sample"', 'slug = "other"', "slug: must match"),
        ("schema = 1", "schema = 2", "schema: must be 1"),
        ('tone = "dolce"', 'tone = "piccante"', "tone: one of"),
        ('version = "0.3.0"', 'version = "1.0"', "version: MAJOR.MINOR.PATCH"),
        ('answers = ["yes", "no"]', 'answers = ["yes"]', "must include both yes and no"),
        ('answers = ["yes", "no"]', 'answers = ["yes", "no", "boh"]', "features.answers"),
        ('authors = ["usciamo"]', "authors = []", "authors:"),
        ("no_gag_limit = 4", "no_gag_limit = 11", "features.no_gag_limit"),
        ("no_gag_limit = 4", "no_gag_limit = true", "features.no_gag_limit"),
        ("gendered_copy = true", 'gendered_copy = "f"', "features.gendered_copy"),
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
