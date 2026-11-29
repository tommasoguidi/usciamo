import datetime as dt


def now_utc_naive() -> dt.datetime:
    """Naive-UTC 'now', matching how timestamps read back from SQLite so that
    comparisons never mix aware and naive datetimes."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
