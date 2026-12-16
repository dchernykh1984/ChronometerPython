"""The sidecar beside the results and groups files (spec 004, research R3)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from app import source_file
from app.device_files import source_file as sidecar_of


def _until(check, seconds: float = 10.0) -> bool:
    """Wait for what the writer's thread does, as long as a slow CI runner needs."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


def test_the_sidecar_names_the_device_its_priority_stream_and_point() -> None:
    assert source_file.text("dev-1", 2, source_file.CROSSINGS, 0) == (
        "device_id=dev-1\npriority=2\nstream=crossings\npoint=0\n"
    )
    assert source_file.text("dev-1", 50, source_file.GROUPS) == (
        "device_id=dev-1\npriority=50\nstream=groups\n"
    )


def test_a_device_id_loses_its_hash_and_line_breaks_and_is_cut_to_64() -> None:
    first = source_file.text(
        "a#b\nc\r\nd\u2028e" + "x" * 80, 50, "groups"
    ).splitlines()[0]
    assert first == "device_id=" + ("abcde" + "x" * 80)[:64]
    assert source_file.text("#\n", 50, "groups") == "priority=50\nstream=groups\n"


def test_the_sidecar_is_named_after_the_file_it_describes() -> None:
    assert sidecar_of("r/results.txt") == str(Path("r/results.source.txt"))
    assert sidecar_of("r/finish.day1") == str(Path("r/finish.day1.source.txt"))
    assert sidecar_of("r/finish") == str(Path("r/finish..source.txt"))
    assert sidecar_of("") == ""


def test_the_writer_writes_the_latest_request(tmp_path) -> None:
    writer = source_file.Writer(on_failure=lambda why: None)
    target = tmp_path / "results.source.txt"
    writer.request(target, "priority=1\n")
    writer.request(target, "priority=2\n")
    assert _until(lambda: target.exists() and target.read_text() == "priority=2\n")
    assert writer.close() == []
    assert not list(tmp_path.glob("*.tmp"))


def test_a_sidecar_holding_the_values_is_left_and_one_lost_is_written_again(
    tmp_path, monkeypatch
) -> None:
    writes: list[Path] = []
    real = source_file.write_in_one_step

    def counted(path, content, *args, **kwargs):
        writes.append(path)
        real(path, content, *args, **kwargs)

    looked: list[Path] = []
    holds = source_file._holds

    def looking(path, content):
        looked.append(path)
        return holds(path, content)

    monkeypatch.setattr(source_file, "write_in_one_step", counted)
    monkeypatch.setattr(source_file, "_holds", looking)
    writer = source_file.Writer(on_failure=lambda why: None)
    target = tmp_path / "results.source.txt"
    writer.request(target, "priority=1\n")
    assert _until(lambda: target.exists())
    writer.request(target, "priority=1\n")  # a crossing's wish, nothing new
    assert _until(lambda: len(looked) == 2)  # the thread has looked at it
    assert writes == [target]
    target.unlink()  # the stick changed
    writer.request(target, "priority=1\n")
    assert _until(lambda: target.exists() and len(writes) == 2)
    assert writer.close() == []


def test_a_failed_write_is_said_once_and_tried_again(tmp_path, monkeypatch) -> None:
    tries: list[Path] = []
    real = source_file.write_in_one_step

    def tried(path, content, *args, **kwargs):
        tries.append(path)
        real(path, content, *args, **kwargs)

    monkeypatch.setattr(source_file, "write_in_one_step", tried)
    said: list[str] = []
    writer = source_file.Writer(on_failure=said.append, retry_s=0.05)
    folder = tmp_path / "stick"
    target = folder / "results.source.txt"
    writer.request(target, "priority=3\n")  # the stick is not there yet
    assert _until(lambda: len(tries) >= 3)  # tried again a few times meanwhile
    assert len(said) == 1
    assert "results.source.txt" in said[0]
    folder.mkdir()
    assert _until(lambda: target.exists() and target.read_text() == "priority=3\n")
    assert writer.close() == []


def test_a_write_failing_otherwise_is_said_and_the_writer_goes_on(
    tmp_path, monkeypatch
) -> None:
    real = source_file.write_in_one_step

    def odd(path, content, *args, **kwargs):
        if path.name == "a.source.txt":
            raise ValueError("embedded null byte")
        real(path, content, *args, **kwargs)

    monkeypatch.setattr(source_file, "write_in_one_step", odd)
    said: list[str] = []
    writer = source_file.Writer(on_failure=said.append)
    writer.request(tmp_path / "a.source.txt", "priority=7\n")
    assert _until(lambda: len(said) == 1)
    assert "a.source.txt could not be written (embedded null byte)" in said[0]
    writer.request(tmp_path / "a.source.txt", "priority=7\n")  # the next crossing
    writer.request(tmp_path / "b.source.txt", "priority=7\n")
    assert _until(lambda: (tmp_path / "b.source.txt").exists())  # a's tried first
    assert len(said) == 1  # said once, not at every crossing
    assert writer.close() == []


def test_a_close_gives_each_pending_write_a_last_try_and_says_what_failed(
    tmp_path,
) -> None:
    said: list[str] = []
    writer = source_file.Writer(on_failure=said.append, retry_s=60)
    target = tmp_path / "gone" / "results.source.txt"
    writer.request(target, "priority=4\n")
    assert _until(lambda: len(said) == 1)  # failed once, its retry a minute off
    left = writer.close()
    assert len(left) == 1
    assert left[0].startswith("results.source.txt: ")


def test_a_close_waits_two_seconds_at_most_for_a_stuck_write(
    tmp_path, monkeypatch
) -> None:
    entered, release = threading.Event(), threading.Event()

    def stuck(*args, **kwargs) -> None:
        entered.set()
        release.wait(10)

    monkeypatch.setattr(source_file, "write_in_one_step", stuck)
    writer = source_file.Writer(on_failure=lambda why: None)
    try:
        writer.request(tmp_path / "a.source.txt", "priority=5\n")
        writer.request(tmp_path / "b.source.txt", "priority=5\n")
        assert entered.wait(10)  # a's write is stuck on the stick
        started = time.monotonic()
        left = writer.close(wait_s=0.3)
        assert time.monotonic() - started < 2.0
        assert "a.source.txt: still being written when time was up" in left
        assert any(line.startswith("b.source.txt") for line in left)
    finally:
        release.set()


def test_a_request_after_the_close_is_dropped(tmp_path) -> None:
    writer = source_file.Writer(on_failure=lambda why: None)
    writer.close()
    writer.request(tmp_path / "late.source.txt", "priority=6\n")
    time.sleep(0.05)
    assert not (tmp_path / "late.source.txt").exists()
