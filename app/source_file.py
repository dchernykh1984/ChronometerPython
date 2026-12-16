"""The sidecar the chronometer writes beside its results file and its groups file.

Spec 004, research R3: the device's id, its priority, its stream and, for the results
file, its point, as the protocol generator's contract reads them (FinishProtocol-
GeneratorPython, specs/002-source-priorities/contracts/local-sources.md), so that a
meeting run from local files or FTP has priorities as one run through the site has.
The sidecar is a file of its own: writing it never touches a results file, and a
crossing never waits for it (constitution II, III).

One writer thread writes them, the latest request for each file, one file at a time:
two writes never share ``write_in_one_step``'s temporary name, and an older write never
lands last. It is a plain daemon thread, not a ``QThread``: a write stuck in the system
on a dead stick neither keeps the process alive nor aborts it at close.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

from app.results_file import write_in_one_step

CROSSINGS = "crossings"
GROUPS = "groups"
# The generator's contract: at most this long, with no "#" and no line break.
_DEVICE_ID_MAX = 64
RETRY_S = 2.0  # a failed write tried again, as a backup is
CLOSE_WAIT_S = 2.0  # the most a close waits for the last tries


def text(device_id: str, priority: int, stream: str, point: int | None = None) -> str:
    """The sidecar's ``key=value`` lines. A device id the judge cleared names none:
    the generator then names the device by its folder."""
    device = "".join(device_id.splitlines()).replace("#", "")[:_DEVICE_ID_MAX]
    lines = [f"device_id={device}"] if device else []
    lines += [f"priority={priority}", f"stream={stream}"]
    if point is not None:
        lines.append(f"point={point}")
    return "".join(f"{line}\n" for line in lines)


def _holds(path: Path, content: str) -> bool:
    """The file there holds content already: a stick changed or a sidecar deleted does
    not, and gets it again."""
    try:
        return path.read_text(encoding="utf-8") == content
    except OSError, UnicodeDecodeError:
        return False


class Writer:
    """Writes sidecars on a thread of its own, the latest request for each file.

    A write that fails is tried again ``retry_s`` on, until a newer request or the
    close; ``on_failure`` is told once a file, from the writer's thread, until a write
    of that file succeeds again.
    """

    def __init__(
        self, on_failure: Callable[[str], None], retry_s: float = RETRY_S
    ) -> None:
        self._on_failure = on_failure
        self._retry_s = retry_s
        self._lock = threading.Condition()
        self._pending: dict[Path, str] = {}  # the latest content asked of each file
        self._due: dict[Path, float] = {}  # when each is to be tried, monotonic
        self._failing: set[Path] = set()  # said once, until a write succeeds
        self._left: dict[Path, str] = {}  # why a close's last try failed
        self._writing: Path | None = None  # the file the thread is in the middle of
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="sidecars", daemon=True)
        self._thread.start()

    def request(self, path: Path, content: str) -> None:
        """Write content to path as soon as the thread can, replacing an older wish;
        a file that holds it already is left as it is."""
        with self._lock:
            if self._closing:
                return
            if path in self._failing and self._pending.get(path) == content:
                return  # its retry is due: a burst of wishes is no burst of tries
            self._pending[path] = content
            self._due[path] = 0.0
            self._lock.notify()

    def close(self, wait_s: float = CLOSE_WAIT_S) -> list[str]:
        """Give every pending write one last try, waiting wait_s at most; why each
        sidecar left unwritten is so."""
        with self._lock:
            self._closing = True
            self._lock.notify()
        self._thread.join(wait_s)
        with self._lock:
            left = dict(self._left)
            if self._thread.is_alive() and self._writing is not None:  # a stuck stick
                left.setdefault(self._writing, "still being written when time was up")
            for path in self._pending:  # still waiting when the time was up
                left.setdefault(path, "no time was left to write it")
            self._pending.clear()
            self._due.clear()
        return [f"{path.name}: {why}" for path, why in left.items()]

    def _next(self) -> tuple[Path, str] | None:
        """The write due first, waited for; None once closing with none left."""
        with self._lock:
            while True:
                if self._due:
                    when, path = min((when, path) for path, when in self._due.items())
                    wait = when - time.monotonic()
                    if wait <= 0 or self._closing:  # a close tries each at once
                        del self._due[path]
                        return path, self._pending.pop(path)
                    self._lock.wait(wait)
                elif self._closing:
                    return None
                else:
                    self._lock.wait()

    def _run(self) -> None:
        while (job := self._next()) is not None:
            path, content = job
            with self._lock:
                self._writing = path
            try:  # never a folder made: a stick pulled out is waited for
                if _holds(path, content):  # read here, never on the window's thread
                    with self._lock:
                        self._failing.discard(path)
                    continue
                write_in_one_step(path, content)
            except OSError as exc:
                self._failed(path, content, exc)
            # The thread outlives any one file: what fails otherwise is said once.
            except Exception as exc:
                with self._lock:
                    first = path not in self._failing
                    self._failing.add(path)
                if first:
                    self._on_failure(f"{path.name} could not be written ({exc})")
            else:
                with self._lock:
                    self._failing.discard(path)
            finally:
                with self._lock:
                    self._writing = None

    def _failed(self, path: Path, content: str, exc: OSError) -> None:
        with self._lock:
            if self._closing:
                self._left[path] = str(exc)
                return
            if path not in self._pending:  # a newer request replaces the retry
                self._pending[path] = content
                self._due[path] = time.monotonic() + self._retry_s
            first = path not in self._failing
            self._failing.add(path)
        if first:
            self._on_failure(
                f"{path.name} could not be written ({exc}); "
                f"it is tried again every {self._retry_s:g} s"
            )
