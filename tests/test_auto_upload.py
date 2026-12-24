"""Qt-level tests for the auto-upload wiring in MainWindow.

The pure HTTP client and config helpers are tested elsewhere; here we verify referee
actions actually trigger an upload of the right stream/endpoint/revision. main_window is
excluded from coverage, so a silent regression (no upload, or wrong endpoint) would
otherwise go unnoticed.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication

from app import main_window as mw

# The win fixture lives in conftest, shared with the other MainWindow tests.


# -- handlers schedule / trigger an upload ---------------------------------


def test_slot_save_schedules_finish_upload(win):
    win._schedule_finish_upload = Mock()
    win._number_edits[0].setText("12")
    win._time_edits[0].setText("0 0:0:1#finish")
    win._on_save(0)
    win._schedule_finish_upload.assert_called_once()


def test_dsq_schedules_finish_upload(win):
    win._schedule_finish_upload = Mock()
    win._edit_dsq.setText("7")
    win._on_dsq()
    win._schedule_finish_upload.assert_called_once()


def test_save_and_shift_schedules_finish_upload(win):
    win._schedule_finish_upload = Mock()
    win._number_edits[0].setText("3")
    win._time_edits[0].setText("0 0:0:2#finish")
    win._on_save_and_shift()
    win._schedule_finish_upload.assert_called_once()


def test_save_all_schedules_finish_upload(win):
    win._schedule_finish_upload = Mock()
    win._number_edits[0].setText("1")
    win._time_edits[0].setText("0 0:0:1#finish")
    win._number_edits[1].setText("2")
    win._time_edits[1].setText("0 0:0:2#finish")
    win._on_save_all_and_empty()
    win._schedule_finish_upload.assert_called()


def test_save_group_uploads_group_stream(win):
    win._upload_group_stream = Mock()
    win._combo_group.setCurrentText("GroupA")
    win._edit_group_time.setText("0 0:0:5.000")
    win._on_save_group()
    win._upload_group_stream.assert_called_once()


# -- _upload_finish_stream picks endpoint by point_number ------------------


def test_finish_stream_point0_uses_finish_endpoint(win, tmp_path, monkeypatch):
    # The real call is deferred into a zero-arg lambda so read_file_lines runs in
    # the worker thread; run that lambda to see which endpoint it targets.
    win._start_upload = Mock()
    fake = Mock(return_value=1)
    monkeypatch.setattr(mw, "upload_finish_times", fake)
    win._http_cfg["point_number"] = "0"
    (tmp_path / "results.txt").write_text("1#0 0:0:1#\n", encoding="utf-8")
    win._upload_finish_stream()
    win._start_upload.call_args.args[0]()
    fake.assert_called_once_with(
        "https://s", "tok", "dev", ["1#0 0:0:1#"], 1, priority=50
    )


def test_finish_stream_point_n_uses_remote_endpoint(win, tmp_path, monkeypatch):
    win._start_upload = Mock()
    fake = Mock(return_value=1)
    monkeypatch.setattr(mw, "upload_remote_points", fake)
    win._http_cfg["point_number"] = "3"
    (tmp_path / "results.txt").write_text("1#0 0:1:0#\n", encoding="utf-8")
    win._upload_finish_stream()
    win._start_upload.call_args.args[0]()
    # upload_remote_points(site, token, device, point_number, items, revision)
    fake.assert_called_once_with(
        "https://s", "tok", "dev", 3, ["1#0 0:1:0#"], 1, priority=50
    )


def test_group_stream_uses_group_endpoint_and_bumps_revision(
    win, tmp_path, monkeypatch
):
    win._start_upload = Mock()
    fake = Mock(return_value=1)
    monkeypatch.setattr(mw, "upload_group_times", fake)
    (tmp_path / "groups.txt").write_text("GroupA#0 0:0:5#\n", encoding="utf-8")
    win._upload_group_stream()
    win._start_upload.call_args.args[0]()
    # revision incremented from 0
    fake.assert_called_once_with(
        "https://s", "tok", "dev", ["GroupA#0 0:0:5#"], 1, priority=50
    )
    assert win._http_cfg["rev_group"] == "1"


def test_revision_increments_across_uploads(win, tmp_path, monkeypatch):
    win._start_upload = Mock()
    fake = Mock(return_value=1)
    monkeypatch.setattr(mw, "upload_finish_times", fake)
    (tmp_path / "results.txt").write_text("1#0 0:0:1#\n", encoding="utf-8")
    win._upload_finish_stream()
    win._upload_finish_stream()
    assert win._http_cfg["rev_finish"] == "2"
    # each deferred lambda captured its own revision (1, then 2)
    win._start_upload.call_args_list[0].args[0]()
    win._start_upload.call_args_list[1].args[0]()
    # upload_finish_times(site, token, device, items, revision) -> revision at [4]
    assert fake.call_args_list[0].args[4] == 1
    assert fake.call_args_list[1].args[4] == 2


def test_a_conflict_tells_the_way_out_unless_a_later_upload_overtook_it(win):
    """The site keeps the later file of a device id: with the last one sent refused, it
    holds another computer's, and an id of its own is this one's way out."""
    win._start_upload = Mock()
    win._upload_finish_stream()
    win._upload_finish_stream()
    first, last = (call.args[1] for call in win._start_upload.call_args_list)
    refused = mw.RevisionConflictError("HTTP 409: A newer snapshot is stored")

    def logged():
        return [win._log.item(i).text() for i in range(win._log.count())]

    before = len(logged())
    first(refused)  # the second one got there before it
    assert logged()[before:] == [f"  site upload error: {refused}"]
    last(refused)
    assert logged()[before + 1] == f"  site upload error: {refused}"
    assert "Press Generate" in "".join(logged()[before + 2 :])


def test_no_upload_without_credentials(win, tmp_path):
    win._start_upload = Mock()
    win._http_cfg["token"] = ""  # missing token
    (tmp_path / "results.txt").write_text("1#0 0:0:1#\n", encoding="utf-8")
    win._upload_finish_stream()
    win._start_upload.assert_not_called()


# -- shutdown waits for in-flight uploads ---------------------------------


def test_close_waits_for_running_upload(win, monkeypatch):
    # Regression guard: closeEvent must not accept while an upload thread is still
    # running (destroying a running QThread aborts the app). The worker runs longer than
    # the old 2s cap, so a premature accept would leave it running.
    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        lambda *a, **k: mw.QMessageBox.StandardButton.Yes,
    )
    done: list[bool] = []

    def slow() -> int:
        time.sleep(2.5)
        done.append(True)
        return 0

    win._start_upload(slow)
    worker = win._upload_workers[0]
    event = Mock()
    win.closeEvent(event)
    assert done == [True]  # closeEvent blocked until the worker finished
    assert not worker.isRunning()
    event.accept.assert_called_once()
    event.ignore.assert_not_called()


# -- Get groups (fetch group list into the dropdown) -----------------------


def _get_groups(win) -> None:
    """Press Get groups and wait for the download, which runs off the UI thread."""
    win._on_get_groups()
    deadline = time.monotonic() + 10
    while win._fetches and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not win._fetches


def test_get_groups_leaves_the_window_free_while_the_site_answers(win, monkeypatch):
    answer = threading.Event()
    monkeypatch.setattr(mw, "fetch_groups", lambda *a: answer.wait(10) and ["G1"])
    monkeypatch.setattr(mw.QMessageBox, "information", lambda *a, **k: None)
    win._on_get_groups()  # returns at once
    assert win._fetches
    assert not win._btn_get_groups.isEnabled()
    answer.set()
    deadline = time.monotonic() + 10
    while win._fetches and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert win._combo_group.itemText(0) == "G1"
    assert win._btn_get_groups.isEnabled()


def test_get_groups_replaces_dropdown(win, monkeypatch):
    win._combo_group.clear()
    win._combo_group.addItem("Old")
    monkeypatch.setattr(mw, "fetch_groups", lambda site, token: ["G1", "G2"])
    monkeypatch.setattr(mw.QMessageBox, "information", lambda *a, **k: None)
    _get_groups(win)
    items = [win._combo_group.itemText(i) for i in range(win._combo_group.count())]
    assert items == ["G1", "G2"]


def test_get_groups_offline_leaves_dropdown_unchanged(win, monkeypatch):
    win._combo_group.clear()
    win._combo_group.addItem("Keep")
    warned: list = []

    def _boom(site, token):
        raise ValueError("Connection error: offline")

    monkeypatch.setattr(mw, "fetch_groups", _boom)
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a))
    _get_groups(win)
    items = [win._combo_group.itemText(i) for i in range(win._combo_group.count())]
    assert items == ["Keep"]  # unchanged
    assert not warned  # it came seconds after the click: no dialog mid-race
    assert "offline" in win._lbl_groups_state.text()
    assert "groups not loaded" in win._log.item(win._log.count() - 1).text()


def test_get_groups_empty_result_clears_dropdown(win, monkeypatch):
    # A successful empty response is a valid "no groups" answer, not a failure: the
    # dropdown must be cleared so a start with no groups drops old groups.
    win._combo_group.clear()
    win._combo_group.addItem("Keep")
    warned: list = []
    monkeypatch.setattr(mw, "fetch_groups", lambda site, token: [])
    monkeypatch.setattr(mw.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a))
    _get_groups(win)
    items = [win._combo_group.itemText(i) for i in range(win._combo_group.count())]
    assert items == []
    assert not warned  # empty is a success, so no warning popup


def test_get_groups_missing_credentials_warns(win, monkeypatch):
    win._http_cfg["site_url"] = ""
    win._combo_group.clear()
    win._combo_group.addItem("Keep")
    called: list = []
    monkeypatch.setattr(mw, "fetch_groups", lambda s, t: called.append(True) or [])
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: None)
    _get_groups(win)
    assert not called  # never hit the network without a URL/token
    items = [win._combo_group.itemText(i) for i in range(win._combo_group.count())]
    assert items == ["Keep"]


def test_get_groups_saves_config(win, monkeypatch):
    from app.models import load_config

    monkeypatch.setattr(mw, "fetch_groups", lambda site, token: ["G1", "G2"])
    monkeypatch.setattr(mw.QMessageBox, "information", lambda *a, **k: None)
    win._edit_results_file.setText("data/results.txt")
    win._edit_groups_file.setText("data/groups.txt")
    _get_groups(win)
    groups, results, group_start = load_config(win._config_path)
    assert groups == ["G1", "G2"]
    assert results == "data/results.txt"
    assert group_start == "data/groups.txt"


# -- DSQ reason (write "number#time#DSQ: reason#") -------------------------


def _results_lines(win) -> list[str]:
    from app.models import read_file_lines

    return read_file_lines(win._results_path())


def test_dsq_with_reason_writes_reason_status(win):
    win._edit_dsq.setText("42")
    win._edit_dsq_reason.setText("cut the course")
    win._on_dsq()
    lines = _results_lines(win)
    assert len(lines) == 1
    assert lines[0].startswith("42#")
    assert lines[0].endswith("#DSQ: cut the course#")


def test_dsq_without_reason_writes_bare_dsq(win):
    win._edit_dsq.setText("42")
    win._on_dsq()
    lines = _results_lines(win)
    assert lines[0].endswith("#DSQ#")


def test_dsq_clears_both_fields_on_success(win):
    win._edit_dsq.setText("42")
    win._edit_dsq_reason.setText("boarding")
    win._on_dsq()
    assert win._edit_dsq.text() == ""
    assert win._edit_dsq_reason.text() == ""


def test_dsq_reason_hash_is_sanitized(win):
    win._edit_dsq.setText("42")
    win._edit_dsq_reason.setText("a#b")
    win._on_dsq()
    line = _results_lines(win)[0]
    # exactly 4 fields: number, time, status, trailing empty
    assert line.count("#") == 3
    assert line.endswith("#DSQ: a b#")
