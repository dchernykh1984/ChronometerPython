"""Runtime files belong to the portable app even when launched elsewhere."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import main_window as mw
from app import paths
from app.models import (
    append_to_finish_file,
    append_to_group_file,
    load_config,
    load_http_config,
    read_file_lines,
    same_file,
    save_config,
    save_http_config,
)


@pytest.fixture
def race_dir(tmp_path, monkeypatch):
    race = tmp_path / "race"
    race.mkdir()
    unrelated = tmp_path / "working"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    monkeypatch.setattr(paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        paths.sys,
        "executable",
        str(race / "Chronometer.app/Contents/MacOS/Chronometer"),
    )
    return race


def test_group_start_creates_backup_next_to_app(win, race_dir, monkeypatch):
    win._chk_disable_backup.setChecked(False)
    monkeypatch.setattr(mw, "get_current_time", lambda **kw: "0 12:00:00.000")
    win._combo_group.clear()
    win._combo_group.addItem("GroupA")
    win._on_start_group()

    backups = list((race_dir / "temp").glob("stc*.txt"))
    assert len(backups) == 1
    assert "GroupA#0 12:00:00.000#" in backups[0].read_text(encoding="utf-8")
    assert not (Path.cwd() / "temp").exists()


def test_relative_timing_files_and_upload_snapshots_use_app_folder(race_dir):
    assert append_to_finish_file("data/results.txt", "12", "0 12:01:00#finish")
    assert append_to_group_file("data/groups.txt", "GroupA", "0 12:00:00")
    assert read_file_lines("data/results.txt") == ["12#0 12:01:00#finish#"]
    assert read_file_lines("data/groups.txt") == ["GroupA#0 12:00:00#"]
    assert (race_dir / "data/results.txt").exists()
    assert not (Path.cwd() / "data").exists()


def test_relative_config_keeps_portable_file_names(race_dir):
    assert save_config(
        "data/groupsList.txt", ["GroupA"], "data/results.txt", "data/groups.txt"
    )
    assert load_config("data/groupsList.txt") == (
        ["GroupA"],
        "data/results.txt",
        "data/groups.txt",
    )
    assert (race_dir / "data/groupsList.txt").exists()


def test_relative_http_config_is_kept_with_the_event(race_dir):
    assert save_http_config({"device_id": "test-device"}, "data/http_config.txt")
    assert load_http_config("data/http_config.txt")["device_id"] == "test-device"
    assert (race_dir / "data/http_config.txt").exists()
    assert not (Path.cwd() / "data").exists()


def test_files_picked_inside_the_folder_go_along_with_its_copy(
    win, race_dir, monkeypatch
):
    """The dialog answers with a whole path: kept so, the copy of the folder made for
    the next event would write its marks into this event's file."""
    win._chk_freeze.setChecked(False)
    pickers = {
        win._on_select_results_file: win._edit_results_file,
        win._on_select_groups_file: win._edit_groups_file,
        win._on_select_start_protocol: win._edit_start_protocol,
    }
    inside, outside = (str(race_dir / "data/list"), str(race_dir.parent / "list"))
    for folder, kept in ((inside, "data/list"), (outside, "../list")):
        for n, (pick, field) in enumerate(pickers.items()):
            for dialog in ("getSaveFileName", "getOpenFileName"):
                monkeypatch.setattr(
                    mw.QFileDialog, dialog, lambda *a, p=f"{folder}{n}.txt": (p, "")
                )
            pick()
            assert field.text() == f"{kept}{n}.txt"


def test_paths_kept_whole_before_are_saved_from_the_folder(win, race_dir):
    """Typed by hand, or by a version that kept them so: the same files, nothing to ask
    about at the exit, and written from the folder at the next save."""
    results, groups = f"{race_dir}/data/r.txt", f"{race_dir.parent}/lists/g.txt"
    win._config_path = "data/groupsList.txt"
    (race_dir / "data").mkdir(exist_ok=True)
    (race_dir / win._config_path).write_text(
        f"A\nconfigFiles\n{results}\n{groups}\n", encoding="utf-8"
    )
    win._load_config(win._config_path)
    assert win._race_config_saved()
    assert win._on_save_config()
    assert load_config(win._config_path) == (["A"], "data/r.txt", "../lists/g.txt")
    assert win._race_config_saved()
    win._edit_start_protocol.setText(groups)
    win._on_start_protocol_path()
    assert win._sources["start_protocol"] == "../lists/g.txt"
    # The upload's target is the file, not its spelling: what is owed still goes.
    for whole, kept in ((results, "data/r.txt"), (groups, "../lists/g.txt")):
        assert paths.compared(whole) == paths.compared(kept) == kept


def test_the_other_files_own_path_is_refused_however_it_is_spelt(
    win, race_dir, monkeypatch
):
    win._chk_freeze.setChecked(False)
    win._edit_groups_file.setText("data/groups.txt")
    win._edit_results_file.setText("data/results.txt")
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a: None)
    monkeypatch.setattr(
        mw.QFileDialog,
        "getSaveFileName",
        lambda *a: (str(race_dir / "data/groups.txt"), ""),
    )
    win._on_select_results_file()
    assert win._edit_results_file.text() == "data/results.txt"
    # Whole, as a config saved before the picked files were kept from the folder has it.
    win._edit_groups_file.setText(str(race_dir / "data/groups.txt"))
    win._on_select_results_file()
    assert win._edit_results_file.text() == "data/results.txt"


def test_the_other_files_own_path_is_refused_in_a_folder_reached_by_a_link(
    win, race_dir, monkeypatch
):
    """A cloud folder in one's home, a mapped drive: the picked path is resolved, the
    other one is still kept whole by the link, as a version before this one kept it."""
    link = race_dir.parent / "link"
    link.symlink_to(race_dir)
    win._chk_freeze.setChecked(False)
    fields = {"groups": win._edit_groups_file, "results": win._edit_results_file}
    for name, field in fields.items():
        field.setText(f"{link}/data/{name}.txt")
    said = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a: said.append(a[2]))
    picks = {
        "groups": win._on_select_results_file,
        "results": win._on_select_groups_file,
    }
    for other, pick in picks.items():
        monkeypatch.setattr(
            mw.QFileDialog,
            "getSaveFileName",
            lambda *a, p=f"{link}/data/{other}.txt": (p, ""),
        )
        pick()
    assert said == ["Output files for groups and results must not be the same!"] * 2


def test_a_path_in_the_folder_compares_alike_at_the_root_of_a_drive(monkeypatch):
    # The folder of a program put at a stick's root ends in a slash of its own.
    monkeypatch.setattr(paths, "base_dir", lambda: Path("/"))
    assert paths.compared("data/groups.txt") == "data/groups.txt"


def test_one_file_is_one_in_a_macs_folder_with_a_letter_in_two_parts(
    monkeypatch, tmp_path
):
    apart, joined = "\u0438\u0306", "\u0439"
    monkeypatch.setattr(paths, "base_dir", lambda: tmp_path / f"race {apart}")
    whole = str(tmp_path / f"race {joined}" / "data" / "groups.txt")
    assert same_file("data/groups.txt", whole)
    assert not same_file("data/results.txt", whole)
