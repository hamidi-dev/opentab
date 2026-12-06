"""Pin the showcase's clock to the end of its synthetic history.

The fixture is a fixed year (dev/fixtures/showcase/generate.py) ending just after the
hero session. Seen from the real date, Home's today, last 30 days and Now would be
empty, so the app starts at that moment instead and time runs on from there. Call
pin() before OpenTab is imported: modules bind `from datetime import datetime` on import.
"""

import datetime as _dt
import time

# 2026-10-07 15:30 UTC (17:30 in Berlin): the generator ends its last five sessions
# minutes before this (dev/fixtures/showcase/generate.py SHOWCASE_NOW).
SHOWCASE_NOW = 1791387000


def pin(epoch: float = SHOWCASE_NOW) -> None:
    offset = float(epoch) - time.time()
    real_time, real_ns = time.time, time.time_ns
    time.time = lambda: real_time() + offset
    time.time_ns = lambda: real_ns() + int(offset * 1e9)

    class datetime(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(time.time(), tz)

        @classmethod
        def today(cls):
            return cls.fromtimestamp(time.time())

    class date(_dt.date):
        @classmethod
        def today(cls):
            return cls.fromtimestamp(time.time())

    # Pickles and reprs name the stdlib classes, so caches stay readable unpinned.
    datetime.__module__ = date.__module__ = "datetime"
    datetime.__qualname__, date.__qualname__ = "datetime", "date"
    _dt.datetime, _dt.date = datetime, date
