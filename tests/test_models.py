"""Tests for WindowsChronometer models (pure logic, no GUI)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app.models import (
    append_to_finish_file,
    append_to_group_file,
    dsq_status,
    get_current_time,
    load_config,
    save_backup,
    save_config,
)


class TestDsqStatus:
    def test_no_reason_is_bare_dsq(self) -> None:
        assert dsq_status("") == "DSQ"
        assert dsq_status("   ") == "DSQ"

    def test_reason_is_appended(self) -> None:
        assert dsq_status("cut the course") == "DSQ: cut the course"

    def test_reason_is_trimmed(self) -> None:
        assert dsq_status("  rude  ") == "DSQ: rude"

    def test_hash_is_stripped_from_reason(self) -> None:
        # '#' is the field separator and must never survive into the record.
        assert "#" not in dsq_status("a#b")[len("DSQ: ") :]
        assert dsq_status("a#b") == "DSQ: a b"

    def test_newlines_are_stripped(self) -> None:
        assert (
            dsq_status("line1\nline2\r\nline3") == "DSQ: line1 line2 line3"
        )  # a CRLF is one break


# ---------------------------------------------------------------------------
# get_current_time
# ---------------------------------------------------------------------------


class TestGetCurrentTime:
    def test_returns_string(self) -> None:
        t = get_current_time()
        assert isinstance(t, str)
        assert "#" not in t

    def test_has_dot_for_accuracy_3(self) -> None:
        t = get_current_time(3)
        assert "." in t

    def test_no_dot_for_accuracy_0(self) -> None:
        t = get_current_time(0)
        assert "." not in t

    def test_format_day_h_m_s(self) -> None:
        t = get_current_time(0)
        parts = t.split(" ")
        assert len(parts) == 2
        assert ":" in parts[1]

    def test_ms_three_digits(self) -> None:
        t = get_current_time(3)
        frac = t.split(".")[-1]
        assert len(frac) == 3

    def test_applies_timezone_offset(self, monkeypatch) -> None:
        # 90000s UTC = day 1, 01:00:00. UTC+5 (timezone=-18000) -> 06:00:00 local.
        import time as _time
        import types

        monkeypatch.setattr(_time, "time", lambda: 90_000.0)
        monkeypatch.setattr(_time, "timezone", -18_000)  # UTC+5
        monkeypatch.setattr(
            _time, "localtime", lambda: types.SimpleNamespace(tm_isdst=0)
        )
        result = get_current_time(0)
        assert result == "1 6:0:0"

    def test_summer_time_adds_hour_when_dst_active(self, monkeypatch) -> None:
        import time as _time
        import types

        monkeypatch.setattr(_time, "time", lambda: 90_000.0)
        monkeypatch.setattr(_time, "timezone", 0)
        monkeypatch.setattr(
            _time, "localtime", lambda: types.SimpleNamespace(tm_isdst=1)
        )
        result = get_current_time(0, summer_time=True)
        # 90000 + 3600 = 93600 = day 1, 02:00:00
        assert result == "1 2:0:0"

    def test_summer_time_no_extra_hour_when_dst_inactive(self, monkeypatch) -> None:
        import time as _time
        import types

        monkeypatch.setattr(_time, "time", lambda: 90_000.0)
        monkeypatch.setattr(_time, "timezone", 0)
        monkeypatch.setattr(
            _time, "localtime", lambda: types.SimpleNamespace(tm_isdst=0)
        )
        result = get_current_time(0, summer_time=True)
        # DST not active -> no extra hour, stays at day 1, 01:00:00
        assert result == "1 1:0:0"


# ---------------------------------------------------------------------------
# append_to_finish_file
# ---------------------------------------------------------------------------


class TestAppendToFinishFile:
    def test_creates_and_appends(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        ok = append_to_finish_file(path, "42", "15921 11:35:29.615#nextLap")
        assert ok is True
        content = Path(path).read_text(encoding="utf-8")
        assert "42#15921 11:35:29.615#nextLap#" in content

    def test_appends_multiple(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        append_to_finish_file(path, "1", "T1#nextLap")
        append_to_finish_file(path, "2", "T2#finish")
        content = Path(path).read_text(encoding="utf-8")
        assert "1#T1#nextLap#" in content
        assert "2#T2#finish#" in content

    def test_empty_path_returns_false(self) -> None:
        ok = append_to_finish_file("", "1", "time")
        assert ok is False

    def test_invalid_path_returns_false(self) -> None:
        ok = append_to_finish_file("/nonexistent_root/path/file.txt", "1", "T")
        assert ok is False


# ---------------------------------------------------------------------------
# append_to_group_file
# ---------------------------------------------------------------------------


class TestAppendToGroupFile:
    def test_creates_and_appends(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        ok = append_to_group_file(path, "GroupA", "15921 11:11:5.846")
        assert ok is True
        content = Path(path).read_text(encoding="utf-8")
        assert "GroupA#15921 11:11:5.846#" in content

    def test_empty_path_returns_false(self) -> None:
        assert append_to_group_file("", "G", "T") is False


# ---------------------------------------------------------------------------
# save_backup
# ---------------------------------------------------------------------------


class TestSaveBackup:
    def test_creates_file(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        slots = [("1", "T1#nextLap"), ("2", "T2#nextLap"), ("", ""), ("", ""), ("", "")]
        ok = save_backup(
            path=path,
            log_items=["1#T0#nextLap#"],
            group_number="GroupA",
            group_time="15921 11:11:5.846",
            slots=slots,
            finish_mode=False,
        )
        assert ok is True
        content = Path(path).read_text(encoding="utf-8")
        assert "1#T0#nextLap#" in content
        assert "GroupA#15921 11:11:5.846#" in content
        assert "1#T1#nextLap#nextLap#" in content

    def test_finish_mode(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        slots = [("5", "T5#finish")] + [("", "")] * 4
        ok = save_backup(path, [], "", "", slots, finish_mode=True)
        assert ok is True
        content = Path(path).read_text(encoding="utf-8")
        assert "finish#" in content

    def test_a_write_cut_short_leaves_no_backup_under_its_name(
        self, tmp_path, monkeypatch
    ) -> None:
        real_open = Path.open

        class Full:  # the disk fills a few bytes in
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()

            def write(self, text):
                self.f.write(text[:3])
                raise OSError("No space left on device")

        monkeypatch.setattr(
            Path, "open", lambda self, *a, **k: Full(real_open(self, *a, **k))
        )
        path = tmp_path / "stc1761725400.txt"
        ok = save_backup(str(path), ["1#T0#nextLap#"], "", "", [("", "")] * 5, False)
        monkeypatch.undo()
        assert ok is False
        assert list(tmp_path.iterdir()) == []  # nothing a judge could take for one

    def test_a_backup_makes_no_hand_stamp_wait_for_the_disk(
        self, tmp_path, monkeypatch
    ) -> None:
        import os
        import time

        path = tmp_path / "stc1761725400.txt"
        waited: list[float] = []
        monkeypatch.setattr(os, "fsync", waited.append)
        monkeypatch.setattr(time, "sleep", waited.append)
        assert save_backup(str(path), ["1#T0#nextLap#"], "", "", [("", "")] * 5, False)

        def held(source, target):
            raise PermissionError("sharing violation")  # a scanner on the new file

        monkeypatch.setattr(os, "replace", held)
        assert not save_backup(str(path), [], "", "", [("", "")] * 5, False)
        assert waited == []  # a stamp is taken when handled, on the same thread
        assert [p.name for p in tmp_path.iterdir()] == [path.name]  # no .tmp left

    def test_invalid_path_returns_false(self) -> None:
        ok = save_backup(
            "/nonexistent_root/file.txt", [], "", "", [("", "")] * 5, False
        )
        assert ok is False


# ---------------------------------------------------------------------------
# load_config
# ---------------------------------------------------------------------------


class TestLoadConfig:
    def _tmp(self, content: str, encoding: str = "utf-8") -> str:
        f = tempfile.NamedTemporaryFile(
            mode="w", encoding=encoding, suffix=".txt", delete=False
        )
        f.write(content)
        f.close()
        return f.name

    def test_groups_only(self) -> None:
        path = self._tmp("GroupA\nGroupB\nGroupC\n")
        groups, results, group_start = load_config(path)
        assert groups == ["GroupA", "GroupB", "GroupC"]
        assert results == ""
        assert group_start == ""

    def test_config_files_section(self) -> None:
        path = self._tmp("GroupA\nGroupB\nconfigFiles\nresults.txt\ngroups.txt\n")
        groups, results, group_start = load_config(path)
        assert groups == ["GroupA", "GroupB"]
        assert results == "results.txt"
        assert group_start == "groups.txt"

    def test_nonexistent_returns_empty(self) -> None:
        groups, results, group_start = load_config("/nonexistent/path.txt")
        assert groups == []
        assert results == ""
        assert group_start == ""

    def test_config_files_at_start(self) -> None:
        path = self._tmp("configFiles\nresults.txt\ngroups.txt\n")
        groups, results, group_start = load_config(path)
        assert groups == []
        assert results == "results.txt"
        assert group_start == "groups.txt"

    def test_cp1251_encoding(self) -> None:
        content = (
            "\u0413\u0440\u0443\u043f\u043f\u0430 \u0410\n"
            "\u0413\u0440\u0443\u043f\u043f\u0430 \u0411\n"
        )
        path = self._tmp(content, encoding="cp1251")
        groups, _, _ = load_config(path)
        assert len(groups) == 2


# ---------------------------------------------------------------------------
# save_config
# ---------------------------------------------------------------------------


class TestSaveConfig:
    def test_round_trips_with_load_config(self, tmp_path: Path) -> None:
        path = str(tmp_path / "groupsList.txt")
        ok = save_config(
            path, ["GroupA", "GroupB"], "data/results.txt", "data/groups.txt"
        )
        assert ok is True
        groups, results, group_start = load_config(path)
        assert groups == ["GroupA", "GroupB"]
        assert results == "data/results.txt"
        assert group_start == "data/groups.txt"

    def test_file_format(self, tmp_path: Path) -> None:
        path = tmp_path / "groupsList.txt"
        save_config(str(path), ["A", "B"], "r.txt", "g.txt")
        assert path.read_text(encoding="utf-8") == "A\nB\nconfigFiles\nr.txt\ng.txt\n"

    def test_empty_groups(self, tmp_path: Path) -> None:
        path = str(tmp_path / "groupsList.txt")
        save_config(path, [], "r.txt", "g.txt")
        groups, results, group_start = load_config(path)
        assert groups == []
        assert results == "r.txt"
        assert group_start == "g.txt"

    def test_creates_parent_dirs(self, tmp_path: Path) -> None:
        path = str(tmp_path / "nested" / "sub" / "groupsList.txt")
        assert save_config(path, ["A"], "r.txt", "g.txt") is True
        assert Path(path).exists()

    def test_invalid_path_returns_false(self) -> None:
        ok = save_config("/nonexistent_root/x/groupsList.txt", ["A"], "r", "g")
        assert ok is False


# ---------------------------------------------------------------------------
# HTTP config + file reading (site upload support)
# ---------------------------------------------------------------------------


class TestHttpConfig:
    def test_generates_and_persists_device_id(self, tmp_path) -> None:
        from app.models import load_http_config

        p = tmp_path / "http.txt"
        cfg = load_http_config(str(p))
        assert cfg["device_id"]
        assert p.exists()
        # reloading returns the same device_id (persisted, not regenerated)
        assert load_http_config(str(p))["device_id"] == cfg["device_id"]

    def test_round_trips_known_keys(self, tmp_path) -> None:
        from app.models import load_http_config, save_http_config

        p = tmp_path / "http.txt"
        cfg = load_http_config(str(p))
        cfg.update(site_url="https://x", token="t", point_number="2", rev_finish="7")
        save_http_config(cfg, str(p))
        got = load_http_config(str(p))
        assert got["site_url"] == "https://x"
        assert got["token"] == "t"
        assert got["point_number"] == "2"
        assert got["rev_finish"] == "7"

    def test_a_new_folder_reads_priority_50_and_keeps_one_set(self, tmp_path) -> None:
        from app.models import load_http_config, priority_value, save_http_config

        p = tmp_path / "http.txt"
        cfg = load_http_config(str(p))
        assert priority_value(cfg) == (50, "")
        cfg["priority"] = "2"
        save_http_config(cfg, str(p))
        assert priority_value(load_http_config(str(p))) == (2, "")

    @pytest.mark.parametrize("text", ["0", "100", "abc", "", "2.5", "\u0663", "-1"])
    def test_a_priority_out_of_1_to_99_reads_as_50_and_says_why(self, text) -> None:
        from app.models import priority_value

        number, why = priority_value({"priority": text})
        assert number == 50
        assert "no whole number from 1 to 99" in why

    def test_an_old_file_without_the_priority_reads_50_quietly(self, tmp_path) -> None:
        from app.models import load_http_config, priority_value

        p = tmp_path / "http.txt"
        p.write_text("device_id=abc\n", encoding="utf-8")
        assert priority_value(load_http_config(str(p))) == (50, "")
        assert priority_value({}) == (50, "")

    def test_a_save_failing_midway_leaves_the_old_file_whole(self, tmp_path) -> None:
        """Written around every upload: a failure keeps the device id and the token."""
        from app.models import load_http_config, save_http_config

        p = tmp_path / "http.txt"
        cfg = load_http_config(str(p))
        cfg.update(token="tok", site_url="https://x")
        assert save_http_config(cfg, str(p))

        class Broken(str):
            def __format__(self, spec: str) -> str:
                raise OSError("the disk went away")

        broken = dict(cfg, token=Broken("tok2"))  # it fails at the second line
        assert not save_http_config(broken, str(p))
        again = load_http_config(str(p))
        assert (again["device_id"], again["token"]) == (cfg["device_id"], "tok")
        assert not list(tmp_path.glob("*.tmp"))

    def test_a_save_never_holds_the_windows_thread(self, tmp_path, monkeypatch) -> None:
        """No flush to the disk and no patience with a held file: a press stamped while
        the window saves around an upload is stamped on time."""
        import os
        import time as clock

        from app.models import load_http_config, save_http_config

        p = tmp_path / "http.txt"
        cfg = load_http_config(str(p))
        monkeypatch.setattr(os, "fsync", lambda fd: clock.sleep(0.3))  # a slow stick
        started = clock.monotonic()
        assert save_http_config(cfg, str(p))
        assert clock.monotonic() - started < 0.2

        def held(*args, **kwargs):
            raise PermissionError("another program holds it")

        monkeypatch.setattr(os, "replace", held)  # an antivirus scanning it
        started = clock.monotonic()
        assert not save_http_config(cfg, str(p))
        assert clock.monotonic() - started < 0.2

    def test_ignores_unknown_keys(self, tmp_path) -> None:
        from app.models import load_http_config

        p = tmp_path / "http.txt"
        p.write_text("device_id=abc\nbogus=ignored\n", encoding="utf-8")
        cfg = load_http_config(str(p))
        assert cfg["device_id"] == "abc"
        assert "bogus" not in cfg


class TestReadFileLines:
    def test_skips_blank_lines(self, tmp_path) -> None:
        from app.models import read_file_lines

        p = tmp_path / "r.txt"
        p.write_text("1#0 0:0:1#\n\n2#0 0:0:2#\n", encoding="utf-8")
        assert read_file_lines(str(p)) == ["1#0 0:0:1#", "2#0 0:0:2#"]

    def test_a_byte_order_mark_is_no_part_of_the_first_line(self, tmp_path) -> None:
        from app.models import read_file_lines

        p = tmp_path / "start.txt"
        p.write_bytes(b"\xef\xbb\xbf15#A#\n16#B#\n")
        assert read_file_lines(str(p)) == ["15#A#", "16#B#"]
        rider = "15#" + chr(0x0418) + "#"  # a first line in cp1251 loses it too
        p.write_bytes(b"\xef\xbb\xbf" + rider.encode("cp1251") + b"\n")
        assert read_file_lines(str(p)) == [rider]

    def test_missing_or_empty_path_returns_empty(self, tmp_path) -> None:
        from app.models import read_file_lines

        assert read_file_lines("") == []
        assert read_file_lines(str(tmp_path / "nope.txt")) == []


# ---------------------------------------------------------------------------
# format_time / parse_time: any moment, not only the current one
# ---------------------------------------------------------------------------


class TestFormatAndParseTime:
    def test_formats_a_given_moment_in_local_standard_time(self, monkeypatch) -> None:
        import time as _time

        from app.models import format_time

        monkeypatch.setattr(_time, "timezone", -18_000)  # UTC+5
        assert format_time(90_000_123) == "1 6:0:0.123"
        assert format_time(90_000_123, accuracy=0) == "1 6:0:0"
        assert format_time(90_000_007) == "1 6:0:0.007"
        assert format_time(90_000_000, dst=True) == "1 7:0:0.000"

    def test_parses_what_it_formats(self, monkeypatch) -> None:
        import time as _time

        from app.models import format_time, parse_time

        monkeypatch.setattr(_time, "timezone", 0)
        for ms in (0, 1, 999, 90_000_123, 1_761_725_729_615):
            assert parse_time(format_time(ms)) == ms
        assert parse_time("20389 11:35:29") == parse_time("20389 11:35:29.000")

    def test_refuses_what_is_not_a_time(self) -> None:
        from app.models import parse_time

        for text in (
            "",
            "11:35:29.615",
            "1 24:0:0",
            "1 1:60:0",
            "1 1:1:60",
            "1 1:1:1.5",
        ):
            assert parse_time(text) is None


def test_a_field_keeps_no_line_break_python_would_split_at() -> None:
    from app.models import dsq_status, record_field

    text = "a\u2028b\x0cc\x85d#e\x1ef"
    assert record_field(text) == "a b c d e f"
    assert len(f"15#{record_field(text)}#".splitlines()) == 1
    assert dsq_status("cut\u2028the course") == "DSQ: cut the course"
