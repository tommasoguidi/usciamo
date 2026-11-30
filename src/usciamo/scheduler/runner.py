# scheduler/runner.py
"""Long-running scheduler container.

Jobs: the nightly SQLite backup, the removal of expired password reset links,
a check that the songs of the invites still waiting for an answer can still be
played, and, every few seconds, the notifications owed to creators ("opened",
"answered"), which the web container only notes down.
"""

import logging
import time

import schedule

from usciamo.services.backup import backup_database, database_path, todays_backup_path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

NOTIFY_EVERY_SECONDS = 10


def run_backup():
    try:
        backup_database()
    except Exception as e:
        logger.error(f"Backup failed: {e}", exc_info=True)


def run_purge_reset_links():
    """The privacy notice promises reset links are gone after 72 hours, also the
    ones nobody used."""
    from usciamo.database.engine import SessionLocal
    from usciamo.services import password_reset

    db = SessionLocal()
    try:
        removed = password_reset.purge_expired(db)
        db.commit()
        if removed:
            logger.info(f"Removed {removed} expired password reset link(s).")
    except Exception as e:
        db.rollback()
        logger.error(f"Nightly cleanup failed: {e}", exc_info=True)
    finally:
        db.close()


def run_check_songs():
    """Apple moves a clip now and then. Before a recipient finds a silent
    invite, ask whether each waiting invite's clip still answers, and look the
    song up again by its id when it does not."""
    from usciamo.database.engine import SessionLocal
    from usciamo.services import invites, songs

    db = SessionLocal()
    try:
        fixed = lost = 0
        for invite in invites.with_song_to_check(db):
            if songs.still_plays(invite.song_preview_url) is not False:
                continue
            try:
                song = songs.lookup(invite.song_track_id)
            except songs.SongError:
                # Apple is not answering: tomorrow night will do.
                break
            if song is None:
                # The song left the store: its player hides itself, the invite works.
                lost += 1
            elif invites.refresh_song(invite, song):
                fixed += 1
            # A handful of invites, one unhurried call each.
            time.sleep(1)
        db.commit()
        if fixed or lost:
            logger.info(f"Songs: {fixed} clip(s) found again, {lost} no longer in the store.")
    except Exception as e:
        db.rollback()
        logger.error(f"Song check failed: {e}", exc_info=True)
    finally:
        db.close()


def run_notifications():
    """Deliver the notifications the web container noted (services.notifications)."""
    from usciamo.database.engine import SessionLocal
    from usciamo.services import notifications

    db = SessionLocal()
    try:
        sent = notifications.send_pending(db)
        db.commit()
        if sent:
            logger.info(f"Sent {sent} notification(s).")
    except Exception as e:
        db.rollback()
        logger.error(f"Notifications failed: {e}", exc_info=True)
    finally:
        db.close()


def wait_for_database(seconds: int = 60) -> None:
    """On a fresh install this container starts a moment before the web one has
    created the database: give it time, or the first backup finds nothing."""
    path = database_path()
    if path is None:
        return
    for _ in range(seconds):
        if path.exists():
            return
        time.sleep(1)
    logger.warning(f"No database at {path} after {seconds} s: is the web container running?")


def main():
    logger.info("Scheduler starting.")
    wait_for_database()

    schedule.every().day.at("04:15").do(run_backup)
    schedule.every().day.at("04:30").do(run_purge_reset_links)
    schedule.every().day.at("04:45").do(run_check_songs)

    from usciamo.services import notifications

    if notifications.configured():
        # A creator is waiting for these: seconds, not minutes.
        schedule.every(NOTIFY_EVERY_SECONDS).seconds.do(run_notifications)
    else:
        logger.info("Notifications are off: no VAPID keys (or no subject) in the environment.")

    # A container restarted after 04:15 would otherwise skip a day.
    if not todays_backup_path().exists():
        logger.info("No backup for today yet: taking one now.")
        run_backup()

    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == "__main__":
    main()
