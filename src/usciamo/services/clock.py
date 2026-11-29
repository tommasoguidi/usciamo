import datetime as dt


def now_utc_naive() -> dt.datetime:
    """Naive-UTC 'now', matching how timestamps read back from SQLite so that
    comparisons never mix aware and naive datetimes."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def today_local() -> dt.date:
    """Today on the calendar the creators live by: the process timezone, which
    docker compose pins to Europe/Rome. Invite dates are wall dates, compared
    with this and never with UTC."""
    return dt.datetime.now().date()
