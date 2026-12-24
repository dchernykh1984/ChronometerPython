"""When a stream goes to the site again because the priority changed (spec 004, R2)."""

from __future__ import annotations

from app import paths
from app import priority_resend as resend
from app.priority_resend import Sent

TARGET = resend.digest("https://s/", "tok", "dev", "C:\\race\\results.txt", 0)


def _sent(cfg, revision=3, lines=2, priority=50, target=TARGET):
    resend.upload_succeeded(cfg, resend.FINISH, Sent(target, revision, lines), priority)
    return cfg


def test_the_target_is_the_site_token_device_point_and_file_as_paths_compare() -> None:
    assert (
        resend.digest("https://s", " tok ", "dev", "c:/RACE/results.txt", 0) == TARGET
    )
    for other in (
        resend.digest("https://t", "tok", "dev", "C:/race/results.txt", 0),
        resend.digest("https://s", "tok2", "dev", "C:/race/results.txt", 0),
        resend.digest("https://s", "tok", "dev2", "C:/race/results.txt", 0),
        resend.digest("https://s", "tok", "dev", "C:/race/results.txt", 3),
        resend.digest("https://s", "tok", "dev", "C:/race/other.txt", 0),
    ):
        assert other != TARGET
    # the groups stream has no point
    assert resend.digest("https://s", "t", "d", "g.txt", None) != resend.digest(
        "https://s", "t", "d", "g.txt", 0
    )


def test_a_file_picked_again_from_the_folder_is_the_target_it_was(
    monkeypatch, tmp_path
) -> None:
    """Else what is owed under the whole path an older version kept would never go."""
    monkeypatch.setattr(paths, "base_dir", lambda: tmp_path)
    whole, kept = str(tmp_path / "data" / "groups.txt"), "data/groups.txt"
    assert resend.digest("https://s", "t", "d", whole, None) == resend.digest(
        "https://s", "t", "d", kept, None
    )


def test_a_success_records_what_the_upload_carried() -> None:
    cfg = _sent({})
    assert resend.sent_of(cfg, resend.FINISH) == Sent(TARGET, 3, 2)
    assert cfg["sent_priority_finish"] == "50"


def test_a_late_success_of_an_older_revision_is_ignored() -> None:
    cfg = _sent({}, revision=5, priority=2)
    assert not resend.upload_succeeded(cfg, resend.FINISH, Sent(TARGET, 4, 9), 50)
    assert resend.sent_of(cfg, resend.FINISH) == Sent(TARGET, 5, 2)
    assert cfg["sent_priority_finish"] == "2"


def test_a_setting_that_cannot_be_read_is_no_upload() -> None:
    for text in ("", "x", "abc:1", "abc:x:2", "abc:1:"):
        assert resend.sent_of({"sent_finish": text}, resend.FINISH) is None


def test_an_upload_of_another_number_makes_the_sites_number_unknown() -> None:
    cfg = _sent({}, priority=50)
    assert not resend.upload_starts(cfg, resend.FINISH, 50)  # the same: no change
    assert cfg["sent_priority_finish"] == "50"
    assert resend.upload_starts(cfg, resend.FINISH, 2)
    assert cfg["sent_priority_finish"] == ""
    assert not resend.upload_starts(cfg, resend.FINISH, 3)  # already unknown


def test_a_resend_goes_only_to_the_last_target_with_another_or_unknown_number() -> None:
    cfg = _sent({}, priority=50)
    assert not resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=False)
    assert resend.wants_resend(cfg, resend.FINISH, TARGET, 2, in_flight=False)
    assert not resend.wants_resend(cfg, resend.FINISH, TARGET, 2, in_flight=True)
    other = resend.digest("https://s", "new-token", "dev", "C:/race/results.txt", 0)
    assert not resend.wants_resend(cfg, resend.FINISH, other, 2, in_flight=False)
    assert not resend.wants_resend({}, resend.GROUP, TARGET, 2, in_flight=False)
    cfg["sent_priority_finish"] = ""  # unknown since an upload of another number
    assert resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=False)


def test_an_upload_is_owed_to_its_target_until_the_last_one_is_answered() -> None:
    cfg = {"rev_finish": "4"}
    resend.upload_waits(cfg, resend.FINISH, TARGET)
    assert resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=False)
    assert not resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=True)
    assert not resend.wants_resend(cfg, resend.GROUP, TARGET, 50, in_flight=False)
    other = resend.digest("https://s", "new-token", "dev", "C:/race/results.txt", 0)
    assert not resend.wants_resend(cfg, resend.FINISH, other, 50, in_flight=False)
    assert not resend.upload_answered(cfg, resend.FINISH, 3)  # the one before it
    assert resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=False)
    assert resend.upload_answered(cfg, resend.FINISH, 4)
    assert not resend.wants_resend(cfg, resend.FINISH, TARGET, 50, in_flight=False)


def test_a_missing_file_waits_and_an_empty_one_too_unless_the_last_was_empty() -> None:
    assert resend.lines_to_send(None, Sent(TARGET, 1, 2)) is None
    assert resend.lines_to_send([], Sent(TARGET, 1, 2)) is None
    assert resend.lines_to_send([], None) is None  # none has arrived yet
    assert resend.lines_to_send(["1#0 0:0:1#"], None) == ["1#0 0:0:1#"]
    assert resend.lines_to_send([], Sent(TARGET, 1, 0)) == []
    assert resend.lines_to_send(["1#0 0:0:1#"], Sent(TARGET, 1, 0)) == ["1#0 0:0:1#"]


def test_the_pause_doubles_from_10_seconds_to_5_minutes() -> None:
    pauses = [resend.next_pause(None)]
    for _ in range(8):
        pauses.append(resend.next_pause(pauses[-1]))
    assert pauses[:6] == [10, 20, 40, 80, 160, 300]
    assert pauses[-1] == 300
