"""HTTP I/O for pushing timing data to the cycling-site API.

WindowsChronometer pushes three streams, each keyed by ``device_id`` (re-posting the
same ``device_id`` overwrites the stored snapshot unless this one is older -- the server
rejects a stale ``client_revision`` with HTTP 409), mirroring the start-list exchange:

* group starts        -> POST /api/v1/group-times/
* finish crossings    -> POST /api/v1/finish-times/   (point 0)
* remote-point cross. -> POST /api/v1/remote-points/  (point_number 1..N)

Each carries the device's priority (spec 004): a site that does not know the field
ignores it.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from typing import Any

from app.models import PRIORITY_DEFAULT, one_line


def fetch_groups(site_url: str, token: str) -> list[str]:
    """Fetch the competition's group names from the cycling site.

    Uses the same participants endpoint the start-list tool reads; the chronometer only
    needs the group names (the ``categories`` list), not their lap counts. The request
    has a 10s timeout so an offline machine fails fast instead of hanging.

    Raises:
        ValueError: on a Site URL that is no web address, HTTP error, network/timeout
            error, or an invalid JSON response.
    """
    data = _get_json(site_url, "/api/v1/participants/", token)
    if not isinstance(data, dict):
        raise ValueError("Invalid response: not a JSON object")
    categories = data.get("categories", [])
    if not isinstance(categories, list):
        raise ValueError("Invalid response: categories is not a list")
    groups: list[str] = []
    seen: set[str] = set()
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        name = str(cat.get("name") or "").strip()
        if name and name not in seen:
            seen.add(name)
            groups.append(name)
    return groups


def fetch_start_list(site_url: str, token: str) -> list[str]:
    """Every device's uploaded start protocol lines for a competition, merged.

    The request FinishProtocolGenerator makes: StartProtocolMaker uploads its list
    under its device id, and the site returns them all. An empty list is an error
    here ("nothing uploaded yet"), so a press before the upload cannot wipe a good
    start protocol file.

    Raises:
        ValueError: on a Site URL that is no web address, HTTP error, network/timeout
            error, an invalid response, or a start list with no lines.
    """
    data = _get_json(site_url, "/api/v1/start-list/", token)
    if not isinstance(data, dict):
        raise ValueError("Invalid response: not a JSON object")
    devices = data.get("devices", [])
    if not isinstance(devices, list):
        raise ValueError("Invalid response: devices is not a list")
    lines: list[str] = []
    for device in devices:
        items = device.get("items") if isinstance(device, dict) else None
        for line in items if isinstance(items, list) else []:
            # Written as they come: anything but one line of text would replace a
            # good start protocol with junk.
            if not isinstance(line, str) or not one_line(line):
                raise ValueError("Invalid response: a line is not one line of text")
            if line.strip():  # a blank line is no rider
                lines.append(line)
    if not lines:
        raise ValueError("the site has no start list for this competition yet")
    return lines


def _get_json(site_url: str, path: str, token: str) -> Any:
    """GET a competition's path from the site; the JSON it answers with.

    Raises:
        ValueError: before any request, on a Site URL that does not start with
            https:// or http:// or holds a space or a control character (the message
            never quotes it); on HTTP error, network/timeout error, or an invalid
            response.
    """
    # urllib and http.client quote the address they refuse, the token and all.
    if not site_url.lower().startswith(("https://", "http://")) or re.search(
        r"[\x00-\x20\x7f]", site_url
    ):
        raise ValueError(
            "Not a web address: the Site URL must start with https:// or http:// and "
            "hold no space or control character"
        )
    url = (
        site_url.rstrip("/")
        + path
        + "?"
        + urllib.parse.urlencode({"competition_token": token})
    )
    return _answer(url)


#: The refusals that mean "later": the same request may be let through the next time.
_LATER = (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS)


class RefusedError(ValueError):
    """The site understood the request and said no (4xx): it would say it again."""


class RevisionConflictError(RefusedError):
    """The site refused an upload with 409: it holds a later one of this device id."""


def _site_reason(exc: urllib.error.HTTPError) -> str:
    """The site's own words for a refusal (its JSON ``detail``), else the status."""
    try:
        detail = json.loads(exc.read().decode("utf-8")).get("detail")
    except OSError, http.client.HTTPException, ValueError, AttributeError:
        detail = None
    return detail if isinstance(detail, str) and detail else exc.reason


def _answer(request: str | urllib.request.Request) -> Any:
    """Send one request to the site; the JSON it answers with.

    Raises:
        RevisionConflictError: on HTTP 409.
        RefusedError: on another 4xx but those that mean "later" (408, 429), and on an
            upload sent to an address that redirects.
        ValueError: on another HTTP error, network/timeout error, or an invalid
            response.
    """
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if not isinstance(request, str) and exc.url != request.full_url:
            # urllib follows a redirect with a GET: the file is lost on the way, and the
            # site's answer blames the request.
            to = urllib.parse.urlsplit(exc.url)
            raise RefusedError(
                f"the Site URL redirects to {to.scheme}://{to.netloc}: put that there"
            ) from exc
        message = f"HTTP {exc.code}: {_site_reason(exc)}"
        if exc.code == HTTPStatus.CONFLICT:
            raise RevisionConflictError(message) from exc
        if exc.code < HTTPStatus.INTERNAL_SERVER_ERROR and exc.code not in _LATER:
            raise RefusedError(message) from exc
        raise ValueError(message) from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"Connection error: {exc.reason}") from exc
    except (OSError, http.client.HTTPException) as exc:  # e.g. a timeout mid-answer
        raise ValueError(f"Connection error: {exc}") from exc
    except ValueError as exc:
        raise ValueError(f"Invalid response: {exc}") from exc


def _post(url: str, payload: dict) -> int:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(  # noqa: S310
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    data = _answer(req)
    try:
        return int(data.get("count", len(payload.get("items", []))))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid response: {exc}") from exc


def upload_group_times(
    site_url: str,
    token: str,
    device_id: str,
    items: list[str],
    client_revision: int,
    *,
    priority: int = PRIORITY_DEFAULT,
) -> int:
    """Upload this device's group-start times; returns the count stored."""
    return _post(
        site_url.rstrip("/") + "/api/v1/group-times/",
        {
            "competition_token": token,
            "device_id": device_id,
            "items": items,
            "client_revision": client_revision,
            "priority": priority,
        },
    )


def upload_finish_times(
    site_url: str,
    token: str,
    device_id: str,
    items: list[str],
    client_revision: int,
    *,
    priority: int = PRIORITY_DEFAULT,
) -> int:
    """Upload this device's finish (point 0) crossings; returns count stored."""
    return _post(
        site_url.rstrip("/") + "/api/v1/finish-times/",
        {
            "competition_token": token,
            "device_id": device_id,
            "items": items,
            "client_revision": client_revision,
            "priority": priority,
        },
    )


def upload_remote_points(
    site_url: str,
    token: str,
    device_id: str,
    point_number: int,
    items: list[str],
    client_revision: int,
    *,
    priority: int = PRIORITY_DEFAULT,
) -> int:
    """Upload this device's crossings for remote control point N (1..N)."""
    return _post(
        site_url.rstrip("/") + "/api/v1/remote-points/",
        {
            "competition_token": token,
            "device_id": device_id,
            "point_number": point_number,
            "items": items,
            "client_revision": client_revision,
            "priority": priority,
        },
    )
