"""One program at a time may change the Activity Summary of a well.

The 15-minute sync (FastAPI, Streamlit_App_v3/API) and a save in the app (Recalculate,
Override, Remarks) both delete stored rows and write new ones. They are separate
programs in separate containers, so a lock in memory is not enough: at the same time
they left duplicate rows, or the sync wrote back what an override had just changed.

acquire() locks a small file per well in Streamlit_App_v3/Data/WellLock, the folder
that both containers get from the same server disk. The operating system holds the lock,
so it is free again when a program stops or crashes. The files stay there when nothing
is locked; do not delete them while the app or the FastAPI is running.

This file must be the same in Streamlit_App_v3 and Streamlit_App_v4.
"""
import json
import os
import threading
import time

try:
    import fcntl
except ImportError:         # Windows
    fcntl = None
    import msvcrt

_APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The FastAPI container only has Streamlit_App_v3, so its folder is the shared one
_SHARED = _APP if os.path.exists(os.path.join(_APP, "API", "main_API.py")) else \
    os.path.join(os.path.dirname(_APP), "Streamlit_App_v3")
DIR = os.environ.get("PDU_WELL_LOCK_DIR") or os.path.join(_SHARED, "Data", "WellLock")

_INFO_SIZE = 300            # bytes at the start of the file: who holds the lock
_LOCK_AT = 1 << 20          # Windows locks this byte, so others can still read the info


class Busy(Exception):
    """Another program is changing this well."""

    def __init__(self, wid, holder):
        self.wid = int(wid)
        self.by = holder.get("by") or "another save"
        self.running_for_s = int(max(time.time() - holder["since"], 0)) if "since" in holder else 0
        super().__init__(f"well {self.wid}: {self.by} is running for {self.running_for_s} s")


class Lock:
    def __init__(self, fd):
        self._fd, self._guard = fd, threading.Lock()

    def release(self):
        """May be called more than once."""
        with self._guard:
            fd, self._fd = self._fd, None
        if fd is not None:
            try:
                _write_info(fd, {})
                _unlock(fd)
            except OSError:
                pass                # closing the file frees the lock too
            finally:
                os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def _try_lock(fd):
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            os.lseek(fd, _LOCK_AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return True
    except (BlockingIOError, PermissionError):
        return False


def _unlock(fd):
    if fcntl:
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        os.lseek(fd, _LOCK_AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _write_info(fd, info):
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, json.dumps(info).encode("ascii").ljust(_INFO_SIZE))


def _read_info(fd):
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        return json.loads(os.read(fd, _INFO_SIZE) or b"{}")
    except ValueError:
        return {}


def _open(wid):
    # Not makedirs: without the Data folder of v3 the lock would be in a folder nobody
    # else looks at, and that has to be noticed.
    if not os.path.isdir(DIR):
        try:
            os.mkdir(DIR)
        except FileExistsError:
            pass
    return os.open(os.path.join(DIR, f"wid_{int(wid)}.lock"), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)


def acquire(wid, by):
    """Lock the well, without waiting. by: who is working on it, shown to others, so no
    user names. Raises Busy, or OSError if the lock folder cannot be used."""
    fd = _open(wid)
    try:
        if not _try_lock(fd):
            raise Busy(wid, _read_info(fd))
        _write_info(fd, {"by": by[:100], "since": time.time()})
    except BaseException:
        os.close(fd)
        raise
    return Lock(fd)


def held():
    """The wells that are locked now, by any program: {wid: {"by", "running_for_s"}}."""
    found = {}
    for name in sorted(os.listdir(DIR)) if os.path.isdir(DIR) else []:
        if not (name.startswith("wid_") and name.endswith(".lock")):
            continue
        fd = _open(name[4:-5])
        try:
            # Info can also be left over from a crash, so check. Free wells have none
            # and are not touched.
            info = _read_info(fd)
            if info:
                if _try_lock(fd):
                    _unlock(fd)
                else:
                    busy = Busy(name[4:-5], info)
                    found[busy.wid] = {"by": busy.by, "running_for_s": busy.running_for_s}
        finally:
            os.close(fd)
    return found
