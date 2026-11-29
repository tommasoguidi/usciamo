# scheduler/runner.py
"""Long-running scheduler container.

Jobs: the nightly SQLite backup, then the removal of expired password reset
links. Answer notifications and invite housekeeping will join them later.
"""

import logging
import time

import schedule

from usciamo.services.backup import backup_database, todays_backup_path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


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


def main():
    logger.info("Scheduler starting.")

    schedule.every().day.at("04:15").do(run_backup)
    schedule.every().day.at("04:30").do(run_purge_reset_links)

    # A container restarted after 04:15 would otherwise skip a day.
    if not todays_backup_path().exists():
        logger.info("No backup for today yet: taking one now.")
        run_backup()

    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == "__main__":
    main()
