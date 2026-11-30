"""Admin and template command line, for what the web UI cannot do.

On the server:   docker compose exec web usciamo-admin reset-link <username>
In a checkout:   uv run usciamo-admin templates new <slug>
                 uv run usciamo-admin templates dev <slug>
                 uv run usciamo-admin vapid-keys
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

from usciamo.config import EXTRA_TEMPLATES_DIRS, TEMPLATES_DIR, WEBAPP_URL
from usciamo.landing import registry

STARTER = "_starter"


def reset_link(username: str) -> int:
    from usciamo.database.engine import SessionLocal, init_db
    from usciamo.database.models import User
    from usciamo.services import password_reset

    # Same schema setup as the web app, so the command also works on a fresh image.
    init_db()
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            print(f"No user named {username!r}.", file=sys.stderr)
            return 1
        token = password_reset.issue(db, user)
        db.commit()
        print(f"Reset link for {user.username}, valid 72 hours, single use:")
        print(password_reset.reset_url(WEBAPP_URL, token))
        return 0
    finally:
        db.close()


def vapid_keys() -> int:
    """Print a new VAPID key pair for push notifications, as .env lines."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    print(f"VAPID_PUBLIC_KEY={b64(public)}")
    print(f"VAPID_PRIVATE_KEY={b64(private)}")
    return 0


def templates_list() -> int:
    found = registry.discover([TEMPLATES_DIR, *EXTRA_TEMPLATES_DIRS], include_hidden=True)
    if not found:
        print("No valid templates found.")
        return 0
    for info in found.values():
        flag = " (hidden)" if info.hidden else ""
        print(f"{info.slug:<20} {info.version:<8} {info.tone:<10} {info.path}{flag}")
    return 0


def templates_validate(paths: list[str]) -> int:
    """Validate the given template folders, or every folder in the template dirs."""
    if paths:
        folders = [Path(p) for p in paths]
    else:
        folders = [
            f
            for base in (TEMPLATES_DIR, *EXTRA_TEMPLATES_DIRS)
            if base.is_dir()
            for f in sorted(base.iterdir())
            if f.is_dir() and not f.name.startswith(".")
        ]
    failed = 0
    for folder in folders:
        problems = registry.validate(folder)
        if problems:
            failed += 1
            print(f"FAIL {folder}")
            for p in problems:
                print(f"     {p}")
        else:
            print(f"ok   {folder}")
    return 1 if failed else 0


def templates_new(slug: str, dest: str | None) -> int:
    """Copy the starter into a new template folder, stamp its slug and start
    its own version count."""
    if not registry.SLUG_RE.match(slug):
        print("The slug takes lowercase letters, digits and dashes (2 to 40).", file=sys.stderr)
        return 2
    starter = TEMPLATES_DIR / STARTER
    target = Path(dest or TEMPLATES_DIR) / slug
    if target.exists():
        print(f"{target} already exists.", file=sys.stderr)
        return 1
    shutil.copytree(starter, target)
    manifest = target / registry.MANIFEST
    text = (
        manifest.read_text(encoding="utf-8")
        .replace('slug = "starter"', f'slug = "{slug}"', 1)
        .replace('name = "Starter"', f'name = "{slug.replace("-", " ").capitalize()}"', 1)
    )
    manifest.write_text(
        re.sub(r'^version = ".*"$', 'version = "0.1.0"', text, count=1, flags=re.MULTILINE), encoding="utf-8"
    )
    print(f"Created {target}. Edit template.toml, then: usciamo-admin templates validate {target}")
    return 0


def _template_folder(name: str) -> Path | None:
    """A template by path, or by slug in the template folders. Found by folder
    name, not through the registry: a bundle under work may not validate yet."""
    if Path(name).is_dir():
        return Path(name)
    for base in (TEMPLATES_DIR, *EXTRA_TEMPLATES_DIRS):
        for candidate in (base / name, base / f"_{name}"):
            if candidate.is_dir():
                return candidate
    return None


def templates_dev(name: str, port: int, host: str, sample: str | None) -> int:
    """Serve one template with sample data, to work on it in a browser."""
    from usciamo.landing import devserver

    folder = _template_folder(name)
    if folder is None:
        print(f"No template folder for {name!r}.", file=sys.stderr)
        return 1
    return devserver.run(folder, port, host=host, sample=Path(sample) if sample else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="usciamo-admin", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser(
        "reset-link",
        help="print a password reset link for a user (also the way back in for a locked-out admin)",
    )
    cmd.add_argument("username")
    commands.add_parser(
        "vapid-keys",
        help="print a new key pair for push notifications, to paste into .env (once: "
        "a new pair cuts off every device subscribed so far)",
    )

    tpl = commands.add_parser("templates", help="list, validate or create invite templates")
    tpl_commands = tpl.add_subparsers(dest="templates_command", required=True)
    tpl_commands.add_parser("list", help="the valid templates the app would offer")
    cmd = tpl_commands.add_parser("validate", help="check template folders against the rules")
    cmd.add_argument("paths", nargs="*", help="template folders (default: all)")
    cmd = tpl_commands.add_parser("new", help="start a template from the starter")
    cmd.add_argument("slug")
    cmd.add_argument("--dest", help="parent folder (default: the templates dir)")
    cmd = tpl_commands.add_parser("dev", help="serve a template with sample data, to work on it")
    cmd.add_argument("template", help="a slug, or the path of a template folder")
    cmd.add_argument("--port", type=int, default=8010)
    cmd.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to open it from a phone on the same network")
    cmd.add_argument("--sample", help="a file of invite data to use instead of the built-in sample")

    args = parser.parse_args(argv)
    if args.command == "reset-link":
        return reset_link(args.username)
    if args.command == "vapid-keys":
        return vapid_keys()
    if args.templates_command == "list":
        return templates_list()
    if args.templates_command == "validate":
        return templates_validate(args.paths)
    if args.templates_command == "dev":
        return templates_dev(args.template, args.port, args.host, args.sample)
    return templates_new(args.slug, args.dest)


if __name__ == "__main__":
    sys.exit(main())
