"""Tests for the chronometer site-upload HTTP client (urllib mocked)."""

from __future__ import annotations

import http.server
import io
import json
import threading
import urllib.error
from email.message import Message

import pytest

from app import http_io


def _fake_urlopen(captured: dict):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _open(req, timeout=10):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp(
            json.dumps({"count": len(captured["body"].get("items", []))}).encode()
        )

    return _open


@pytest.fixture
def captured(monkeypatch):
    cap: dict = {}
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _fake_urlopen(cap))
    return cap


def test_upload_finish_times(captured) -> None:
    n = http_io.upload_finish_times("https://s/", "tok", "dev", ["1#0 0:0:1#"], 3)
    assert n == 1
    assert captured["url"] == "https://s/api/v1/finish-times/"
    assert captured["body"] == {
        "competition_token": "tok",
        "device_id": "dev",
        "items": ["1#0 0:0:1#"],
        "client_revision": 3,
        "priority": 50,
    }


def test_upload_group_times(captured) -> None:
    http_io.upload_group_times("https://s", "tok", "dev", ["G#0 0:0:1#"], 1)
    assert captured["url"] == "https://s/api/v1/group-times/"
    assert captured["body"]["priority"] == 50


def test_upload_remote_points_sends_point_number(captured) -> None:
    http_io.upload_remote_points("https://s", "tok", "dev", 2, ["1#0 0:1:0#"], 5)
    assert captured["url"] == "https://s/api/v1/remote-points/"
    assert captured["body"]["point_number"] == 2


@pytest.mark.parametrize(
    "upload",
    [
        lambda: http_io.upload_finish_times("https://s", "t", "d", [], 1, priority=2),
        lambda: http_io.upload_group_times("https://s", "t", "d", [], 1, priority=2),
        lambda: http_io.upload_remote_points(
            "https://s", "t", "d", 3, [], 1, priority=2
        ),
    ],
)
def test_every_upload_carries_the_devices_priority(captured, upload) -> None:
    upload()
    assert captured["body"]["priority"] == 2


def test_http_error_raises_valueerror(monkeypatch) -> None:
    import urllib.error

    def _boom(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, None)

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _boom)
    with pytest.raises(ValueError, match="409"):
        http_io.upload_finish_times("https://s", "t", "d", [], 1)


@pytest.mark.parametrize(
    ("code", "body", "said"),
    [
        (409, '{"detail": "A newer snapshot is stored"}', "A newer snapshot is stored"),
        (401, '{"detail": "Invalid competition_token"}', "Invalid competition_token"),
        (422, '{"detail": [{"msg": "revision"}]}', "Said no"),  # a validation's list
        (502, "<html>Bad gateway</html>", "Said no"),
    ],
)
def test_a_refusal_is_said_in_the_sites_own_words(
    monkeypatch, code, body, said
) -> None:
    def _refuse(req, timeout=10):
        answer = io.BytesIO(body.encode())
        raise urllib.error.HTTPError(req.full_url, code, "Said no", Message(), answer)

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _refuse)
    with pytest.raises(ValueError) as refused:
        http_io.upload_finish_times("https://s", "t", "d", [], 1)
    assert str(refused.value) == f"HTTP {code}: {said}"
    conflict = isinstance(refused.value, http_io.RevisionConflictError)
    assert conflict is (code == 409)


@pytest.mark.parametrize(
    ("code", "refused"),
    [(400, True), (401, True), (409, True), (408, False), (429, False), (502, False)],
)
def test_a_no_is_a_refusal_and_a_later_is_not(monkeypatch, code, refused) -> None:
    """What is refused is not sent again by itself; a busy or a broken site is asked
    again."""

    def _answer(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, code, "No", Message(), None)

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answer)
    with pytest.raises(ValueError) as error:
        http_io.upload_finish_times("https://s", "t", "d", [], 1)
    assert isinstance(error.value, http_io.RefusedError) is refused


class _Moved(http.server.BaseHTTPRequestHandler):
    """A site at http://localhost that sends everybody there from http://127.0.0.1, as
    one behind https does from http://."""

    def do_POST(self) -> None:
        # A body left unread resets the connection, and the answer may be lost with it.
        self.rfile.read(int(self.headers["Content-Length"]))
        port = self.headers["Host"].rpartition(":")[2]
        self.send_response(301)
        self.send_header("Location", f"http://localhost:{port}{self.path}")
        self.end_headers()

    def do_GET(self) -> None:
        self.send_error(422)

    def log_message(self, *_args) -> None:
        pass


def test_an_upload_lost_on_a_redirect_names_the_address_to_use() -> None:
    with http.server.HTTPServer(("127.0.0.1", 0), _Moved) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        with pytest.raises(http_io.RefusedError) as lost:
            http_io.upload_finish_times(f"http://127.0.0.1:{port}", "t", "d", [], 1)
        server.shutdown()
    assert str(lost.value) == (
        f"the Site URL redirects to http://localhost:{port}: put that there"
    )


def test_url_error_raises_valueerror(monkeypatch) -> None:
    import urllib.error

    def _boom(req, timeout=10):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _boom)
    with pytest.raises(ValueError, match="Connection error"):
        http_io.upload_group_times("https://s", "t", "d", [], 1)


def test_invalid_json_raises_valueerror(monkeypatch) -> None:
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        http_io.urllib.request, "urlopen", lambda req, timeout=10: _Resp(b"not json")
    )
    with pytest.raises(ValueError, match="Invalid response"):
        http_io.upload_remote_points("https://s", "t", "d", 1, [], 1)


# -- fetch_groups ----------------------------------------------------------


def _groups_response(categories: list[dict]):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return _Resp(json.dumps({"categories": categories}).encode())


def test_fetch_groups_returns_names_only(monkeypatch) -> None:
    cats: list[dict] = [{"name": "Elite", "laps": 5}, {"name": "Junior", "laps": None}]
    monkeypatch.setattr(
        http_io.urllib.request,
        "urlopen",
        lambda url, timeout=10: _groups_response(cats),
    )
    assert http_io.fetch_groups("https://s", "tok") == ["Elite", "Junior"]


def test_fetch_groups_skips_blanks_and_dedups(monkeypatch) -> None:
    cats = [{"name": "A"}, {"name": "  "}, {"name": "A"}, {"name": "B"}]
    monkeypatch.setattr(
        http_io.urllib.request,
        "urlopen",
        lambda url, timeout=10: _groups_response(cats),
    )
    assert http_io.fetch_groups("https://s", "tok") == ["A", "B"]


def test_fetch_groups_url_and_token(monkeypatch) -> None:
    captured: dict = {}

    def _open(url, timeout=10):
        captured["url"] = url
        captured["timeout"] = timeout
        return _groups_response([])

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _open)
    http_io.fetch_groups("https://s/", "abc-uuid")
    assert captured["url"].startswith("https://s/api/v1/participants/")
    assert "competition_token=abc-uuid" in captured["url"]
    assert captured["timeout"] == 10


def test_fetch_groups_http_error_raises(monkeypatch) -> None:
    import urllib.error

    def _boom(url, timeout=10):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _boom)
    with pytest.raises(ValueError, match="401"):
        http_io.fetch_groups("https://s", "bad")


def test_fetch_groups_offline_raises(monkeypatch) -> None:
    import urllib.error

    def _boom(url, timeout=10):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _boom)
    with pytest.raises(ValueError, match="Connection error"):
        http_io.fetch_groups("https://s", "tok")


def test_fetch_groups_invalid_json_raises(monkeypatch) -> None:
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        http_io.urllib.request, "urlopen", lambda url, timeout=10: _Resp(b"not json")
    )
    with pytest.raises(ValueError, match="Invalid response"):
        http_io.fetch_groups("https://s", "tok")


# -- fetch_start_list --------------------------------------------------------------


class _Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _answering(payload, seen: list | None = None):
    def _open(url, timeout=10):
        if seen is not None:
            seen.append(url)
        return _Body(json.dumps(payload).encode())

    return _open


def test_fetch_start_list_merges_every_devices_lines(monkeypatch) -> None:
    seen: list = []
    payload = {"devices": [{"items": ["15#A#"]}, {"items": ["16#B#", "17#C#"]}]}
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering(payload, seen))
    assert http_io.fetch_start_list("https://s/", "tok") == ["15#A#", "16#B#", "17#C#"]
    assert seen == ["https://s/api/v1/start-list/?competition_token=tok"]


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"devices": []}, "no start list"),
        ({"devices": [{"items": []}]}, "no start list"),
        ({"devices": [{"items": ["", "  "]}]}, "no start list"),
        ({"devices": [{"items": "15#A#"}]}, "no start list"),
        ([1, 2], "not a JSON object"),
    ],
)
def test_fetch_start_list_refuses_an_empty_or_strange_answer(
    monkeypatch, payload, reason
):
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering(payload))
    with pytest.raises(ValueError, match=reason):
        http_io.fetch_start_list("https://s", "tok")


def test_fetch_start_list_reports_a_network_error(monkeypatch) -> None:
    import urllib.error

    def _boom(url, timeout=10):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(http_io.urllib.request, "urlopen", _boom)
    with pytest.raises(ValueError, match="Connection error"):
        http_io.fetch_start_list("https://s", "tok")


class _TimesOut(_Body):
    def read(self, *a):
        raise TimeoutError("timed out")


@pytest.mark.parametrize("fetch", [http_io.fetch_groups, http_io.fetch_start_list])
def test_a_timeout_while_reading_the_answer_is_a_connection_error(monkeypatch, fetch):
    monkeypatch.setattr(
        http_io.urllib.request, "urlopen", lambda url, timeout=10: _TimesOut()
    )
    with pytest.raises(ValueError, match="Connection error: timed out"):
        fetch("https://s", "tok")


def test_fetch_groups_refuses_an_answer_that_is_not_an_object(monkeypatch) -> None:
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering([1, 2]))
    with pytest.raises(ValueError, match="not a JSON object"):
        http_io.fetch_groups("https://s", "tok")


def test_fetch_groups_skips_a_category_that_is_not_an_object(monkeypatch) -> None:
    payload = {"categories": ["Elite", {"name": "Junior"}]}
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering(payload))
    assert http_io.fetch_groups("https://s", "tok") == ["Junior"]


@pytest.mark.parametrize("categories", [None, 5, "Elite"])
def test_fetch_groups_refuses_categories_that_are_not_a_list(monkeypatch, categories):
    payload = {"categories": categories}
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering(payload))
    with pytest.raises(ValueError, match="categories is not a list"):
        http_io.fetch_groups("https://s", "tok")


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"devices": None}, "devices is not a list"),
        ({"devices": [{"items": [{"bib": 15}]}]}, "not one line of text"),
        ({"devices": [{"items": [None]}]}, "not one line of text"),
        ({"devices": [{"items": ["15#A#\n16#B#"]}]}, "not one line of text"),
        ({"devices": [{"items": ["15#Ann\u2028Lee#"]}]}, "not one line of text"),
        ({"devices": [{"items": ["15#A#\x0c"]}]}, "not one line of text"),
    ],
)
def test_fetch_start_list_refuses_lines_that_are_not_text(monkeypatch, payload, reason):
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering(payload))
    with pytest.raises(ValueError, match=reason):
        http_io.fetch_start_list("https://s", "tok")


def test_an_upload_timing_out_mid_answer_is_a_connection_error(monkeypatch) -> None:
    monkeypatch.setattr(http_io.urllib.request, "urlopen", lambda *a, **k: _TimesOut())
    with pytest.raises(ValueError, match="Connection error: timed out"):
        http_io.upload_finish_times("https://s", "tok", "dev", ["15#t#nextLap#"], 1)


def test_an_upload_answer_that_is_not_an_object_is_invalid(monkeypatch) -> None:
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering([1]))
    with pytest.raises(ValueError, match="Invalid response"):
        http_io.upload_finish_times("https://s", "tok", "dev", ["15#t#nextLap#"], 1)


@pytest.mark.parametrize("fetch", [http_io.fetch_groups, http_io.fetch_start_list])
def test_a_site_url_without_https_is_refused_without_the_token(fetch) -> None:
    """urllib's own refusal quotes the address, its query with the token too, and the
    window shows it beside the button, in the action log and so in every backup."""
    with pytest.raises(ValueError, match="Not a web address") as refused:
        fetch("universalbicycle.team", "SECRET-TOKEN")
    assert "SECRET-TOKEN" not in str(refused.value)


@pytest.mark.parametrize("fetch", [http_io.fetch_groups, http_io.fetch_start_list])
@pytest.mark.parametrize("site", ["https://s/ x", "https://s/a\tb", "https://s/\x7f"])
def test_a_site_url_holding_a_space_or_a_control_character_is_refused(
    monkeypatch, fetch, site
) -> None:
    """http.client's own refusal of one quotes the request's path, the token's query
    too. A letter outside ASCII is let through: it fails to encode, and that message
    names no address."""
    monkeypatch.setattr(
        http_io.urllib.request, "urlopen", lambda *a, **k: pytest.fail("asked")
    )
    with pytest.raises(ValueError, match="Not a web address") as refused:
        fetch(site, "SECRET-TOKEN")
    assert "SECRET-TOKEN" not in str(refused.value)


@pytest.mark.parametrize("site", ["HTTPS://s", "http://s"])
def test_a_site_url_in_capitals_or_over_http_is_still_a_web_address(
    monkeypatch, site
) -> None:
    monkeypatch.setattr(http_io.urllib.request, "urlopen", _answering({}))
    assert http_io.fetch_groups(site, "tok") == []
