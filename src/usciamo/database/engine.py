# database/engine.py
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

from usciamo.config import DATABASE_URL

# SQLite needs check_same_thread=False when sessions cross threads (uvicorn workers,
# scheduler). A pure in-memory URL ("sqlite://", used by tests) additionally needs
# StaticPool so every session shares the single connection that holds the data.
connect_args = {}
engine_kwargs = {}
if "sqlite" in DATABASE_URL:
    connect_args["check_same_thread"] = False
    if DATABASE_URL in ("sqlite://", "sqlite:///:memory:"):
        engine_kwargs["poolclass"] = StaticPool

engine = create_engine(DATABASE_URL, connect_args=connect_args, echo=False, **engine_kwargs)

# WAL journal mode: needed because web and scheduler containers share one SQLite file.
if "sqlite" in DATABASE_URL:

    @event.listens_for(engine, "connect")
    def _set_sqlite_wal(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def init_db():
    """Create tables, apply migrations, seed the admin. Called at webapp startup."""
    import usciamo.database.models  # noqa: F401  (register models with Base.metadata)

    Base.metadata.create_all(bind=engine)
    _run_migrations()
    seed_admin()


def _run_migrations():
    """Hand-rolled idempotent migrations, as in poghiamo: inspect the schema and
    ALTER what is missing, one numbered block per change. create_all already
    builds new tables, so only new columns on existing tables need a block here."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)

    # 1. invite_responses.accepted_at: the creator's yes to a recipient's proposal.
    if "accepted_at" not in {c["name"] for c in inspector.get_columns("invite_responses")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE invite_responses ADD COLUMN accepted_at DATETIME"))

    # 2. invites.song_*: the song an invite plays.
    present = {c["name"] for c in inspector.get_columns("invites")}
    songs = {
        "song_track_id": "INTEGER",
        "song_title": "VARCHAR",
        "song_artist": "VARCHAR",
        "song_preview_url": "VARCHAR",
        "song_store_url": "VARCHAR",
    }
    with engine.begin() as connection:
        for column, kind in songs.items():
            if column not in present:
                connection.execute(text(f"ALTER TABLE invites ADD COLUMN {column} {kind}"))

    # 3. users.notify_*: which notifications a creator wants. On for everyone:
    # nothing is sent until a device subscribes.
    present = {c["name"] for c in inspector.get_columns("users")}
    with engine.begin() as connection:
        for column in ("notify_opened", "notify_answered"):
            if column not in present:
                connection.execute(
                    text(f"ALTER TABLE users ADD COLUMN {column} BOOLEAN NOT NULL DEFAULT 1")
                )

    # 4. One device per invite: the key of the browser that holds it, the last
    # time another one was turned away, and the switch for hearing about it.
    # Invites published before this are tied by whoever opens them next.
    present = {c["name"] for c in inspector.get_columns("invites")}
    devices = {"device_key_hash": "VARCHAR", "turned_away_at": "DATETIME"}
    with engine.begin() as connection:
        for column, kind in devices.items():
            if column not in present:
                connection.execute(text(f"ALTER TABLE invites ADD COLUMN {column} {kind}"))
        if "notify_turned_away" not in {c["name"] for c in inspector.get_columns("users")}:
            connection.execute(
                text("ALTER TABLE users ADD COLUMN notify_turned_away BOOLEAN NOT NULL DEFAULT 1")
            )

    # 5. invites.last_opened_at: the latest opening, which tells a new visit
    # from a reload. Empty for invites opened before this: the first opening
    # stands in for it.
    if "last_opened_at" not in present:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE invites ADD COLUMN last_opened_at DATETIME"))


def seed_admin():
    """Bootstrap the admin account from ADMIN_USERNAME / ADMIN_PASSWORD.

    The password is applied only at CREATION: re-applying it on every boot would
    silently revert in-app password changes. A forgotten admin password is
    recovered with `usciamo-admin reset-link` on the server.
    """
    import logging

    from usciamo.config import ADMIN_PASSWORD, ADMIN_USERNAME
    from usciamo.database.models import User
    from usciamo.webapp.auth import hash_password

    logger = logging.getLogger(__name__)
    if not ADMIN_USERNAME or not ADMIN_PASSWORD:
        return

    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == ADMIN_USERNAME).first()
        if admin is None:
            admin = User(
                username=ADMIN_USERNAME,
                hashed_password=hash_password(ADMIN_PASSWORD),
                is_admin=True,
            )
            db.add(admin)
            logger.info(f"Admin user '{ADMIN_USERNAME}' created.")
        elif not admin.is_admin:
            admin.is_admin = True
            logger.info(f"User '{ADMIN_USERNAME}' promoted to admin.")
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Admin seeding failed: {e}", exc_info=True)
    finally:
        db.close()


def get_db():
    """Yield a session and always close it (FastAPI dependency)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
