"""When a stream goes to the site again because the device's priority changed.

Spec 004, research R2: a change of the priority is sent by itself, without waiting
for the next mark -- but only to the target the stream was last sent to, only once
the site's word on its last upload is known, only when the number differs from the
one the stream last carried, and with the lines of the file its last upload read as
they are. With the priority untouched nothing is sent that the program would not
send without this feature. Qt-free: the window keeps the timers and calls these.

What each stream's last successful upload carried lives in the site settings:
``sent_<stream>`` -- its target's digest, its revision and its number of lines -- and
``sent_priority_<stream>``, empty while the site's number is unknown.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.models import kept_path, read_file_lines
from app.paths import app_path

FINISH = "finish"
GROUP = "group"
STREAMS = (FINISH, GROUP)

SETTLE_MS = 2000  # the number is sent once the judge stopped changing it this long
PAUSE_FIRST_S = 10.0  # a failed re-send tried again, the pause doubling
PAUSE_MAX_S = 300.0


@dataclass(frozen=True)
class Sent:
    """A stream's last successful upload: where it went, its revision, its lines."""

    digest: str
    revision: int
    lines: int


def digest(site: str, token: str, device_id: str, path: str, point: int | None) -> str:
    """The target a stream goes to, as one value: the site, the token, the device id,
    the point (the results stream only) and the file, compared as the program compares
    paths -- a path typed with backslashes is the same after a restart."""
    parts = (
        site.strip().rstrip("/"),
        token.strip(),
        device_id.strip(),
        "" if point is None else str(point),
        kept_path(path).casefold(),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def sent_of(cfg: dict[str, str], stream: str) -> Sent | None:
    """What the stream's last successful upload carried; None when it never went or
    the setting cannot be read."""
    found, revision, lines = [*cfg.get(f"sent_{stream}", "").split(":"), "", ""][:3]
    if not found or not revision.isdigit() or not lines.isdigit():
        return None
    return Sent(found, int(revision), int(lines))


def upload_starts(cfg: dict[str, str], stream: str, priority: int) -> bool:
    """An upload carrying another number than the one the site is known to hold makes
    that number unknown until a success: a failure, a timeout the site did store or a
    close dropping the answer leaves it to be sent again. True when cfg changed."""
    key = f"sent_priority_{stream}"
    if cfg.get(key, "") not in ("", str(priority)):
        cfg[key] = ""
        return True
    return False


def upload_succeeded(
    cfg: dict[str, str], stream: str, done: Sent, priority: int
) -> bool:
    """Record what a successful upload carried, from the values it was made with --
    never from the settings when its answer comes. One of a lower revision than the one
    recorded answered late: it is ignored. True when cfg changed."""
    last = sent_of(cfg, stream)
    if last is not None and done.revision < last.revision:
        return False
    cfg[f"sent_{stream}"] = f"{done.digest}:{done.revision}:{done.lines}"
    cfg[f"sent_priority_{stream}"] = str(priority)
    return True


def wants_resend(
    cfg: dict[str, str], stream: str, target: str, priority: int, in_flight: bool
) -> bool:
    """The stream is to be sent again: it went to this very target last, none of its
    uploads is in flight, and the number it carried differs or is unknown."""
    last = sent_of(cfg, stream)
    if in_flight or last is None or last.digest != target:
        return False
    return cfg.get(f"sent_priority_{stream}", "") != str(priority)


def file_lines(path: str) -> list[str] | None:
    """The file's lines as an upload reads them; None when it is missing or cannot be
    read -- a stick pulled out -- so a re-send waits instead of emptying the stream."""
    if not path or not app_path(path).is_file():
        return None
    try:
        return read_file_lines(path)
    except OSError:
        return None


def lines_to_send(lines: list[str] | None, last: Sent) -> list[str] | None:
    """The file's lines to send again; None -- wait for the next try -- for a file
    missing or unreadable, and for an empty one unless the last upload was empty too:
    a re-send never empties the site's stream on its own."""
    if lines is None or (not lines and last.lines):
        return None
    return lines


def next_pause(previous_s: float | None) -> float:
    """The pause before a failed re-send's next try: 10 s, doubling, 5 min at most."""
    if previous_s is None:
        return PAUSE_FIRST_S
    return min(previous_s * 2, PAUSE_MAX_S)
