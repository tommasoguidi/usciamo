"""Invite templates: discovery and validation of the bundles under templates/.

A template is a folder holding a manifest (template.toml) and a static bundle
(index.html plus its own CSS, JS, images and fonts). The rules checked here are
the ones templates/README.md states; keep the two in sync.

Folders whose name starts with "_" (the starter) are never offered to creators,
but they validate like any other.
"""

from __future__ import annotations

import hashlib
import logging
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MANIFEST = "template.toml"
ENTRY = "index.html"
SCHEMA_VERSION = 1

TONES = ("scherzoso", "dolce", "formale")
ANSWERS = ("yes", "no", "maybe")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

# Static files only: no server-side code, no archives, no media we cannot vet.
ALLOWED_SUFFIXES = {
    ".html", ".css", ".js", ".json", ".svg",
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".woff2", ".woff", ".ttf", ".otf",
    ".toml", ".md", ".txt",
}
TEXT_SUFFIXES = {".html", ".css", ".js", ".json", ".svg"}
MAX_FILE_BYTES = 1024 * 1024
MAX_BUNDLE_BYTES = 3 * 1024 * 1024
# Dodges a No may take before it must work: the gag is a joke, not a wall.
MAX_NO_GAG_LIMIT = 10

# A template loads nothing from the network (its sandbox forbids it anyway), so
# any absolute URL in its code is a mistake. XML namespaces are identifiers,
# not fetches, and are the only exception.
_URL_RE = re.compile(r"https?://[^\s\"'<>)]+")
_NAMESPACES = (
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "http://www.w3.org/1999/xhtml",
    "http://www.w3.org/XML/1998/namespace",
)


class TemplateError(ValueError):
    """A template that cannot be loaded; args[0] lists the problems."""


@dataclass(frozen=True)
class Credit:
    """A third-party asset bundled in a template (typically a font)."""

    name: str
    license: str
    source: str


@dataclass(frozen=True)
class TemplateInfo:
    slug: str
    name: str
    description: str
    tone: str
    version: str
    license: str
    authors: tuple[str, ...]
    answers: tuple[str, ...]
    no_gag_limit: int  # 0 = the No works at once
    gendered_copy: bool  # the copy declines words by the recipient's gender
    credits: tuple[Credit, ...]
    path: Path
    # Content hash of the bundle: part of its files' URLs, so that they can be
    # cached for good and a changed template is fetched anew.
    revision: str = ""

    @property
    def hidden(self) -> bool:
        return self.path.name.startswith("_")


def _expected_slug(folder: Path) -> str:
    return folder.name.removeprefix("_")


def _check_manifest(data: dict, folder: Path) -> list[str]:
    problems: list[str] = []

    def text(key: str, *, max_len: int = 200) -> str | None:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{key}: required, a non-empty string")
            return None
        if len(value) > max_len:
            problems.append(f"{key}: at most {max_len} characters")
        return value

    if data.get("schema") != SCHEMA_VERSION:
        problems.append(f"schema: must be {SCHEMA_VERSION}")
    slug = text("slug", max_len=40)
    if slug is not None:
        if not SLUG_RE.match(slug):
            problems.append("slug: lowercase letters, digits and dashes, 2 to 40 characters")
        elif slug != _expected_slug(folder):
            problems.append(f"slug: must match the folder name ({folder.name!r})")
    text("name", max_len=40)
    text("description")
    tone = text("tone", max_len=20)
    if tone is not None and tone not in TONES:
        problems.append(f"tone: one of {', '.join(TONES)}")
    version = text("version", max_len=20)
    if version is not None and not VERSION_RE.match(version):
        problems.append("version: MAJOR.MINOR.PATCH")
    text("license", max_len=40)
    authors = data.get("authors")
    if not isinstance(authors, list) or not authors or not all(
        isinstance(a, str) and a.strip() for a in authors
    ):
        problems.append("authors: a non-empty list of names")

    features = data.get("features", {})
    if not isinstance(features, dict):
        problems.append("features: must be a table")
        features = {}
    answers = features.get("answers", ["yes", "no"])
    if (
        not isinstance(answers, list)
        or not answers
        or any(a not in ANSWERS for a in answers)
        or len(set(answers)) != len(answers)
    ):
        problems.append(f"features.answers: a list drawn from {', '.join(ANSWERS)}")
    elif "yes" not in answers or "no" not in answers:
        # A template without a real No would make the answer meaningless.
        problems.append("features.answers: must include both yes and no")
    limit = features.get("no_gag_limit", 0)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= MAX_NO_GAG_LIMIT:
        problems.append(f"features.no_gag_limit: a whole number from 0 (no gag) to {MAX_NO_GAG_LIMIT}")
    if not isinstance(features.get("gendered_copy", False), bool):
        problems.append("features.gendered_copy: true or false")

    credits = data.get("credits", [])
    if not isinstance(credits, list):
        problems.append("credits: must be an array of tables")
    else:
        for i, credit in enumerate(credits):
            if not isinstance(credit, dict) or not all(
                isinstance(credit.get(k), str) and credit.get(k).strip()
                for k in ("name", "license", "source")
            ):
                problems.append(f"credits[{i}]: name, license and source are required")
    return problems


def _check_files(folder: Path) -> list[str]:
    problems: list[str] = []
    if not (folder / ENTRY).is_file():
        problems.append(f"{ENTRY}: missing")
    total = 0
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            problems.append(f"{rel}: symlinks are not allowed")
            continue
        if path.is_dir():
            continue
        if path.name.startswith(".") or path.suffix.lower() not in ALLOWED_SUFFIXES:
            problems.append(f"{rel}: file type not allowed")
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            problems.append(f"{rel}: larger than {MAX_FILE_BYTES // 1024} KB")
        if path.suffix.lower() in TEXT_SUFFIXES:
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                problems.append(f"{rel}: not UTF-8 text")
                continue
            for url in _URL_RE.findall(content):
                if not url.startswith(_NAMESPACES):
                    problems.append(f"{rel}: external URL {url!r} (bundle every asset locally)")
    if total > MAX_BUNDLE_BYTES:
        problems.append(f"bundle: larger than {MAX_BUNDLE_BYTES // (1024 * 1024)} MB in total")
    return problems


def _revision(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def validate(folder: Path) -> list[str]:
    """Every problem with the template in this folder; empty means valid."""
    manifest = folder / MANIFEST
    if not manifest.is_file():
        return [f"{MANIFEST}: missing"]
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        return [f"{MANIFEST}: not valid TOML ({e})"]
    return _check_manifest(data, folder) + _check_files(folder)


def load(folder: Path) -> TemplateInfo:
    """The template in this folder, or TemplateError listing what is wrong."""
    problems = validate(folder)
    if problems:
        raise TemplateError(problems)
    data = tomllib.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    features = data.get("features", {})
    return TemplateInfo(
        slug=data["slug"],
        name=data["name"],
        description=data["description"],
        tone=data["tone"],
        version=data["version"],
        license=data["license"],
        authors=tuple(data["authors"]),
        answers=tuple(features.get("answers", ["yes", "no"])),
        no_gag_limit=features.get("no_gag_limit", 0),
        gendered_copy=features.get("gendered_copy", False),
        credits=tuple(Credit(**c) for c in data.get("credits", [])),
        path=folder,
        revision=_revision(folder),
    )


def discover(dirs: list[Path], *, include_hidden: bool = False) -> dict[str, TemplateInfo]:
    """Valid templates found in these folders, by slug. The first folder wins a
    slug clash, so private extra folders cannot shadow the repo's templates;
    invalid templates are logged and skipped, never fatal."""
    found: dict[str, TemplateInfo] = {}
    for base in dirs:
        if not base.is_dir():
            continue
        for folder in sorted(p for p in base.iterdir() if p.is_dir()):
            if folder.name.startswith(".") or not (folder / MANIFEST).exists():
                continue
            if folder.name.startswith("_") and not include_hidden:
                continue
            try:
                info = load(folder)
            except TemplateError as e:
                logger.warning(f"Template {folder} skipped: {'; '.join(e.args[0])}")
                continue
            if info.slug in found:
                logger.warning(f"Template {folder} skipped: slug {info.slug!r} already taken")
                continue
            found[info.slug] = info
    return found
