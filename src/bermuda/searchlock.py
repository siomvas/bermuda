"""One lock for all Bermuda programs on this computer: the command line, the GUI and the MCP server.

Only one search at a time can send requests to Google. Two searches from the same IP address at the
same time make a rate limit ("Verifying…" bot checks) more probable. Each program does only one search
at a time, but the programs do not know about each other. Thus they all use this lock.

The lock is the file ``search.lock`` next to the page cache (``~/.cache/bermuda/search.lock``, or
``$XDG_CACHE_HOME/bermuda/search.lock``). It does not move with ``--cache-file``. A search takes the lock
before its first request to Google, and it releases the lock at the end. A search that reads only the
cache does not take it. The estimate and ``--plan`` never take it.

The operating system keeps the lock (``fcntl.flock`` on Linux and macOS, ``msvcrt.locking`` on
Windows), not the file. When a process stops, also after a crash or ``kill -9``, the operating system
releases its lock. Thus a lock from a process that stopped does not block a search. The file contains
the owner of the lock: the program, the process ID and the time at which it took the lock. A search
that cannot get the lock shows this owner.
"""

from __future__ import annotations

import errno
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .cache import default_cache_path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

RETRY_SECONDS = 0.25
"""A search tries again for this time before it stops. Another program can examine the lock for a very short time."""

_WINDOWS_LOCK_BYTE = 1 << 20
"""On Windows, Bermuda locks this byte, after the owner text. Other processes cannot read a locked byte."""

_UNKNOWN = "an unknown program"

_program = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "python"


def set_program(name: str) -> None:
    """Set the program name in the lock file, for example "bermuda-gui". Each entry point calls this function."""
    global _program
    _program = name


def default_lock_path() -> Path:
    return default_cache_path().parent / "search.lock"


@dataclass(frozen=True)
class Owner:
    """The search that has the lock."""

    program: str
    pid: int | None
    started: float | None  # The time (time.time()) at which the search took the lock.

    @property
    def this_process(self) -> bool:
        return self.pid == os.getpid()

    def describe(self) -> str:
        """Return a short text, for example "bermuda-gui (process 4242), started at 14:05"."""
        text = f"{self.program} (process {self.pid})" if self.pid else self.program
        if self.started:
            when = datetime.fromtimestamp(self.started)
            text += (
                f", started at {when:%H:%M}"
                if when.date() == datetime.now().date()
                else f", started {when:%d %b %H:%M}"
            )
        return text

    def to_json(self) -> str:
        return json.dumps({"program": self.program, "pid": self.pid, "started": self.started})

    @classmethod
    def from_json(cls, text: str) -> Owner:
        """Read the owner from the lock file. If the text is not complete, return an unknown owner."""
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return cls(_UNKNOWN, None, None)
        pid, started = data.get("pid"), data.get("started")
        return cls(
            str(data.get("program") or _UNKNOWN),
            pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
            float(started) if isinstance(started, (int, float)) and not isinstance(started, bool) else None,
        )


class SearchBusy(Exception):
    """A different search has the lock. That search sends requests to Google at this time."""

    def __init__(self, owner: Owner):
        self.owner = owner
        if owner.this_process:
            text = "The previous search in this program did not stop yet. Wait some seconds, and then start the search again."
        else:
            text = (
                f"A different Bermuda search sends requests to Google at this time: {owner.describe()}. "
                "Only one search at a time can send requests from this computer. "
                "Wait until that search ends, and then start this search again."
            )
        super().__init__(text)


# --------------------------------------------------------------------------- the operating system


def _open(path: Path, create: bool) -> int:
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | (os.O_CREAT if create else 0)
    return os.open(path, flags, 0o600)  # Python does not give this descriptor to child processes.


if sys.platform == "win32":

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLOCK):
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _read_owner(fd: int) -> Owner:
    os.lseek(fd, 0, os.SEEK_SET)
    return Owner.from_json(os.read(fd, 4096).decode("utf-8", "replace"))


# --------------------------------------------------------------------------- the lock


class SearchLock:
    """The lock of one search. ``acquire`` does not wait for the end of a different search.

    The worker threads of a search can all call ``acquire``: the first call takes the lock, and
    the next calls do nothing.
    """

    def __init__(self, path: Path | None = None):
        self.path = path or default_lock_path()
        self._fd: int | None = None
        self._mutex = threading.Lock()

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        """Take the lock, and write the owner into the file. Raise SearchBusy if a different search has it."""
        with self._mutex:
            if self._fd is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = _open(self.path, create=True)
            try:
                deadline = time.monotonic() + RETRY_SECONDS
                while not _try_lock(fd):
                    if time.monotonic() >= deadline:
                        raise SearchBusy(_read_owner(fd))
                    time.sleep(0.05)
                owner = Owner(_program, os.getpid(), time.time())
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, owner.to_json().encode())
            except BaseException:
                os.close(fd)  # This also releases the lock, if this call took it.
                raise
            self._fd = fd

    def release(self) -> None:
        """Release the lock, and remove the owner from the file. If this search does not have the lock, do nothing."""
        with self._mutex:
            fd, self._fd = self._fd, None
            if fd is None:
                return
            try:
                os.ftruncate(fd, 0)
                _unlock(fd)
            finally:
                os.close(fd)

    def __enter__(self) -> SearchLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


_OWNER_ATTEMPTS = 3  # For a file without an owner: examine the lock 3 times, with 0.05 s between them.


def current_owner(path: Path | None = None) -> Owner | None:
    """Return the owner of the lock, or None if no search has it. This function does not keep the lock.

    The file of a process that stopped can still contain its owner. This function ignores that text,
    because the operating system released the lock of that process.

    A file without an owner can have a lock for a very short time: the owner took the lock and did not
    write the file yet, or the owner removed its text and did not release the lock yet. Thus, for a file
    without an owner, this function waits a short time and then examines the lock again.
    """
    try:
        fd = _open(path or default_lock_path(), create=False)
    except FileNotFoundError:
        return None
    try:
        owner = None
        for attempt in range(_OWNER_ATTEMPTS):
            if attempt:
                time.sleep(0.05)
            if _try_lock(fd):
                _unlock(fd)
                return None
            owner = _read_owner(fd)
            if owner.pid is not None:
                break
        return owner
    finally:
        os.close(fd)
