"""Saving that a click cannot interrupt.

Streamlit stops a running script at its next st.* call as soon as the user clicks
something. A Recalculate or an Override deletes the old Activity Summary rows and then
inserts the new ones, so a click in between lost the rows that were not inserted yet.

start() runs the work in its own thread, one job per well at a time. The work reports
where it is with stage(), progress(), at(), writing(), warn() and, when it fails,
stage_failed() and put_back(); outside a job these do nothing, so the same functions can be called without one. No st.* calls in here or in
the work itself: the page shows the job (Page/SubPage/SaveStatus.py).

The 15-minute sync in the FastAPI changes the same rows. A job waits until a running sync
of the well is finished, and the sync skips the well while a job runs (PDU_Func/WellLock.py).
"""
import contextvars
import threading
import time

try:
    from PDU_Func import AppLog, WellLock
except Exception:  # PDU_Func not importable as a package
    import AppLog
    import WellLock

# Most syncs take less than 2 minutes. One that has to catch up can take half an hour;
# then the user is told to try again later.
LOCK_WAIT_S = 10 * 60

_LOCK = threading.Lock()
_NEWEST = {}            # wid -> newest Job
_CURRENT = contextvars.ContextVar("pdu_save_job", default=None)


class Busy(Exception):
    """Another job is still saving this well."""

    def __init__(self, job):
        super().__init__(f"well {job.wid} is being saved: {job.title}")
        self.job = job


class Job:
    def __init__(self, wid, title, user="", clear_keys=(), rows=None):
        self.id = AppLog.new_id()       # also the error code shown to the user
        self.wid, self.title, self.user = int(wid), title, user
        self.clear_keys = tuple(clear_keys)     # session keys to drop once the data is saved
        self.rows = rows                # stored rows that are recalculated, only to show their activity
        self.stages = []                # [{"text", "done", "total", "at", "start", "end"}]
        self.messages = []              # warnings for the user
        self.part = ""                  # put before each stage, e.g. "(2/3) "
        self.changed = False            # True once stored data may have been changed
        self.was_put_back = False       # after a failure: the old rows are stored again
        self.failed_stage = None        # the stage that failed, if others came after it
        self.error = None               # text, not the exception: that keeps the DataFrames in memory
        self.started = time.time()
        self._finished = threading.Event()

    @property
    def running(self):
        return not self._finished.is_set()

    def wait(self, timeout=None):
        return self._finished.wait(timeout)

    @property
    def stopped_at(self):
        """The stage that failed."""
        if self.error is None:
            return None
        return self.failed_stage or (self.stages[-1] if self.stages else None)

    def _end_stage(self):
        if self.stages and self.stages[-1]["end"] is None:
            self.stages[-1]["end"] = time.time()


def newest(wid):
    """The running or last finished job of this well, or None."""
    return _NEWEST.get(int(wid))


def start(wid, title, func, user="", clear_keys=(), rows=None):
    """Run func() in its own thread. Raises Busy if this well is already being saved."""
    with _LOCK:
        job = newest(wid)
        if job is not None and job.running:
            raise Busy(job)
        job = _NEWEST[int(wid)] = Job(wid, title, user, clear_keys, rows)
    # not a daemon thread: when the server stops, the save is finished first
    threading.Thread(target=_run, args=(job, func, AppLog.get_context()),
                     name=f"save-{job.wid}-{job.id}", daemon=False).start()
    return job


def _lock_well(job):
    """Wait for the sync of this well, then keep it out. Returns the lock, or None."""
    waited_since = time.monotonic()
    while True:
        try:
            return WellLock.acquire(job.wid, f"a save in the app ({job.title})")
        except WellLock.Busy as busy:
            if time.monotonic() - waited_since > LOCK_WAIT_S:
                raise TimeoutError(f"{busy.by} of this well is still running after {busy.running_for_s // 60} minutes. "
                                   "Please try again later.") from None
            stage(f"Waiting until {busy.by} of this well is finished")
        except OSError as e:
            AppLog.exception("well_lock_unusable", e, folder=WellLock.DIR)
            warn("The automatic sync could not be paused during this save. If rows are double or missing, run "
                 "Recalculate again, and report this message.")
            return None
        time.sleep(1)


def _run(job, func, log_context):
    lock = None
    try:
        AppLog.reset_context(**{**log_context, "page_run_id": log_context.get("run_id"),
                                "run_id": job.id, "wid": job.wid})
        AppLog.event("save_start", title=job.title)
        _CURRENT.set(job)
        lock = _lock_well(job)
        func()
    except BaseException as e:
        job.error = f"{type(e).__name__}: {str(e)[:300]}"
        AppLog.exception("save_failed", e, title=job.title, changed=job.changed,
                         stage=(job.stopped_at or {}).get("text"), put_back=job.was_put_back)
    finally:
        if lock is not None:
            lock.release()
        job._end_stage()
        AppLog.event("save_done", title=job.title, ok=job.error is None,
                     duration_ms=int((time.time() - job.started) * 1000))
        job._finished.set()


# ---- called by the work ---------------------------------------------------------
def part(text):
    """Text before the next stages, for work on several ranges."""
    job = _CURRENT.get()
    if job is not None:
        job.part = text


def stage(text):
    job = _CURRENT.get()
    if job is not None:
        if job.stages and job.stages[-1]["end"] is None and job.stages[-1]["text"] == job.part + text:
            return              # still busy with it, e.g. the same remark for the next row
        job._end_stage()
        job.stages.append({"text": job.part + text, "done": 0, "total": 0, "at": None, "start": time.time(), "end": None})


def progress(done, total):
    job = _CURRENT.get()
    if job is not None and job.stages:
        job.stages[-1].update(done=int(done), total=int(total))


def at(start, end=None, label=None):
    """The hours, or the row starting at start, that the stage is working on now."""
    job = _CURRENT.get()
    if job is not None and job.stages:
        job.stages[-1]["at"] = (start, end, label)


def writing():
    """Call when the stored data is (about to be) changed."""
    job = _CURRENT.get()
    if job is not None:
        job.changed = True


def is_changed():
    job = _CURRENT.get()
    return job is not None and job.changed


def stage_failed():
    """The current stage failed; the stages after this one clean up."""
    job = _CURRENT.get()
    if job is not None and job.stages:
        job.failed_stage = job.stages[-1]


def put_back(was_changed):
    """The stored rows are the old ones again. was_changed: is_changed() before them."""
    job = _CURRENT.get()
    if job is not None:
        job.changed, job.was_put_back = was_changed, True


def warn(text):
    job = _CURRENT.get()
    if job is not None:
        job.messages.append(text)
