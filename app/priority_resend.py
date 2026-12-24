"""When a stream goes to the site again by itself: its last upload did not arrive, or
the device's priority changed.

An upload the site did not answer -- no network, a server error, the program closed --
goes again to the same target, after a pause and at the next start, until the site
takes it or refuses it: a mark made last, or a group's start, has no next one to
carry it. ``owed_<stream>`` in the site settings holds its target's digest meanwhile.

Spec 004, research R2: a change of the priority is sent by itself, without waiting
for the next mark -- but only to the target the stream was last sent to, only once
the site's word on its last upload is known, only when the number differs from the
one the stream last carried, and with the lines of the file its last upload read as
they are. Qt-free: the window keeps the timers and calls these.

What each stream's last successful upload carried lives in the site settings too:
``sent_<stream>`` -- its target's digest, its revision and its number of lines -- and
``sent_priority_<stream>``, empty while the site's number is unknown.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.models import kept_path, read_file_lines
from app.paths import app_path, compared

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


@dataclass(frozen=True)
class Unanswered:
    """A try the site did not answer, for the next one to go as it went: a revision
    higher each time would pass, and replace, a later file the site holds by then. No
    lines when there were none to send."""

    digest: str
    priority: int
    revision: int
    lines: list[str] | None


def digest(site: str, token: str, device_id: str, path: str, point: int | None) -> str:
    """The target a stream goes to, as one value: the site, the token, the device id,
    the point (the results stream only) and the file, compared as the program compares
    paths -- a path typed with backslashes is the same after a restart, one kept whole
    the same once it is kept from the program's folder."""
    parts = (
        site.strip().rstrip("/"),
        token.strip(),
        device_id.strip(),
        "" if point is None else str(point),
        compared(kept_path(path)),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def sent_of(cfg: dict[str, str], stream: str) -> Sent | None:
    """What the stream's last successful upload carried; None when it never went or
    the setting cannot be read."""
    found, revision, lines = [*cfg.get(f"sent_{stream}", "").split(":"), "", ""][:3]
    if not found or not revision.isdigit() or not lines.isdigit():
        return None
    return Sent(found, int(revision), int(lines))


def upload_waits(cfg: dict[str, str], stream: str, target: str) -> None:
    """An upload is on its way: the stream is owed to its target until the site answers
    it or a later one."""
    cfg[f"owed_{stream}"] = target


def upload_answered(cfg: dict[str, str], stream: str, revision: int) -> bool:
    """The site took an upload or refused it: with the stream's last one answered
    nothing is owed. True for the last one."""
    if cfg.get(f"rev_{stream}") != str(revision):
        return False
    cfg[f"owed_{stream}"] = ""
    return True


def upload_refused(cfg: dict[str, str], stream: str, revision: int) -> bool:
    """Refused lines are not tried again, by a start or a changed priority either, until
    an upload arrives: each such try is a revision higher, and would pass, and replace,
    a later file the site holds. True for the stream's last upload."""
    last = upload_answered(cfg, stream, revision)
    if last:
        cfg[f"sent_{stream}"] = ""
    return last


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
    """The stream is to be sent again, none of its uploads being in flight: the last one
    to this very target is owed, or it arrived there last and the number it carried
    differs or is unknown."""
    if in_flight:
        return False
    if cfg.get(f"owed_{stream}") == target:
        return True
    last = sent_of(cfg, stream)
    if last is None or last.digest != target:
        return False
    return cfg.get(f"sent_priority_{stream}", "") != str(priority)


def may_be_due(cfg: dict[str, str], stream: str, priority: int) -> bool:
    """Something of the stream is not known to have arrived, whatever the target: an
    upload is owed, or the number the site holds is another, or unknown."""
    other = cfg.get(f"sent_priority_{stream}") != str(priority) and sent_of(cfg, stream)
    return bool(cfg.get(f"owed_{stream}") or other)


def file_lines(path: str) -> list[str] | None:
    """The file's lines as an upload reads them; None when it is missing or cannot be
    read -- a stick pulled out -- so a re-send waits instead of emptying the stream."""
    if not path or not app_path(path).is_file():
        return None
    try:
        return read_file_lines(path)
    except OSError:
        return None


def lines_to_send(lines: list[str] | None, last: Sent | None) -> list[str] | None:
    """The file's lines to send again; None -- wait for the next try -- for a file
    missing or unreadable, and for an empty one unless the last upload that arrived was
    empty too: a re-send never empties the site's stream on its own."""
    if lines is None or (not lines and (last is None or last.lines)):
        return None
    return lines


def next_pause(previous_s: float | None) -> float:
    """The pause before a failed re-send's next try: 10 s, doubling, 5 min at most."""
    if previous_s is None:
        return PAUSE_FIRST_S
    return min(previous_s * 2, PAUSE_MAX_S)
