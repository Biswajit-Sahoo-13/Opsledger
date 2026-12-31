"""Records what each step did and how long it took, for the Trace view."""

import time
from contextlib import contextmanager


@contextmanager
def timed(trace, step, **details):
    entry = {"step": step, **details}
    trace.append(entry)
    started = time.perf_counter()
    try:
        yield entry
    except Exception as error:
        entry["error"] = str(error)
        raise
    finally:
        entry["ms"] = round((time.perf_counter() - started) * 1000)
