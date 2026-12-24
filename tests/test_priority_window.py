"""The device's priority in the window (spec 004): its field, the uploads carrying it,
a change sent again by itself, and the sidecars beside the files.

The uploads run their worker's function in the test, as test_auto_upload does: no
network, no thread.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from app import main_window as mw
from app import priority_resend as resend
from app import sources_config as sources
from app.models import load_http_config, save_config, save_http_config
from app.priority_resend import Sent


def _target(win, stream=resend.FINISH) -> str:
    return resend.digest(*win._site_target(stream))


def _sent_before(win, stream=resend.FINISH, priority=50, lines=1) -> None:
    """The stream went to the site with this priority earlier, from this target."""
    resend.upload_succeeded(
        win._http_cfg, stream, Sent(_target(win, stream), 1, lines), priority
    )


def _uploads(win, monkeypatch) -> dict[str, Mock]:
    win._start_upload = Mock()
    fakes = {
        name: Mock(return_value=1) for name in mw.__dict__ if name.startswith("upload_")
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(mw, name, fake)
    return fakes


def _run_uploads(win) -> list[object]:
    """Each upload asked so far, its worker's function run as the worker runs it and
    its answer handed back; uploads the answers ask are left for the next call."""
    calls = list(win._start_upload.call_args_list)
    win._start_upload.reset_mock()
    answers = []
    for call in calls:
        func, on_done = call.args
        try:
            answer = func()
        except Exception as exc:  # as _Worker.run hands it back
            answer = exc
        on_done(answer)
        answers.append(answer)
    return answers


@pytest.fixture(autouse=True)
def _asked_afresh(win):
    """The sidecars the window asked at start, beside its race config's files in the
    developer's data/, are not what these tests look at."""
    win._sidecars.asked.clear()


@pytest.fixture
def results(tmp_path):
    path = tmp_path / "results.txt"
    path.write_text("7#0 10:0:1.000#finish#\n", encoding="utf-8")
    return path


# -- the setting ------------------------------------------------------------------


def test_the_priority_is_50_takes_1_to_99_and_its_hint_says_so(win) -> None:
    assert win._spin_priority.value() == 50
    assert (win._spin_priority.minimum(), win._spin_priority.maximum()) == (1, 99)
    assert "1-99" in win._lbl_priority_hint.text()
    assert "smaller number is trusted more" in win._lbl_priority_hint.text()
    win._spin_priority.setValue(2)
    assert win._http_cfg["priority"] == "2"


def test_a_typed_number_is_taken_once_typed_never_its_first_digit(win) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    seen: list[int] = []
    win._spin_priority.valueChanged.connect(seen.append)
    win._spin_priority.selectAll()
    QTest.keyClicks(win._spin_priority, "12")
    assert seen == []  # 1 was never the priority, not even for a moment
    QTest.keyClick(win._spin_priority, Qt.Key.Key_Return)
    assert seen == [12]
    assert win._http_cfg["priority"] == "12"


def test_a_typed_point_is_taken_once_typed_never_its_first_digit(win) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    seen: list[int] = []
    win._spin_point.valueChanged.connect(seen.append)
    win._spin_point.selectAll()
    QTest.keyClicks(win._spin_point, "12")
    assert seen == []
    QTest.keyClick(win._spin_point, Qt.Key.Key_Return)
    assert seen == [12]
    assert win._http_cfg["point_number"] == "12"


def test_a_priority_the_file_holds_out_of_range_reads_50_and_the_log_says_why(
    monkeypatch, tmp_path
) -> None:
    cfg = {"site_url": "", "token": "", "device_id": "dev", "priority": "0"}
    monkeypatch.setattr(mw, "load_http_config", lambda *a, **k: dict(cfg))
    monkeypatch.setattr(mw, "save_http_config", lambda *a, **k: True)
    monkeypatch.setattr(mw, "load_sources", lambda *a, **k: dict(sources.DEFAULTS))
    monkeypatch.setattr(mw, "_CONFIG_PATH", str(tmp_path / "groupsList.txt"))
    window = mw.MainWindow()
    try:
        assert window._spin_priority.value() == 50
        logged = [window._log.item(i).text() for i in range(window._log.count())]
        assert any("no whole number from 1 to 99" in line for line in logged)
    finally:
        window.deleteLater()


# -- the uploads ------------------------------------------------------------------


def test_an_upload_carries_the_priority_set(win, monkeypatch, results) -> None:
    fakes = _uploads(win, monkeypatch)
    win._spin_priority.setValue(2)
    win._upload_finish_stream()
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.kwargs == {"priority": 2}
    assert win._http_cfg["sent_priority_finish"] == "2"


def test_a_change_is_sent_once_it_settles_with_the_lines_of_the_file(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win)
    for value in range(49, 0, -1):  # the arrow held from 50 to 1
        win._spin_priority.setValue(value)
    assert win._resend_timer.isActive()
    win._start_upload.assert_not_called()
    win._resend_timer.stop()
    win._on_priority_settled()
    assert win._start_upload.call_count == 1  # the groups stream never went
    _run_uploads(win)
    finish = fakes["upload_finish_times"]
    assert finish.call_args.args[3] == ["7#0 10:0:1.000#finish#"]
    assert finish.call_args.args[4] == 1  # its next revision
    assert finish.call_args.kwargs == {"priority": 1}
    assert win._http_cfg["sent_priority_finish"] == "1"


def test_a_change_of_the_point_or_the_device_sends_nothing_by_itself(
    win, monkeypatch, results
) -> None:
    _uploads(win, monkeypatch)
    _sent_before(win)
    for point in (1, 2, 3):
        win._spin_point.setValue(point)
    win._edit_device_id.setText("another")
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    win._start_upload.assert_not_called()  # another target: the next mark carries it


def test_a_stream_last_sent_elsewhere_is_not_sent_again(win, monkeypatch, results):
    _uploads(win, monkeypatch)
    _sent_before(win)
    win._edit_token.setText("next-week")
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    win._start_upload.assert_not_called()


def test_a_change_while_an_upload_is_in_flight_goes_after_its_answer(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    win._upload_finish_stream()  # carrying 50, its answer not come yet
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    assert win._start_upload.call_count == 1  # only the one in flight
    _run_uploads(win)  # its answer records 50, and the check sends 2
    assert win._start_upload.call_count == 1
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.kwargs == {"priority": 2}
    assert win._http_cfg["sent_priority_finish"] == "2"


def test_a_failed_resend_waits_a_growing_pause_and_never_loops(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win)
    fakes["upload_finish_times"].side_effect = ValueError("Connection error: down")
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    _run_uploads(win)
    retry = win._resend_retry[resend.FINISH]
    assert retry.isActive()
    assert retry.interval() == 10_000
    win._start_upload.assert_not_called()  # no send at once after a failure
    retry.stop()
    win._check_resend(resend.FINISH)  # the pause is over
    _run_uploads(win)
    assert win._resend_retry[resend.FINISH].interval() == 20_000
    assert win._http_cfg["sent_priority_finish"] == ""  # unknown: still to be sent


def test_a_missing_or_emptied_file_is_waited_for_not_sent_empty(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win, lines=1)
    results.write_text("", encoding="utf-8")
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    answers = _run_uploads(win)
    assert answers == [mw._NOTHING_TO_SEND]
    fakes["upload_finish_times"].assert_not_called()
    assert win._resend_retry[resend.FINISH].isActive()


def test_a_resend_that_found_nothing_leaves_the_sites_number_known(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win, lines=1)
    results.unlink()  # the stick pulled out
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    assert _run_uploads(win) == [mw._NOTHING_TO_SEND]
    assert win._http_cfg["sent_priority_finish"] == "50"  # nothing went
    win._resend_retry[resend.FINISH].stop()
    win._spin_priority.setValue(50)  # set back to what the site holds
    win._on_priority_settled()
    win._start_upload.assert_not_called()
    fakes["upload_finish_times"].assert_not_called()


def test_an_empty_stream_sent_on_purpose_carries_a_new_number(
    win, monkeypatch, results
):
    fakes = _uploads(win, monkeypatch)
    results.write_text("", encoding="utf-8")
    _sent_before(win, lines=0)  # every crossing deleted on purpose and sent
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.args[3] == []
    assert fakes["upload_finish_times"].call_args.kwargs == {"priority": 2}


def test_a_number_changed_before_a_restart_is_sent_at_start(
    monkeypatch, tmp_path, results
) -> None:
    config = tmp_path / "groupsList.txt"
    save_config(str(config), [], str(results), str(tmp_path / "groups.txt"))
    cfg = {"site_url": "https://s", "token": "tok", "device_id": "dev", "priority": "2"}
    target = resend.digest("https://s", "tok", "dev", str(results), 0)
    resend.upload_succeeded(cfg, resend.FINISH, Sent(target, 4, 1), 50)
    monkeypatch.setattr(mw, "load_http_config", lambda *a, **k: dict(cfg))
    monkeypatch.setattr(mw, "save_http_config", lambda *a, **k: True)
    monkeypatch.setattr(mw, "load_sources", lambda *a, **k: dict(sources.DEFAULTS))
    monkeypatch.setattr(mw, "_CONFIG_PATH", str(config))
    started: list[tuple] = []
    monkeypatch.setattr(
        mw.MainWindow, "_start_upload", lambda self, *a: started.append(a)
    )
    window = mw.MainWindow()
    try:
        assert len(started) == 1  # the finish stream, again with 2
    finally:
        window._sidecar_timer.stop()
        window.deleteLater()


# -- an upload that did not arrive --------------------------------------------------


def test_a_groups_start_whose_upload_failed_goes_again_after_the_pause(
    win, monkeypatch, tmp_path
) -> None:
    """Nothing else would send it: no mark goes to the groups stream."""
    (tmp_path / "groups.txt").write_text("M40#0 10:0:0.000#\n", encoding="utf-8")
    fakes = _uploads(win, monkeypatch)
    groups = fakes["upload_group_times"]
    groups.side_effect = ValueError("Connection error: down")
    win._upload_group_stream()
    _run_uploads(win)
    win._start_upload.assert_not_called()  # not at once
    retry = win._resend_retry[resend.GROUP]
    assert (retry.isActive(), retry.interval()) == (True, 10_000)
    retry.stop()
    groups.side_effect = None  # the network is back
    win._check_resend(resend.GROUP)  # the pause is over
    _run_uploads(win)
    assert groups.call_args.args[3:] == (["M40#0 10:0:0.000#"], 1)
    win._check_resend(resend.GROUP)
    win._start_upload.assert_not_called()  # it arrived
    assert not retry.isActive()


def test_a_new_upload_s_first_try_again_is_after_ten_seconds_whatever_waited(
    win, monkeypatch, results
) -> None:
    """The pause had grown to minutes over what is owed to the last event."""
    fakes = _uploads(win, monkeypatch)
    fakes["upload_finish_times"].side_effect = ValueError("Connection error: down")
    win._upload_finish_stream()
    _run_uploads(win)
    win._edit_token.setText("the next event")
    for _ in range(4):
        win._check_resend(resend.FINISH)
    win._upload_finish_stream()
    _run_uploads(win)
    assert win._resend_retry[resend.FINISH].interval() == 10_000


def test_a_try_again_goes_as_the_one_the_site_did_not_answer(
    win, monkeypatch, results
) -> None:
    """At a revision higher each time, a laptop left without a network climbed past a
    later file of its device id and replaced it, hours old."""
    fakes = _uploads(win, monkeypatch)
    finish = fakes["upload_finish_times"]
    finish.side_effect = ValueError("Connection error: down")
    win._upload_finish_stream()
    for _ in range(3):
        _run_uploads(win)
        win._check_resend(resend.FINISH)
        results.write_text("typed over by hand\n", encoding="utf-8")
    _run_uploads(win)
    went = [call.args[3:] for call in finish.call_args_list]
    assert went == [(["7#0 10:0:1.000#finish#"], 1)] * 4
    # Another number is another upload, and so is the next mark, of the file as it is.
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    _run_uploads(win)
    assert finish.call_args.args[3:] == (["typed over by hand"], 2)
    win._upload_finish_stream()
    _run_uploads(win)
    assert finish.call_args.args[3:] == (["typed over by hand"], 3)


def test_a_try_kept_for_one_token_never_goes_to_another(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    finish = fakes["upload_finish_times"]
    win._upload_finish_stream()
    _run_uploads(win)  # arrived at the token "tok"
    win._edit_token.setText("tok2")
    finish.side_effect = ValueError("Connection error: down")
    results.write_text("of tok2\n", encoding="utf-8")
    win._upload_finish_stream()
    _run_uploads(win)  # kept for "tok2"
    win._edit_token.setText("tok")
    results.write_text("of tok\n", encoding="utf-8")
    win._http_cfg["sent_priority_finish"] = ""  # the number due at "tok" again
    win._check_resend(resend.FINISH)
    _run_uploads(win)
    assert finish.call_args.args[1:] == ("tok", "dev", ["of tok"], 3)


def test_a_try_a_later_upload_overtook_is_not_kept(win, monkeypatch, results) -> None:
    """Kept, the older lines would go once more after the later ones."""
    fakes = _uploads(win, monkeypatch)
    win._upload_finish_stream()
    results.write_text("both\n", encoding="utf-8")
    win._upload_finish_stream()
    first, last = (call.args for call in win._start_upload.call_args_list)
    win._start_upload.reset_mock()
    last[0]()
    last[1](ValueError("Connection error: down"))
    results.write_text("7#0 10:0:1.000#finish#\n", encoding="utf-8")
    first[0]()
    first[1](ValueError("Connection error: down"))  # it fails after the later one
    win._check_resend(resend.FINISH)
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.args[3:] == (["both"], 2)


def test_a_file_waited_for_uses_no_revision_up(win, monkeypatch, results) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win, lines=1)
    results.rename(kept := results.with_name("kept"))  # the stick pulled out
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    for _ in range(3):
        assert _run_uploads(win) == [mw._NOTHING_TO_SEND]
        win._check_resend(resend.FINISH)
    kept.rename(results)
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.args[3:] == (
        ["7#0 10:0:1.000#finish#"],
        1,
    )


def test_a_file_missing_as_its_upload_reads_it_never_empties_the_stream(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win, lines=1)
    results.rename(kept := results.with_name("kept"))  # gone right after the write
    win._upload_finish_stream()
    assert _run_uploads(win) == [mw._NOTHING_TO_SEND]
    fakes["upload_finish_times"].assert_not_called()
    kept.rename(results)
    win._check_resend(resend.FINISH)  # the pause is over
    _run_uploads(win)
    assert fakes["upload_finish_times"].call_args.args[3] == ["7#0 10:0:1.000#finish#"]


@pytest.mark.parametrize("what_failed", ["a mark", "a priority changed", "nothing"])
def test_a_pause_that_ends_while_a_site_field_is_edited_is_not_the_last(
    win, monkeypatch, results, what_failed
) -> None:
    fakes = _uploads(win, monkeypatch)
    fakes["upload_finish_times"].side_effect = ValueError("Connection error: down")
    if what_failed == "a mark":
        win._upload_finish_stream()
    else:
        _sent_before(win)
        win._spin_priority.setValue(2)
    if what_failed == "a priority changed":  # else it settles during the edit
        win._on_priority_settled()
    _run_uploads(win)
    token = win._http_cfg["token"]
    for being_edited in (token + "x", ""):
        win._http_cfg["token"] = being_edited
        win._resend_retry[resend.FINISH].stop()
        win._check_resend(resend.FINISH)
        win._start_upload.assert_not_called()
        assert win._resend_retry[resend.FINISH].isActive()
    win._http_cfg["token"] = token
    win._check_resend(resend.FINISH)
    assert win._start_upload.call_count == 1


def test_an_upload_not_answered_before_the_close_goes_at_the_next_start(
    win, monkeypatch, tmp_path, results
) -> None:
    config, kept = tmp_path / "groupsList.txt", str(tmp_path / "http_config.txt")
    save_config(str(config), [], str(results), str(tmp_path / "groups.txt"))
    monkeypatch.setattr(mw, "save_http_config", lambda cfg: save_http_config(cfg, kept))
    _uploads(win, monkeypatch)
    win._upload_finish_stream()  # its answer never comes
    monkeypatch.setattr(mw, "load_http_config", lambda: load_http_config(kept))
    monkeypatch.setattr(mw, "_CONFIG_PATH", str(config))
    started: list[tuple] = []
    monkeypatch.setattr(
        mw.MainWindow, "_start_upload", lambda self, *a: started.append(a)
    )
    window = mw.MainWindow()
    try:
        assert len(started) == 1
        started[0][1]((1, 1))  # and it is taken
        assert load_http_config(kept)["owed_finish"] == ""
        assert len(started) == 1
    finally:
        window._sidecar_timer.stop()
        window.deleteLater()


def test_a_refused_upload_is_not_tried_again(win, monkeypatch, results) -> None:
    """Each try is a revision higher: it would pass, and replace, the later file the
    site holds of another copy of this folder."""
    fakes = _uploads(win, monkeypatch)
    said = "HTTP 409: A newer snapshot (revision 9) is already stored"
    fakes["upload_finish_times"].side_effect = mw.RevisionConflictError(said)
    _sent_before(win)
    win._spin_priority.setValue(2)  # unknown to the site now, and no reason to send
    win._resend_timer.stop()
    win._upload_finish_stream()
    _run_uploads(win)
    assert not win._resend_retry[resend.FINISH].isActive()
    win._check_resend(resend.FINISH)
    win._start_upload.assert_not_called()


def test_the_last_upload_stays_owed_when_the_one_before_it_is_answered(
    win, monkeypatch, results
) -> None:
    _uploads(win, monkeypatch)
    win._upload_finish_stream()
    win._upload_finish_stream()
    first, last = (call.args[1] for call in win._start_upload.call_args_list)
    win._start_upload.reset_mock()
    last(ValueError("Connection error: timed out"))
    win._start_upload.assert_not_called()
    first((1, 1))  # the site answers again
    assert win._start_upload.call_count == 1


@pytest.mark.parametrize("the_later_ones_answer", ["arrived", "failed"])
def test_an_earlier_upload_refused_last_leaves_what_is_due_to_be_sent(
    win, monkeypatch, results, the_later_ones_answer
) -> None:
    """Overtaken on a slow link: its refusal is the last answer there is, and the check
    held back while it was on its way runs then."""
    _uploads(win, monkeypatch)
    win._upload_finish_stream()
    win._upload_finish_stream()
    first, last = (call.args[1] for call in win._start_upload.call_args_list)
    win._start_upload.reset_mock()
    if the_later_ones_answer == "arrived":
        last((1, 1))
        win._spin_priority.setValue(2)
        win._on_priority_settled()
    else:
        last(ValueError("Connection error: timed out"))
        win._resend_retry[resend.FINISH].stop()
        win._check_resend(resend.FINISH)  # the pause is over
    win._start_upload.assert_not_called()
    first(mw.RevisionConflictError("HTTP 409: A newer snapshot is already stored"))
    assert win._start_upload.call_count == 1


# -- the sidecars -------------------------------------------------------------------


def test_the_sidecars_name_the_device_beside_the_files_there_are(
    win, tmp_path, results
) -> None:
    (tmp_path / "groups.txt").write_text("A#0 10:0:0#\n", encoding="utf-8")
    win._write_sidecars()
    asked = dict(win._sidecars.asked)
    assert asked[tmp_path / "results.source.txt"] == (
        "device_id=dev\npriority=50\nstream=crossings\npoint=0\n"
    )
    assert asked[tmp_path / "groups.source.txt"] == (
        "device_id=dev\npriority=50\nstream=groups\n"
    )


def test_no_sidecar_beside_a_file_not_there(win) -> None:
    win._write_sidecars()
    assert win._sidecars.asked == []


def test_a_change_writes_the_sidecar_a_second_on_with_the_last_values(
    win, results
) -> None:
    win._write_sidecars()
    win._spin_priority.setValue(3)
    win._spin_priority.setValue(4)
    assert win._sidecar_timer.isActive()
    win._sidecar_timer.stop()
    win._write_sidecars()
    contents = [content for _path, content in win._sidecars.asked]
    assert contents == [
        "device_id=dev\npriority=50\nstream=crossings\npoint=0\n",
        "device_id=dev\npriority=4\nstream=crossings\npoint=0\n",
    ]


def test_every_write_of_the_results_file_asks_its_sidecar_again(win, results) -> None:
    """A stick changed, or a sidecar deleted, gets it back with the next crossing: the
    writer leaves one that holds the values as it is."""
    win._write_sidecars()
    win._schedule_finish_upload()
    win._schedule_finish_upload()
    win._finish_upload_timer.stop()
    assert len(win._sidecars.asked) == 3


def test_a_new_results_file_gets_its_sidecar_with_its_first_write(
    win, tmp_path
) -> None:
    win._finish_upload_timer.stop()
    other = tmp_path / "day2.txt"
    win._edit_results_file.setText(str(other))
    win._sidecar_timer.stop()
    win._number_edits[0].setText("12")
    win._time_edits[0].setText("0 0:0:1#finish")
    win._on_save(0)
    assert [path for path, _ in win._sidecars.asked] == [tmp_path / "day2.source.txt"]


def test_save_group_writes_the_groups_sidecar(win, tmp_path) -> None:
    win._start_upload = Mock()
    win._combo_group.setCurrentText("GroupA")
    win._edit_group_time.setText("0 10:0:0")
    win._on_save_group()
    assert (tmp_path / "groups.source.txt") in [path for path, _ in win._sidecars.asked]


def test_an_answer_delivered_after_the_close_starts_no_upload(
    win, monkeypatch, results
) -> None:
    """Qt delivers an answer emitted while the close waits after it: a re-send started
    then would be a thread no close waits for, and the app would abort at exit."""
    monkeypatch.setattr(
        mw.QMessageBox, "question", lambda *a, **k: mw.QMessageBox.StandardButton.Yes
    )
    _uploads(win, monkeypatch)
    win._upload_finish_stream()  # carrying 50
    calls = list(win._start_upload.call_args_list)
    win._spin_priority.setValue(2)  # changed while it is in flight
    win.closeEvent(Mock())
    win._start_upload.reset_mock()
    func, on_done = calls[0].args
    on_done(func())  # its answer, after the close
    win._start_upload.assert_not_called()


def test_a_close_writes_a_waiting_sidecar_and_closes_the_writer(
    win, monkeypatch, results
) -> None:
    monkeypatch.setattr(
        mw.QMessageBox, "question", lambda *a, **k: mw.QMessageBox.StandardButton.Yes
    )
    closed: list[bool] = []

    def close(*args, **kwargs) -> list[str]:
        closed.append(True)
        return ["x: down"]

    win._sidecars.close = close
    win._spin_priority.setValue(5)
    event = Mock()
    win.closeEvent(event)
    assert win._sidecars.asked[-1][1].startswith("device_id=dev\npriority=5\n")
    assert closed == [True]
    logged = [win._log.item(i).text() for i in range(win._log.count())]
    assert any("a sidecar was not written: x: down" in line for line in logged)


# -- the quickstart's steps, end to end (code review 3) ---------------------------


def _logged(window) -> list[str]:
    return [window._log.item(i).text() for i in range(window._log.count())]


def test_a_groups_stream_sent_before_goes_again_with_the_new_number(
    win, monkeypatch, tmp_path, results
) -> None:
    (tmp_path / "groups.txt").write_text("GroupA#0 10:0:0#\n", encoding="utf-8")
    fakes = _uploads(win, monkeypatch)
    _sent_before(win, resend.GROUP)
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    _run_uploads(win)
    groups = fakes["upload_group_times"]
    assert groups.call_count == 1
    assert groups.call_args.args[3] == ["GroupA#0 10:0:0#"]
    assert groups.call_args.kwargs == {"priority": 2}
    fakes["upload_finish_times"].assert_not_called()  # never sent: not sent again


def test_each_try_is_logged_and_the_number_reaches_the_site_once_it_is_back(
    win, monkeypatch, results
) -> None:
    fakes = _uploads(win, monkeypatch)
    _sent_before(win)
    fakes["upload_finish_times"].side_effect = ValueError("Connection error: down")
    win._spin_priority.setValue(2)
    win._on_priority_settled()
    _run_uploads(win)
    win._resend_retry[resend.FINISH].stop()
    win._check_resend(resend.FINISH)  # the pause over, the network still down
    _run_uploads(win)
    assert sum("site upload error" in line for line in _logged(win)) == 2
    fakes["upload_finish_times"].side_effect = None  # the network back
    win._resend_retry[resend.FINISH].stop()
    win._check_resend(resend.FINISH)
    _run_uploads(win)
    assert win._http_cfg["sent_priority_finish"] == "2"
    assert not win._resend_retry[resend.FINISH].isActive()
    win._start_upload.assert_not_called()  # nothing more after the success


def test_both_sidecars_are_asked_at_start_from_any_working_folder(
    monkeypatch, tmp_path, results
) -> None:
    groups = tmp_path / "groups.txt"
    groups.write_text("GroupA#0 10:0:0#\n", encoding="utf-8")
    config = tmp_path / "groupsList.txt"
    save_config(str(config), [], str(results), str(groups))
    cfg = {"device_id": "dev", "priority": "3", "point_number": "2"}
    monkeypatch.setattr(mw, "load_http_config", lambda *a, **k: dict(cfg))
    monkeypatch.setattr(mw, "save_http_config", lambda *a, **k: True)
    monkeypatch.setattr(mw, "load_sources", lambda *a, **k: dict(sources.DEFAULTS))
    monkeypatch.setattr(mw, "_CONFIG_PATH", str(config))
    monkeypatch.chdir(tmp_path.anchor)  # started from another working folder
    window = mw.MainWindow()
    try:
        asked = dict(window._sidecars.asked)  # type: ignore[attr-defined]
        assert asked[tmp_path / "results.source.txt"] == (
            "device_id=dev\npriority=3\nstream=crossings\npoint=2\n"
        )
        assert asked[tmp_path / "groups.source.txt"] == (
            "device_id=dev\npriority=3\nstream=groups\n"
        )
    finally:
        for timer in (window._sidecar_timer, window._finish_upload_timer):
            timer.stop()
        window.deleteLater()


def test_a_path_typed_letter_by_letter_gives_one_sidecar_beside_the_file(
    win, tmp_path
) -> None:
    folder = tmp_path / "sub"
    folder.mkdir()
    target = folder / "day2.txt"
    target.write_text("7#0 10:0:1.000#finish#\n", encoding="utf-8")
    (folder / "day").write_text("x\n", encoding="utf-8")  # a file passed on the way
    win._edit_results_file.clear()
    win._sidecar_timer.stop()
    win._sidecars.asked.clear()
    typed = str(target)
    for n in range(1, len(typed) + 1):  # each letter's textChanged
        win._edit_results_file.setText(typed[:n])
    assert win._sidecars.asked == []  # nothing while typing
    assert win._sidecar_timer.isActive()
    win._sidecar_timer.stop()
    win._write_sidecars()  # the timer's one shot, a second after the last letter
    assert [path for path, _ in win._sidecars.asked] == [folder / "day2.source.txt"]
