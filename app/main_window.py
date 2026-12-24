"""PySide6 main window for Windows Chronometer (SportTimerClient)."""

from __future__ import annotations

import json
import queue
import threading
import time
from collections import Counter
from pathlib import Path
from typing import cast

from PySide6.QtCore import QProcess, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app import connector_protocol as cp
from app import device_time, source_file
from app import priority_resend as resend
from app.chip_report import chip_report
from app.chips import (
    ChipMap,
    ChipTiming,
    build_chip_map,
    load_chip_state,
    normalise_chip,
    raw_read,
    read_start_protocol,
    rebuilt_timing,
    save_chip_state,
    unknown_line,
)
from app.connector_host import ConnectorHost, builtin_command
from app.connectors import BOARDS, connectors_for, find, runs_itself
from app.connectors.boards import many as board_picks
from app.connectors.boards import scan as board_scan
from app.device_files import side_file, sidecar_of
from app.http_io import (
    RefusedError,
    RevisionConflictError,
    fetch_groups,
    fetch_start_list,
    upload_finish_times,
    upload_group_times,
    upload_remote_points,
)
from app.models import (
    PRIORITY_DEFAULT,
    PRIORITY_RANGE,
    append_line,
    append_to_finish_file,
    append_to_group_file,
    dsq_status,
    end_cut_line,
    format_time,
    get_current_time,
    load_config,
    load_http_config,
    parse_time,
    priority_value,
    read_file_lines,
    record_field,
    save_backup,
    save_config,
    save_http_config,
    scale_time,
    use_clock,
)
from app.models import kept_path as _kept
from app.models import same_file as _same_file
from app.paths import app_path, portable_path
from app.priority_resend import Sent
from app.results_file import (
    ACTIONS,
    crossing_key,
    crossing_line,
    crossing_problem,
    rewrite_results,
)
from app.sources_config import (
    connector_settings,
    dead_time_s,
    load_sources,
    save_sources,
    set_connector_settings,
)

_CONFIG_PATH = str(app_path("data", "groupsList.txt"))
_N_SLOTS = 5
_BACKUP_DELAY_MS = 2000  # a device burst's backup, and a failed one tried again
# A group's riders cross the start within seconds: a break this long after its start
# is likely the next group, its start missed as Save group was not pressed.
_NEXT_GROUP_MS = 60_000
# A search or a blink still running after this hangs, a Bluetooth stack waiting say:
# it is stopped, and the button is the judge's again.
_TOOL_MS = 60_000


# A re-send's worker found nothing to send: its file missing, unreadable or empty.
_NOTHING_TO_SEND = object()

# Said after a 409, two lines that fit the log: the site holds a later file of this
# device than any sent here.
_SAME_DEVICE_ID = (
    "another computer, or a copy of this folder, has sent under this Device ID.",
    "Press Generate beside it: the next save sends this file too, both are kept.",
)


class _Worker(QThread):
    """Runs one site request off the UI thread, so a slow network never blocks timing.

    ``done`` (delivered on the main thread) carries the result or the error: a network
    error is reported, never raised into the UI.
    """

    done = Signal(object)

    def __init__(self, func, *args) -> None:
        super().__init__()
        self._func = func
        self._args = args

    def run(self) -> None:
        try:
            self.done.emit(self._func(*self._args))
        except Exception as exc:  # a network error must not crash timing
            self.done.emit(exc)


class MainWindow(QMainWindow):
    # A sidecar that could not be written, said from the writer's thread.
    sidecar_failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Chronometer")
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "app.ico")))
        self._results_file: str = ""
        self._group_start_file: str = ""
        self._focused_slot: int = 0
        # Site-upload state: settings persisted in a key=value file; running upload
        # threads are kept alive until they finish (a GC'd running QThread would crash).
        self._http_cfg: dict[str, str] = load_http_config()
        self._upload_workers: list[_Worker] = []
        self._fetches: list[_Worker] = []  # downloads asked of the site, answer to come
        # The device's priority (spec 004): a change is sent by itself once it has
        # settled, a failed try again after a growing pause, and the sidecars beside
        # the files written a second after the last change, by a thread of their own.
        self._filling_http = False  # filling the fields at start fires their signals
        self._closing = False  # an answer delivered after the close starts no upload
        self._in_flight = dict.fromkeys(resend.STREAMS, 0)
        self._resend_pause: dict[str, float | None] = dict.fromkeys(resend.STREAMS)
        self._unanswered: dict[str, resend.Unanswered] = {}
        self._resend_timer = QTimer(self)
        self._resend_timer.setSingleShot(True)
        self._resend_timer.timeout.connect(self._on_priority_settled)
        self._resend_retry: dict[str, QTimer] = {}
        for stream in resend.STREAMS:
            retry = QTimer(self)
            retry.setSingleShot(True)
            retry.timeout.connect(lambda s=stream: self._check_resend(s))
            self._resend_retry[stream] = retry
        self._sidecar_timer = QTimer(self)
        self._sidecar_timer.setSingleShot(True)
        self._sidecar_timer.timeout.connect(self._write_sidecars)
        self.sidecar_failed.connect(lambda why: self._append_log(f"  {why}"))
        self._sidecars = source_file.Writer(on_failure=self.sidecar_failed.emit)
        # Debounce finish/remote uploads: a batch save writes several lines, but we push
        # the resulting file snapshot once, shortly after the last write.
        self._finish_upload_timer = QTimer(self)
        self._finish_upload_timer.setSingleShot(True)
        self._finish_upload_timer.timeout.connect(self._upload_finish_stream)
        # Debounce config writes: field edits (and initial population) fire textChanged
        # per keystroke, so persist once shortly after the last change.
        self._http_save_timer = QTimer(self)
        self._http_save_timer.setSingleShot(True)
        self._http_save_timer.timeout.connect(self._flush_http_config)
        # A device's stamps back up the slots once per burst, not once per stamp.
        self._backup_timer = QTimer(self)
        self._backup_timer.setSingleShot(True)
        self._backup_timer.timeout.connect(self._save_backup_if_enabled)
        # A failed backup tried again on a timer of its own: a burst's 2 s wait is
        # never held up by a try a minute off.
        self._backup_retry_timer = QTimer(self)
        self._backup_retry_timer.setSingleShot(True)
        self._backup_retry_timer.timeout.connect(self._save_backup_if_enabled)
        self._backup_retry_ms = _BACKUP_DELAY_MS  # doubled while backups fail, to 1 min
        self._backup_failing = False  # the last one failed: said once, until one is not
        self._clock_failing = False  # the last tick read no clock: said once, too
        self._backup_left_out = False  # while backups were off: written once on
        # The event source: by hand, or a connector process for a beam or chips.
        # A connector starts only on Start, also after a restart of the program.
        self._sources: dict[str, str] = load_sources()
        self._host: ConnectorHost | None = None
        # Stopped, but their program may still report until it ends.
        self._stopping: list[ConnectorHost] = []
        # The device's clock against world time (spec 003): every stamp reads it.
        # Its NTP rounds run on a thread of their own, taken on the 1 s tick.
        self._device_clock = device_time.DeviceClock()
        use_clock(self._device_clock.now_ms)
        self._clock_results: queue.Queue[tuple[float, float] | None] = queue.Queue()
        self._clock_busy, self._clock_next_round = False, 0.0
        self._setup_ui()
        self._reload_chip_map()  # the file used last; the site is never asked here
        self._config_path: str = _CONFIG_PATH
        # The race config's groups: the dropdown drops one once started, and takes one
        # typed in, so it is not the list to keep.
        self._race_groups: list[str] = []
        self._load_config(self._config_path)
        self._apply_http_config_to_ui()
        why = priority_value(self._http_cfg)[1]
        if why:
            self._append_log(f"  {why}")
        self._write_sidecars()  # beside the files there are
        for stream in resend.STREAMS:  # owed, or changed, since the site was reached
            self._check_resend(stream)
        if self._results_path():
            self._timing()  # replays reads a crash left, retries waiting crossings
        self._start_timer()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        # ---- LEFT: 5 finish slots ----
        slots_box = QGroupBox("Finish slots")
        slots_layout = QGridLayout(slots_box)

        # header row
        slots_layout.addWidget(QLabel("#"), 0, 0)
        slots_layout.addWidget(QLabel("Number"), 0, 1)
        slots_layout.addWidget(QLabel("Time"), 0, 2)
        slots_layout.addWidget(QLabel("Crosses"), 0, 3)
        slots_layout.addWidget(QLabel("Finish"), 0, 4)
        slots_layout.addWidget(QLabel("Save"), 0, 5)

        self._number_edits: list[QLineEdit] = []
        self._time_edits: list[QLineEdit] = []
        self._cross_labels: list[QLabel] = []

        for i in range(_N_SLOTS):
            row = i + 1
            slots_layout.addWidget(QLabel(str(row)), row, 0)

            num_edit = QLineEdit()
            num_edit.setFixedWidth(70)
            num_edit.textChanged.connect(
                lambda _text, slot=i: self._on_number_changed(slot)
            )
            num_edit.installEventFilter(self)
            self._number_edits.append(num_edit)
            slots_layout.addWidget(num_edit, row, 1)

            time_edit = QLineEdit()
            time_edit.setMinimumWidth(200)
            # A time typed or corrected by hand, backed up within 2 s like its number.
            time_edit.textChanged.connect(lambda _text: self._schedule_backup())
            self._time_edits.append(time_edit)
            slots_layout.addWidget(time_edit, row, 2)

            cross_lbl = QLabel("0")
            cross_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cross_lbl.setFixedWidth(30)
            self._cross_labels.append(cross_lbl)
            slots_layout.addWidget(cross_lbl, row, 3)

            finish_btn = QPushButton("F")
            finish_btn.setFixedWidth(30)
            finish_btn.clicked.connect(lambda _, idx=i: self._on_finish(idx))
            slots_layout.addWidget(finish_btn, row, 4)

            save_btn = QPushButton("S")
            save_btn.setFixedWidth(30)
            save_btn.clicked.connect(lambda _, idx=i: self._on_save(idx))
            slots_layout.addWidget(save_btn, row, 5)

        # next-number row
        next_row = _N_SLOTS + 1
        slots_layout.addWidget(QLabel("Next:"), next_row, 0, 1, 1)
        self._next_number = QLineEdit()
        self._next_number.setFixedWidth(70)
        self._next_number.installEventFilter(self)
        slots_layout.addWidget(self._next_number, next_row, 1)

        # action buttons
        btn_row = _N_SLOTS + 2
        self._btn_save_all_empty = QPushButton("Save All and Clear")
        self._btn_save_all_empty.clicked.connect(self._on_save_all_and_empty)
        slots_layout.addWidget(self._btn_save_all_empty, btn_row, 0, 1, 3)

        self._btn_save_shift = QPushButton("Save+Shift")
        self._btn_save_shift.clicked.connect(self._on_save_and_shift)
        slots_layout.addWidget(self._btn_save_shift, btn_row, 3, 1, 3)

        btn_row2 = _N_SLOTS + 3
        self._btn_finish_all = QPushButton("Finish ALL empty")
        self._btn_finish_all.clicked.connect(self._on_finish_all)
        slots_layout.addWidget(self._btn_finish_all, btn_row2, 0, 1, 3)

        self._btn_empty_all = QPushButton("Clear all")
        self._btn_empty_all.clicked.connect(self._on_empty_all)
        slots_layout.addWidget(self._btn_empty_all, btn_row2, 3, 1, 3)

        self._chk_finish = QCheckBox("Finish mode (finish / nextLap)")
        slots_layout.addWidget(self._chk_finish, _N_SLOTS + 4, 0, 1, 6)

        # FINISH ALL label
        self._lbl_finish_all = QLabel("FINISH ALL")
        self._lbl_finish_all.setStyleSheet(
            "color: red; font-size: 18pt; font-weight: bold;"
        )
        self._lbl_finish_all.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_finish_all.setVisible(False)
        slots_layout.addWidget(self._lbl_finish_all, _N_SLOTS + 5, 0, 1, 6)
        slots_layout.setRowStretch(_N_SLOTS + 6, 1)

        left = QVBoxLayout()
        left.addWidget(slots_box)
        # The action log stays as it was, as the first tab; the others show files.
        self._tabs = QTabWidget()
        self._log = QListWidget()
        self._tabs.addTab(self._log, "Action log")
        self._tabs.addTab(self._build_crossings_tab(), "Crossings")
        self._tabs.addTab(self._build_chips_tab(), "Chips")
        left.addWidget(self._tabs)
        root.addLayout(left)

        # ---- RIGHT panel ----
        right = QVBoxLayout()
        right.addWidget(self._build_source_box())

        # Group start section
        grp_box = QGroupBox("Group start")
        grp_layout = QVBoxLayout(grp_box)
        self._combo_group = QComboBox()
        self._combo_group.setEditable(True)
        grp_layout.addWidget(self._combo_group)
        grp_btn_row = QHBoxLayout()
        self._edit_group_time = QLineEdit()
        self._edit_group_time.setText("0 00:00:00.000")
        # A start typed by hand, backed up within 2 s as a stamped slot's number is.
        self._edit_group_time.textChanged.connect(lambda _text: self._schedule_backup())
        self._edit_group_time.textEdited.connect(self._on_group_time_typed)
        self._edit_group_time.setMinimumWidth(180)
        grp_btn_row.addWidget(self._edit_group_time)
        self._btn_start_group = QPushButton("Start")
        self._btn_start_group.clicked.connect(self._on_start_group)
        grp_btn_row.addWidget(self._btn_start_group)
        self._btn_save_group = QPushButton("Save group")
        self._btn_save_group.clicked.connect(self._on_save_group)
        grp_btn_row.addWidget(self._btn_save_group)
        grp_layout.addLayout(grp_btn_row)
        right.addWidget(grp_box)

        # DSQ section
        dsq_row = QHBoxLayout()
        dsq_row.addWidget(QLabel("DSQ number:"))
        self._edit_dsq = QLineEdit()
        self._edit_dsq.setFixedWidth(70)
        dsq_row.addWidget(self._edit_dsq)
        btn_dsq = QPushButton("DSQ")
        btn_dsq.clicked.connect(self._on_dsq)
        dsq_row.addWidget(btn_dsq)
        dsq_row.addWidget(QLabel("DSQ reason:"))
        self._edit_dsq_reason = QLineEdit()
        self._edit_dsq_reason.setPlaceholderText("optional reason")
        dsq_row.addWidget(self._edit_dsq_reason)
        right.addLayout(dsq_row)

        # Second user section
        second_row = QHBoxLayout()
        self._chk_second_user = QCheckBox("Second user mode")
        self._chk_second_user.toggled.connect(self._on_second_user_toggled)
        second_row.addWidget(self._chk_second_user)
        self._btn_second_user = QPushButton("FINISH")
        self._btn_second_user.setFixedHeight(50)
        self._btn_second_user.setEnabled(False)
        self._btn_second_user.clicked.connect(self._on_finish_second_user)
        self._btn_second_user.setStyleSheet("font-size: 14pt; font-weight: bold;")
        second_row.addWidget(self._btn_second_user)
        right.addLayout(second_row)

        # Max laps + timer
        laps_row = QHBoxLayout()
        laps_row.addWidget(QLabel("Max laps:"))
        self._spin_max_laps = QSpinBox()
        self._spin_max_laps.setRange(1, 999)
        self._spin_max_laps.setValue(99)
        laps_row.addWidget(self._spin_max_laps)
        laps_row.addStretch()
        self._lbl_timer = QLabel()  # the time is put in as the window is built
        self._lbl_timer.setStyleSheet("font-size: 16pt; font-weight: bold;")
        laps_row.addWidget(self._lbl_timer)
        right.addLayout(laps_row)

        # File paths
        file_box = QGroupBox("Files")
        file_layout = QGridLayout(file_box)
        file_layout.addWidget(QLabel("Results:"), 0, 0)
        self._edit_results_file = QLineEdit()
        self._edit_results_file.textChanged.connect(
            lambda _text: (
                self._crossings_timer.start(),
                self._sidecar_timer.start(1000),
            )
        )
        file_layout.addWidget(self._edit_results_file, 0, 1)
        btn_results = QPushButton("...")
        btn_results.setFixedWidth(30)
        btn_results.clicked.connect(self._on_select_results_file)
        file_layout.addWidget(btn_results, 0, 2)
        file_layout.addWidget(QLabel("Groups:"), 1, 0)
        self._edit_groups_file = QLineEdit()
        self._edit_groups_file.textChanged.connect(
            lambda _text: self._sidecar_timer.start(1000)
        )
        file_layout.addWidget(self._edit_groups_file, 1, 1)
        btn_groups = QPushButton("...")
        btn_groups.setFixedWidth(30)
        btn_groups.clicked.connect(self._on_select_groups_file)
        file_layout.addWidget(btn_groups, 1, 2)
        self._chk_freeze = QCheckBox("Freeze file paths")
        self._chk_freeze.toggled.connect(self._on_freeze_toggled)
        file_layout.addWidget(self._chk_freeze, 2, 0, 1, 3)
        self._chk_disable_backup = QCheckBox("Disable backup")
        self._chk_disable_backup.toggled.connect(self._on_backup_toggled)
        file_layout.addWidget(self._chk_disable_backup, 3, 0, 1, 3)
        self._chk_summer_time = QCheckBox("Summer time (+1h)")
        file_layout.addWidget(self._chk_summer_time, 4, 0, 1, 3)
        configs = QHBoxLayout()
        btn_load_config = QPushButton("Load race config")
        btn_load_config.clicked.connect(self._on_load_config)
        configs.addWidget(btn_load_config)
        btn_save_config = QPushButton("Save race config")
        btn_save_config.clicked.connect(self._on_save_config)
        configs.addWidget(btn_save_config)
        file_layout.addLayout(configs, 5, 0, 1, 3)
        right.addWidget(file_box)

        # HTTP (site upload) section
        http_box = QGroupBox("Site upload (HTTP)")
        http_layout = QGridLayout(http_box)
        http_layout.addWidget(QLabel("Site URL:"), 0, 0)
        self._edit_site_url = QLineEdit()
        self._edit_site_url.textChanged.connect(
            lambda t: self._save_http_field("site_url", t)
        )
        http_layout.addWidget(self._edit_site_url, 0, 1, 1, 2)
        http_layout.addWidget(QLabel("Token:"), 1, 0)
        self._edit_token = QLineEdit()
        self._edit_token.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_token.textChanged.connect(
            lambda t: self._save_http_field("token", t)
        )
        http_layout.addWidget(self._edit_token, 1, 1, 1, 2)
        http_layout.addWidget(QLabel("Device ID:"), 2, 0)
        self._edit_device_id = QLineEdit()
        self._edit_device_id.textChanged.connect(
            lambda t: self._save_http_field("device_id", t)
        )
        http_layout.addWidget(self._edit_device_id, 2, 1)
        btn_gen_device = QPushButton("Generate")
        btn_gen_device.clicked.connect(self._on_generate_device_id)
        http_layout.addWidget(btn_gen_device, 2, 2)
        http_layout.addWidget(QLabel("Point number (0 = finish):"), 3, 0, 1, 2)
        self._spin_point = QSpinBox()
        self._spin_point.setRange(0, 10000)
        # Typed 12 is 12 once the typing ends: a moment of point 1 would send a crossing
        # to control point 1 and name it in the sidecar.
        self._spin_point.setKeyboardTracking(False)
        self._spin_point.valueChanged.connect(
            lambda v: self._save_http_field("point_number", str(v))
        )
        http_layout.addWidget(self._spin_point, 3, 2)
        http_layout.addWidget(QLabel("Priority (1-99):"), 4, 0, 1, 2)
        self._spin_priority = QSpinBox()  # takes no value outside its range
        self._spin_priority.setRange(PRIORITY_RANGE.start, PRIORITY_RANGE.stop - 1)
        self._spin_priority.setValue(PRIORITY_DEFAULT)
        # Typed 12 is 12 once the typing ends, never a moment of 1, the most trusted.
        self._spin_priority.setKeyboardTracking(False)
        self._spin_priority.valueChanged.connect(self._on_priority_changed)
        http_layout.addWidget(self._spin_priority, 4, 2)
        self._lbl_priority_hint = QLabel(
            "Priority 1-99: a smaller number is trusted more, and the same number on "
            "every device changes nothing. The priority and the point name this "
            "device in its files too, for a meeting run without the site."
        )
        self._lbl_priority_hint.setWordWrap(True)
        http_layout.addWidget(self._lbl_priority_hint, 5, 0, 1, 3)
        self._btn_get_groups = QPushButton("Get groups")
        self._btn_get_groups.clicked.connect(self._on_get_groups)
        http_layout.addWidget(self._btn_get_groups, 6, 0, 1, 3)
        self._lbl_groups_state = QLabel()
        self._lbl_groups_state.setWordWrap(True)
        http_layout.addWidget(self._lbl_groups_state, 7, 0, 1, 3)
        right.addWidget(http_box)

        root.addLayout(right)
        self._chk_freeze.setChecked(True)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _action(self) -> str:
        return "finish" if self._chk_finish.isChecked() else "nextLap"

    def _results_path(self) -> str:
        return self._edit_results_file.text().strip()

    def _groups_path(self) -> str:
        return self._edit_groups_file.text().strip()

    def _slot_numbers(self) -> list[str]:
        return [e.text() for e in self._number_edits]

    def _update_crosses(self) -> None:
        # From the results file, not the action log: an edit or a deletion changes
        # the file, and the counts must follow it (also after a restart).
        current_slots = self._slot_numbers()
        max_laps = self._spin_max_laps.value()
        show_finish_all = False
        for i, lbl in enumerate(self._cross_labels):
            n = self._number_edits[i].text()
            count = (self._result_counts[n] + current_slots.count(n)) if n else 0
            lbl.setText(str(count))
            if n and count >= max_laps:
                show_finish_all = True
        self._lbl_finish_all.setVisible(show_finish_all)

    def _write_to_finish(self, number: str, time_str: str, quiet: bool = False) -> bool:
        if not number and not time_str:
            return False
        result_line = f"{number}#{time_str}#"
        path = self._results_path()
        ok = append_to_finish_file(path, number, time_str)
        if not ok:
            msg = (
                "Results file path is not configured."
                if not path
                else f"Cannot open results file:\n{path}"
            )
            if quiet:  # a device caused it: no dialog in the middle of a race
                self._append_log(f"not written: {result_line} ({msg})")
            else:
                QTimer.singleShot(
                    0, lambda m=msg: QMessageBox.warning(self, "File error", m)
                )
            return False
        self._note_written(result_line)
        return True

    # ------------------------------------------------------------------
    # event source: by hand, light beam or chips through a connector
    # ------------------------------------------------------------------

    def _build_source_box(self) -> QGroupBox:
        box = QGroupBox("Event source")
        grid = QGridLayout(box)
        self._combo_source = QComboBox()
        for key, label in (
            ("hand", "By hand"),
            ("beam", "Light beam"),
            ("chips", "Timing chips"),
        ):
            self._combo_source.addItem(label, key)
        self._combo_connector = QComboBox()
        self._edit_connector_settings = QLineEdit()
        self._combo_beam_records = QComboBox()
        for key, label in (("riders", "Rider cutoffs"), ("groups", "Group starts")):
            self._combo_beam_records.addItem(label, key)
        index = self._combo_beam_records.findData(self._sources["beam_records"])
        self._combo_beam_records.setCurrentIndex(max(index, 0))
        # A group's start is taken from the first break after it is chosen; the
        # breaks of its riders that follow are not starts, until Save group.
        self._group_armed = True
        self._group_started_ms, self._group_warned = 0, False
        # The minute as it was before the judge typed in the time field, put back
        # when they empty it: at once or one key at a time, the typing is undone.
        self._minute_before_typing: tuple[int, bool] | None = None
        self._btn_source_start = QPushButton("Start")
        self._btn_source_stop = QPushButton("Stop")
        self._lbl_source_state = QLabel("stopped")
        self._source_state = "stopped"
        self._lbl_test_data = QLabel("TEST CONNECTOR: its crossings are test data")
        self._lbl_test_data.setStyleSheet("color: red; font-weight: bold;")
        self._lbl_test_data.setVisible(False)
        self._lbl_clock = QLabel(self._device_clock.described())
        self._boards_panel = self._build_boards_panel()
        grid.addWidget(QLabel("Source:"), 0, 0)
        grid.addWidget(self._combo_source, 0, 1, 1, 2)
        grid.addWidget(QLabel("Device:"), 1, 0)
        grid.addWidget(self._combo_connector, 1, 1, 1, 2)
        grid.addWidget(QLabel("Settings:"), 2, 0)
        grid.addWidget(self._edit_connector_settings, 2, 1, 1, 2)
        grid.addWidget(self._boards_panel, 3, 0, 1, 3)
        grid.addWidget(QLabel("Beam records:"), 4, 0)
        grid.addWidget(self._combo_beam_records, 4, 1, 1, 2)
        grid.addWidget(self._btn_source_start, 5, 1)
        grid.addWidget(self._btn_source_stop, 5, 2)
        grid.addWidget(self._lbl_source_state, 6, 0, 1, 3)
        grid.addWidget(self._lbl_test_data, 7, 0, 1, 3)
        grid.addWidget(self._lbl_clock, 8, 0, 1, 3)
        index = self._combo_source.findData(self._sources["source"])
        self._combo_source.setCurrentIndex(max(index, 0))
        # The source kind and connector the Settings field shows.
        self._settings_for = ("hand", "")
        self._fill_connectors()
        self._combo_source.currentIndexChanged.connect(self._on_source_changed)
        self._combo_connector.currentIndexChanged.connect(self._on_connector_changed)
        self._combo_beam_records.currentIndexChanged.connect(
            self._on_beam_records_changed
        )
        self._edit_connector_settings.editingFinished.connect(
            self._on_connector_settings_edited
        )
        self._btn_source_start.clicked.connect(self._on_source_start)
        self._btn_source_stop.clicked.connect(self._on_source_stop)
        return box

    def _build_boards_panel(self) -> QWidget:
        """The beam boards around, picked by their checks; Find and Blink (spec 003,
        FR-001 to FR-003). Shown for Beam boards only."""
        panel = QWidget()
        layout = QGridLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self._boards_found: list[dict] = []
        self._boards_search: QProcess | None = None
        self._blinks: list[QProcess] = []
        self._reading: set[str] = set()  # the boards the source running reads
        self._list_boards = QListWidget()
        self._list_boards.setMaximumHeight(110)
        self._list_boards.itemChanged.connect(self._on_board_checked)
        self._btn_find_boards = QPushButton("Find boards")
        self._btn_find_boards.clicked.connect(self._on_find_boards)
        self._btn_blink = QPushButton("Blink")
        self._btn_blink.setToolTip(
            "The chosen board's LED flashes 5 times; an ESP32-C3's blue LED, lit while "
            "the laser is on its sensor, goes out for each flash."
        )
        self._btn_blink.clicked.connect(self._on_blink)
        layout.addWidget(QLabel("Boards:"), 0, 0)
        layout.addWidget(self._list_boards, 0, 1, 1, 2)
        layout.addWidget(self._btn_find_boards, 1, 1)
        layout.addWidget(self._btn_blink, 1, 2)
        return panel

    def _picked_boards(self) -> list[dict]:
        boards = connector_settings(self._sources, BOARDS).get("boards")
        if not isinstance(boards, list):
            return []
        return [one for one in boards if isinstance(one, dict)]

    def _show_boards(self) -> None:
        """The boards found and those picked, checked; a pick is changed only while
        no source runs, as the next Start reads it. The board chosen stays chosen, for
        Blink after Start."""
        chosen = self._list_boards.currentItem()
        chosen_key = (
            board_picks.key_of(chosen.data(Qt.ItemDataRole.UserRole))
            if chosen
            else None
        )
        self._list_boards.blockSignals(True)
        self._list_boards.clear()
        for board, picked, here in board_scan.listed(
            self._boards_found, self._picked_boards()
        ):
            read = board_picks.key_of(board) in self._reading
            item = QListWidgetItem(board_scan.label(board, here, read))
            item.setData(Qt.ItemDataRole.UserRole, board)
            flags = item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable
            if self._host is None:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            item.setFlags(flags)
            item.setCheckState(
                Qt.CheckState.Checked if picked else Qt.CheckState.Unchecked
            )
            if not here:
                item.setForeground(Qt.GlobalColor.gray)
            self._list_boards.addItem(item)
            if board_picks.key_of(board) == chosen_key:
                self._list_boards.setCurrentItem(item)
        self._list_boards.blockSignals(False)

    def _on_board_checked(self, _item: QListWidgetItem) -> None:
        """The pick as the checks have it, kept (FR-002)."""
        settings = connector_settings(self._sources, BOARDS)
        settings["boards"] = [
            board_scan.pick_of(item.data(Qt.ItemDataRole.UserRole))
            for item in (
                self._list_boards.item(i) for i in range(self._list_boards.count())
            )
            if item.checkState() == Qt.CheckState.Checked
        ]
        set_connector_settings(self._sources, BOARDS, settings)
        self._save_sources()
        if self._settings_for[1] == BOARDS:
            self._edit_connector_settings.setText(json.dumps(settings))

    def _on_find_boards(self) -> None:
        """The boards around, from beam-scan: Bluetooth looks for 5 s, in a process
        of its own, as bleak runs in none of the window's (CLAUDE.md)."""
        if self._boards_search is not None:
            return  # one search at a time
        process = QProcess(self)
        process.finished.connect(lambda *_: self._on_boards_found(process))
        process.errorOccurred.connect(
            lambda error: self._on_search_failed(process, error)
        )
        self._boards_search = process
        self._btn_find_boards.setEnabled(False)
        self._btn_find_boards.setText("Searching...")
        program = builtin_command("beam-scan")
        process.start(program[0], program[1:])
        QTimer.singleShot(_TOOL_MS, process, process.kill)

    def _search_ended(self, process: QProcess) -> bool:
        """The search of ``process`` over; False for one over already."""
        if self._boards_search is not process:
            return False
        self._boards_search = None
        self._btn_find_boards.setEnabled(True)
        self._btn_find_boards.setText("Find boards")
        return True

    def _on_search_failed(
        self, process: QProcess, error: QProcess.ProcessError
    ) -> None:
        if error == QProcess.ProcessError.FailedToStart and self._search_ended(process):
            self._append_log("boards search could not start")
            process.deleteLater()

    def _on_boards_found(self, process: QProcess) -> None:
        output = bytes(process.readAllStandardOutput().data())
        if not self._search_ended(process):
            return
        process.deleteLater()
        self._boards_found, errors = board_scan.found_in(output)
        for error in errors:
            self._append_log(f"boards search: {error}")
        if process.exitStatus() != QProcess.ExitStatus.NormalExit:
            self._append_log("boards search stopped: it took too long, or failed")
        self._append_log(f"boards search: {len(self._boards_found)} found")
        self._show_boards()

    def _on_blink(self) -> None:
        """The chosen board's LED blinked: by the source reading it, else by a
        beam-blink of its own, as a board takes one reader at a time (FR-003)."""
        item = self._list_boards.currentItem()
        if item is None:
            self._append_log("blink: choose a board in the list first")
            return
        board = item.data(Qt.ItemDataRole.UserRole)
        key = board_picks.key_of(board)
        name = board.get("name") or key
        if self._host is not None and key in self._reading:
            if self._host.tell({"cmd": "blink", "board": key}):
                self._append_log(f"blink {name}: its LED flashes 5 times")
            else:
                self._append_log(f"blink {name}: the source is starting, try again")
            return
        process = QProcess(self)
        process.finished.connect(lambda *_: self._on_blinked(process, name))
        process.errorOccurred.connect(
            lambda error: self._on_blink_failed(process, name, error)
        )
        self._blinks.append(process)
        program = builtin_command("beam-blink")
        process.start(program[0], program[1:])
        process.write(cp.start({"boards": [board_scan.pick_of(board)]}))
        QTimer.singleShot(_TOOL_MS, process, process.kill)
        self._append_log(f"blink {name}: reaching it")

    def _on_blink_failed(
        self, process: QProcess, name: str, error: QProcess.ProcessError
    ) -> None:
        if error == QProcess.ProcessError.FailedToStart and process in self._blinks:
            self._blinks.remove(process)
            self._append_log(f"blink {name}: could not start")
            process.deleteLater()

    def _on_blinked(self, process: QProcess, name: str) -> None:
        if process not in self._blinks:
            return
        self._blinks.remove(process)
        _, errors = board_scan.found_in(bytes(process.readAllStandardOutput().data()))
        for error in errors:
            self._append_log(f"blink {error}")
        if process.exitStatus() != QProcess.ExitStatus.NormalExit:
            self._append_log(f"blink {name}: stopped: it took too long, or failed")
        elif not errors and process.exitCode() == 0:
            self._append_log(f"blink {name}: its LED flashed 5 times")
        elif not errors:
            self._append_log(f"blink {name}: failed, exit code {process.exitCode()}")
        process.deleteLater()

    def _source_kind(self) -> str:
        return str(self._combo_source.currentData())

    def _connector_name(self) -> str:
        return str(self._combo_connector.currentData() or "")

    def _fill_connectors(self) -> None:
        """List the source's connectors; a stub is shown but cannot be chosen."""
        kind = self._source_kind()
        self._combo_connector.blockSignals(True)
        self._combo_connector.clear()
        if kind != "hand":
            for info in connectors_for(kind):
                suffix = "" if info.available else " (not available yet)"
                self._combo_connector.addItem(info.label + suffix, info.name)
                if not info.available:
                    item = self._combo_connector.model().item(  # type: ignore[attr-defined]
                        self._combo_connector.count() - 1
                    )
                    item.setEnabled(False)
            index = self._combo_connector.findData(
                self._sources.get(f"{kind}_connector")
            )
            self._combo_connector.setCurrentIndex(max(index, 0))
        self._combo_connector.blockSignals(False)
        for widget in (
            self._combo_connector,
            self._edit_connector_settings,
            self._btn_source_start,
        ):
            widget.setEnabled(kind != "hand")
        self._combo_beam_records.setEnabled(kind == "beam")
        self._show_connector_settings()

    def _beam_records(self) -> str:
        return str(self._combo_beam_records.currentData())

    def _on_beam_records_changed(self) -> None:
        self._sources["beam_records"] = self._beam_records()
        self._group_armed = True
        self._save_sources()

    def _show_connector_settings(self) -> None:
        kind, name = self._settings_for = self._source_kind(), self._connector_name()
        if name == "custom":  # a command per kind: a beam program is no chip reader
            self._edit_connector_settings.setText(
                self._sources.get(f"custom_command.{kind}", "")
            )
            self._edit_connector_settings.setPlaceholderText(
                "command line of a program that speaks the connector protocol"
            )
        else:
            settings = connector_settings(self._sources, name) if name else {}
            self._edit_connector_settings.setText(json.dumps(settings) if name else "")
            self._edit_connector_settings.setPlaceholderText("")
        self._boards_panel.setVisible(name == BOARDS)
        if name == BOARDS:
            self._show_boards()

    def _save_sources(self) -> None:
        if not save_sources(self._sources):
            self._append_log("event source settings could not be saved")

    def _on_source_changed(self) -> None:
        # Text typed in Settings is kept first: on macOS a combo takes no focus,
        # so no editingFinished came for it.
        self._on_connector_settings_edited()
        self._stop_source()
        self._sources["source"] = self._source_kind()
        self._save_sources()
        self._fill_connectors()

    def _on_connector_changed(self) -> None:
        self._on_connector_settings_edited()  # as when the source changes
        self._stop_source()
        self._sources[f"{self._source_kind()}_connector"] = self._connector_name()
        self._save_sources()
        self._show_connector_settings()

    def _on_connector_settings_edited(self) -> bool:
        """Keep the Settings field's text for the connector it shows; False when it
        is not valid JSON."""
        (kind, name), text = (
            self._settings_for,
            self._edit_connector_settings.text().strip(),
        )
        if name == "custom":
            self._sources[f"custom_command.{kind}"] = text
        elif name:
            try:
                settings = json.loads(text or "{}")
                if not isinstance(settings, dict):
                    raise ValueError("not an object")
            except ValueError:
                QMessageBox.warning(
                    self, "Event source", 'Settings are JSON, e.g. {"min_s": 5}.'
                )
                self._show_connector_settings()
                return False
            set_connector_settings(self._sources, name, settings)
            if name == BOARDS:
                self._show_boards()
        self._save_sources()
        return True

    def _on_source_start(self) -> None:
        kind, name = self._source_kind(), self._connector_name()
        info = find(name)
        if kind == "hand" or info is None or not info.available:
            return
        # Clicking Start ends no editing on macOS, where a button takes no focus.
        if not self._on_connector_settings_edited():
            return
        if not self._results_path():
            QMessageBox.warning(
                self,
                "Event source",
                "Choose the results file first: the device's files go next to it.",
            )
            return
        if name == "custom":
            program = QProcess.splitCommand(
                self._sources.get(f"custom_command.{kind}", "")
            )
            if not program:
                QMessageBox.warning(
                    self, "Event source", "Type the command line first."
                )
                return
            settings: dict = {}
        elif runs_itself(name):
            program, settings = (
                builtin_command(name),
                connector_settings(self._sources, name),
            )
            if name == "dummy-chips" and "riders" not in settings:
                riders: dict[str, list[str]] = {}
                for chip, bib in self._chip_map.bib_of.items():
                    riders.setdefault(bib, []).append(chip)
                settings["riders"] = list(riders.values())
        else:
            return
        self._stop_source()
        host = ConnectorHost(kind, self)
        host.received.connect(self._on_source_event)
        host.state_changed.connect(self._on_source_state)
        host.log.connect(self._append_log)
        self._host = host
        picked = self._picked_boards() if name == BOARDS else []
        self._reading = {board_picks.key_of(one) for one in picked}
        self._lbl_test_data.setVisible(info.test)
        # The file paths stay as they are while a device writes next to them: a path
        # typed letter by letter would scatter its reads over half-typed names.
        self._chk_freeze.setChecked(True)
        self._chk_freeze.setEnabled(False)
        # Nor does the source change under it: a mouse wheel over a combo box would
        # stop it unasked in the middle of a race. Stop comes first.
        self._lock_source_choice(True)
        host.start(program, settings)

    def _on_source_stop(self) -> None:
        self._stop_source()

    def _stop_source(self, wait: bool = False) -> None:
        host, self._host = self._host, None
        self._reading = set()
        if host is not None:
            # A late state of this host must not cover the next one's, but what its
            # program still reports until it ends counts: freed once it has ended.
            host.state_changed.disconnect(self._on_source_state)
            self._stopping.append(host)
            host.stopped.connect(lambda h=host: self._on_host_ended(h))
            host.stop(wait)
        if wait:  # closing: every program stopped before has to end now too
            for other in list(self._stopping):
                other.stop(wait=True)
        self._on_source_state("stopped")
        self._lbl_test_data.setVisible(False)
        self._chk_freeze.setEnabled(not self._device_runs())
        self._lock_source_choice(False)

    def _lock_source_choice(self, locked: bool) -> None:
        by_hand = self._source_kind() == "hand"
        self._combo_source.setEnabled(not locked)
        for widget in (self._combo_connector, self._edit_connector_settings):
            widget.setEnabled(not locked and not by_hand)
        # What a break records stays put too: a group start taken as a rider's
        # crossing, mid-race, would be wrong in both files.
        self._combo_beam_records.setEnabled(
            not locked and self._source_kind() == "beam"
        )
        if self._connector_name() == BOARDS:  # the pick's checks locked with it
            self._show_boards()

    def _on_host_ended(self, host: ConnectorHost) -> None:
        if host in self._stopping:
            self._stopping.remove(host)
        host.deleteLater()
        self._chk_freeze.setEnabled(not self._device_runs())

    def _device_runs(self) -> bool:
        """A device writes next to the results file, or may until its program ends."""
        return self._host is not None or bool(self._stopping)

    def _event_ms(self, time_ms: int | None) -> int:
        """A device event's moment on the device's clock: its own, timed on the system's
        clock in its connector's process, corrected as it comes; none, now."""
        if time_ms is None:
            return round(self._device_clock.now_ms())
        return round(self._device_clock.from_system(time_ms))

    def _event_time(self, time_ms: int | None) -> str:
        """A device event's time as the results file writes it, summer time included."""
        ms = self._event_ms(time_ms)
        summer = (
            self._chk_summer_time.isChecked() and time.localtime(ms / 1000).tm_isdst
        )
        return format_time(ms, dst=bool(summer))

    def _on_beam_break(self, event: cp.Break) -> None:
        """Keep the break in the beam file first, then stamp a slot with its time."""
        stamp = self._event_time(event.time_ms)
        record = f"{event.seq}#{stamp}#{record_field(event.device_time)}#"
        if not append_line(side_file(self._results_path(), "beam_breaks"), record):
            self._append_log(f"beam break not kept in the beam file: {record}")
        if self._beam_records() == "groups":
            at = self._event_ms(event.time_ms)
            self._start_group_by_beam(stamp, at)
        elif why := self._stamp_bottom(stamp, quiet=True):
            self._append_log(
                f"beam break {stamp} not stamped: the bottom slot has a time and "
                f"{why}; the break is in the beam file"
            )

    def _start_group_by_beam(self, stamp: str, at_ms: int) -> None:
        """The first break after a group is chosen is its start, in the group's time
        field for the judge to see and Save; the breaks of its riders after it are
        no start, and are only in the beam file."""
        group = self._combo_group.currentText().strip()
        if not group:
            self._append_log(
                f"beam break {stamp} starts no group: choose the group first; "
                "the break is in the beam file"
            )
        elif self._group_armed:
            self._group_armed = False
            self._group_started_ms, self._group_warned = at_ms, False
            self._minute_before_typing = None
            self._edit_group_time.setText(stamp)
            self._append_log(
                f"group {group} started by the beam at {stamp}: Save group"
            )
        elif not self._group_warned and at_ms - self._group_started_ms > _NEXT_GROUP_MS:
            # Still no start, as chosen; but a minute on, Save group was likely
            # forgotten and this the next group: said once, its break in the file.
            self._group_warned = True
            self._append_log(
                f"beam break {stamp} is no start: the start in the group's time field "
                "is not saved yet; Save group, and the next break starts the next "
                "group (this break is in the beam file)"
            )

    def _on_source_event(self, event: object) -> None:
        if isinstance(event, cp.Read):
            self._on_chip_read(event)
        elif isinstance(event, cp.Break):
            self._on_beam_break(event)
        elif isinstance(event, cp.Status):
            self._append_log(f"source {event.state} {event.detail}".rstrip())
        elif isinstance(event, cp.Error):
            self._append_log(f"source error: {event.message}")

    # ------------------------------------------------------------------
    # chips: the start protocol file and the map from chip to bib
    # ------------------------------------------------------------------

    def _build_chips_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        row.addWidget(QLabel("Start protocol:"))
        self._edit_start_protocol = QLineEdit(self._sources["start_protocol"])
        self._edit_start_protocol.editingFinished.connect(self._on_start_protocol_path)
        row.addWidget(self._edit_start_protocol)
        browse = QPushButton("...")
        browse.setFixedWidth(30)
        browse.clicked.connect(self._on_select_start_protocol)
        row.addWidget(browse)
        # The path as typed: on macOS a click on a button ends no editing.
        self._btn_reload_start = QPushButton("Reload")
        self._btn_reload_start.clicked.connect(self._on_start_protocol_path)
        row.addWidget(self._btn_reload_start)
        layout.addLayout(row)
        # Only on this button: nothing is ever downloaded on its own (constitution IV).
        self._btn_download_start = QPushButton("Download start protocol from the site")
        self._btn_download_start.clicked.connect(self._on_download_start_protocol)
        layout.addWidget(self._btn_download_start)
        self._lbl_download_state = QLabel()
        self._lbl_download_state.setWordWrap(True)
        layout.addWidget(self._lbl_download_state)
        self._lbl_chip_map = QLabel()
        layout.addWidget(self._lbl_chip_map)
        dead_row = QHBoxLayout()
        dead_row.addWidget(QLabel("Dead time, s (one pass):"))
        self._spin_dead_time = QSpinBox()
        self._spin_dead_time.setRange(1, 120)
        self._spin_dead_time.setValue(dead_time_s(self._sources))
        self._spin_dead_time.valueChanged.connect(self._on_dead_time)
        dead_row.addWidget(self._spin_dead_time)
        dead_row.addStretch(1)
        layout.addLayout(dead_row)
        self._lbl_unwritten = QLabel()
        self._lbl_unwritten.setStyleSheet("color: red; font-weight: bold;")
        layout.addWidget(self._lbl_unwritten)
        layout.addWidget(QLabel("Chips on two bibs (bound to neither):"))
        self._list_conflicts = QListWidget()
        layout.addWidget(self._list_conflicts)
        layout.addWidget(
            QLabel("Unknown chips (timed once the start protocol has them):")
        )
        self._list_unknown = QListWidget()
        layout.addWidget(self._list_unknown)
        self._unknown_timer = QTimer(self)
        self._unknown_timer.setSingleShot(True)
        self._unknown_timer.timeout.connect(self._show_unknown)
        report_button = QPushButton("Chip report")
        report_button.clicked.connect(self._on_chip_report)
        layout.addWidget(report_button)
        self._chip_map = ChipMap()
        # Chip state belongs to one results file; loaded when that file is in use.
        self._chip_timing: ChipTiming | None = None
        self._chip_timing_for = ""
        self._waiting_said = 0  # the waiting crossings first in line, already logged
        self._chip_state_dirty = False  # never write a state nothing changed
        self._chip_state_timer = QTimer(self)
        self._chip_state_timer.setSingleShot(True)
        self._chip_state_timer.timeout.connect(self._save_chip_state)
        self._unwritten_timer = QTimer(self)
        self._unwritten_timer.setInterval(1000)
        self._unwritten_timer.timeout.connect(self._retry_unwritten)
        return page

    def _on_start_protocol_path(self) -> None:
        typed = self._edit_start_protocol.text().strip()
        self._sources["start_protocol"] = portable_path(typed)
        self._save_sources()
        self._reload_chip_map()

    def _on_select_start_protocol(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Start protocol file")
        if path:
            self._edit_start_protocol.setText(portable_path(path))
            self._on_start_protocol_path()

    def _reload_chip_map(self) -> None:
        """Build the chip map from the start protocol file as it is now."""
        path = self._sources["start_protocol"]
        lines = read_start_protocol(path)
        self._chip_map = build_chip_map(lines or [])
        if self._chip_timing is not None:
            self._write_chip_crossings(self._chip_timing.set_map(self._chip_map))
            self._show_unknown()
        self._list_conflicts.clear()
        for chip, bibs in sorted(self._chip_map.conflicts.items()):
            self._list_conflicts.addItem(f"{chip}: bibs {', '.join(bibs)}")
        if lines is None:
            text = f"No start protocol file: {path or '(none chosen)'}"
        else:
            text = (
                f"{len(self._chip_map.bib_of)} chips of {self._chip_map.bibs} bibs "
                f"from {path}; {len(self._chip_map.conflicts)} on two bibs"
            )
        self._lbl_chip_map.setText(text)

    def _on_download_start_protocol(self) -> None:
        self._on_start_protocol_path()  # into the path as typed, Return or not
        # Into the file chosen now, even if another is chosen before the answer.
        path = self._sources["start_protocol"]
        self._fetch(
            "Start protocol",
            self._btn_download_start,
            fetch_start_list,
            lambda result: self._on_start_list(result, path),
        )

    def _fetch(self, title: str, button: QPushButton, func, on_answer) -> None:
        """Ask the site off the UI thread; on_answer gets what it said or the error.

        The button waits disabled meanwhile, and closing the window waits too.
        """
        site = self._http_cfg.get("site_url", "").strip()
        token = self._http_cfg.get("token", "").strip()
        if not site or not token:
            QMessageBox.warning(self, title, "Site URL and Token must be set first.")
            return
        worker = _Worker(func, site, token)

        def answered(result: object, worker: _Worker = worker) -> None:
            worker.wait()
            self._fetches.remove(worker)
            button.setEnabled(True)
            on_answer(result)

        worker.done.connect(answered)
        self._fetches.append(worker)
        button.setEnabled(False)
        worker.start()

    def _on_start_list(self, result: object, path: str) -> None:
        """Keep the previous file, write the new one in one step, rebuild the map."""
        if not isinstance(result, list):  # the error the download ended with
            self._site_said(
                self._lbl_download_state,
                f"start protocol not downloaded, nothing changed: {result}",
            )
            return
        try:
            backup = rewrite_results(path, result, stem="start")
        except OSError as exc:
            self._site_said(
                self._lbl_download_state,
                f"start protocol not written, nothing changed: {exc}",
            )
            return
        if path == self._sources["start_protocol"]:
            self._reload_chip_map()
            in_use = self._lbl_chip_map.text()
        else:  # another file was chosen meanwhile: the chips map stays its own
            in_use = f"the chips map comes from {self._sources['start_protocol']}"
        self._site_said(
            self._lbl_download_state,
            f"start protocol downloaded into {path}: {len(result)} line(s); "
            f"{in_use}; previous file kept as {backup.name}",
            failed=False,
        )

    def _on_chip_report(self) -> None:
        """Write how well each chip was read next to the results file (Story 6)."""
        results = self._results_path()
        if not results:
            QMessageBox.warning(self, "Chip report", "Choose the results file first.")
            return
        raw = read_file_lines(side_file(results, "chip_reads"))
        reads = [read for line in raw if (read := raw_read(line)) is not None]
        lines = chip_report(reads, self._chip_map, self._spin_dead_time.value() * 1000)
        path = app_path(side_file(results, "chip_report"))
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Chip report", f"Not written: {exc}")
            return
        self._append_log(f"chip report written: {path}")
        QMessageBox.information(self, "Chip report", f"Written to {path}")

    def _on_dead_time(self, seconds: int) -> None:
        self._sources["dead_time_s"] = str(seconds)
        self._save_sources()
        if self._chip_timing is not None:
            self._chip_timing.dead_ms = seconds * 1000  # for reads from now on

    def _timing(self) -> ChipTiming:
        """The chip state of the results file in use; loaded, or switched, here.

        On loading, raw reads appended after the state was last saved -- a crash in
        between -- are replayed, and crossings still waiting are written.
        """
        path = self._results_path()
        if self._chip_timing is not None and self._chip_timing_for == path:
            return self._chip_timing
        if self._chip_timing is not None and not self._save_chip_state(retry=False):
            # Not retried: the retry would save the next file's state. Its raw reads
            # file still has every read, replayed when it is in use again.
            self._append_log(
                f"chip state of {self._chip_timing_for} not saved; its latest reads "
                "come back from its raw reads file when it is in use again"
            )
        dead_ms = self._spin_dead_time.value() * 1000
        if path:
            end_cut_line(side_file(path, "chip_reads"))
        raw = read_file_lines(side_file(path, "chip_reads")) if path else []
        timing = load_chip_state(side_file(path, "chip_state", "json"), dead_ms)
        # More reads processed than the raw file holds: a state left from another
        # race, whose waiting crossings must not go into this results file.
        stale = timing is not None and timing.processed_lines > len(raw)
        if timing is None or stale:
            timing = rebuilt_timing(raw, self._chip_map, dead_ms)
            if raw or stale:
                why = "belongs to another raw reads file" if stale else "lost"
                self._append_log(
                    f"chip state {why}: rebuilt from {len(raw)} raw read(s) without "
                    "writing their crossings again; check the results file"
                )
                self._chip_state_dirty = True
        self._chip_timing, self._chip_timing_for = timing, path
        self._waiting_said = 0  # its waiting crossings, restored too, logged once
        # The map may have changed while the program was closed.
        made = timing.set_map(self._chip_map)
        for line in raw[timing.processed_lines :]:
            read = raw_read(line)
            if read is not None:
                made += timing.on_read(*read)
        if len(raw) > timing.processed_lines:
            timing.processed_lines = len(raw)
            self._chip_state_dirty = True
        # A crash between writing a crossing and saving the state leaves it in the
        # results file, still waiting or made again here: never written twice.
        done = {crossing_key(line) for line in read_file_lines(path)}
        waiting = [line for line in timing.unwritten if crossing_key(line) not in done]
        if len(waiting) < len(timing.unwritten):
            timing.unwritten = waiting
            self._chip_state_dirty = True
        self._write_chip_crossings(
            [(bib, at) for bib, at in made if (bib, scale_time(at)) not in done]
        )
        self._retry_unwritten()
        self._save_chip_state()  # whatever loading changed, unless nothing did
        return timing

    def _on_chip_read(self, event: cp.Read) -> None:
        """Keep the read in the raw file first, then turn it into crossings."""
        chip = normalise_chip(event.chip)
        if not chip:
            self._append_log(f"chip read without a usable id: {event.chip!r}")
            return
        stamp = self._event_time(event.time_ms)
        if not self._results_path():  # cleared while the source runs
            self._append_log(f"chip read {chip} {stamp} not timed: no results file")
            return
        timing = self._timing()
        rssi = "" if event.rssi is None else f"{event.rssi:g}"
        record = (
            f"{chip}#{stamp}#{record_field(event.device_time)}#{record_field(event.antenna)}#"
            f"{rssi}#{record_field(event.reader)}#"
        )
        if append_line(side_file(self._results_path(), "chip_reads"), record):
            timing.processed_lines += 1
        else:
            self._append_log(f"chip read not kept in the raw file: {record}")
        at = parse_time(stamp)
        if at is not None:
            self._write_chip_crossings(timing.on_read(chip, at))
            if (
                chip not in timing.chip_map.bib_of
                and not self._unknown_timer.isActive()
            ):
                self._unknown_timer.start(500)  # a burst refreshes the list once
        self._schedule_chip_state_save()

    def _schedule_chip_state_save(self) -> None:
        """Save the chip state within a second, once for a whole burst of reads.

        Never once per crossing on the window's thread, where a hand stamp waits:
        a crash before the save is safe, as loading replays the raw reads made
        since and skips the crossings already in the results file.
        """
        self._chip_state_dirty = True
        if not self._chip_state_timer.isActive():  # steady reads never put it off
            self._chip_state_timer.start(1000)

    def _show_unknown(self) -> None:
        self._list_unknown.clear()
        if self._chip_timing is None:
            return
        for chip, (first, last, count) in sorted(self._chip_timing.unknown().items()):
            self._list_unknown.addItem(unknown_line(chip, first, last, count))

    def _write_chip_crossings(self, made: list[tuple[str, int]]) -> None:
        if not made or self._chip_timing is None:
            return
        for bib, at in made:
            self._chip_timing.unwritten.append(
                crossing_line(bib, scale_time(at), self._action())
            )
        self._schedule_chip_state_save()
        self._retry_unwritten()

    def _retry_unwritten(self) -> None:
        """Write waiting chip crossings in order; never a dialog (constitution III).

        Only into the results file they belong to: after a switch to another file
        they wait in their own state until that file is in use again.
        """
        timing = self._chip_timing
        if timing is None:
            return
        own = self._chip_timing_for == self._results_path()
        written = False
        while own and timing.unwritten:
            line = timing.unwritten[0]
            if not append_line(self._results_path(), line):
                if not self._unwritten_timer.isActive():
                    self._append_log("chip crossings wait: results file not writable")
                    self._unwritten_timer.start()
                break
            timing.unwritten.pop(0)
            self._waiting_said = max(self._waiting_said - 1, 0)
            self._chip_state_dirty = True
            written = True
            self._note_written(line)
        if own and self._waiting_said < len(timing.unwritten):
            # Each in the log as it waits, so in a backup: its drive may be gone.
            for line in timing.unwritten[self._waiting_said :]:
                self._append_log(f"chip crossing waits: {line}")
            self._waiting_said = len(timing.unwritten)
            self._schedule_backup()
        if written:
            self._update_crosses()
            self._schedule_chip_state_save()
        if not own or not timing.unwritten:
            self._unwritten_timer.stop()  # tried again once that file is in use again
        waiting = self._waiting_crossings()
        self._lbl_unwritten.setText(
            f"{waiting} chip crossing(s) wait for the results file" if waiting else ""
        )
        self._show_source_state()

    def _waiting_crossings(self) -> int:
        """Chip crossings waiting for the results file in use."""
        timing = self._chip_timing
        if timing is None or self._chip_timing_for != self._results_path():
            return 0
        return len(timing.unwritten)

    def _on_source_state(self, state: str) -> None:
        self._source_state = state
        self._show_source_state()

    def _show_source_state(self) -> None:
        """The source's state, and the chip crossings waiting (spec FR-011)."""
        waiting = self._waiting_crossings()
        suffix = f"; {waiting} chip crossing(s) waiting" if waiting else ""
        self._lbl_source_state.setText(self._source_state + suffix)

    def _save_chip_state(self, retry: bool = True) -> bool:
        """Save the chip state if it changed; False when it could not be saved."""
        self._chip_state_timer.stop()
        if not self._chip_state_dirty:
            return True
        self._chip_state_dirty = False
        if self._chip_timing is not None and self._chip_timing_for:
            path = side_file(self._chip_timing_for, "chip_state", "json")
            if not save_chip_state(path, self._chip_timing):
                if retry:
                    self._append_log("chip state not saved; trying again in 5 s")
                    self._chip_state_dirty = True
                    self._chip_state_timer.start(5000)
                return False
        return True

    # ------------------------------------------------------------------
    # crossings: the results file, corrected by hand
    # ------------------------------------------------------------------

    def _build_crossings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self._crossings = QListWidget()
        # How often each number crossed in the results file: re-read after a rewrite
        # or a path change, kept up to date as lines are appended.
        self._result_counts: Counter[str] = Counter()
        # A path typed letter by letter is read once, after the last letter.
        self._crossings_timer = QTimer(self)
        self._crossings_timer.setSingleShot(True)
        self._crossings_timer.setInterval(300)
        self._crossings_timer.timeout.connect(self._refresh_crossings)
        layout.addWidget(self._crossings)
        row = QHBoxLayout()
        for text, slot in (
            ("Add", self._on_add_crossing),
            ("Edit", self._on_edit_crossing),
            ("Delete", self._on_delete_crossing),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        return page

    def _refresh_crossings(self) -> None:
        """Re-read the results file: after a rewrite or a change of its path."""
        lines = read_file_lines(self._results_path())
        self._result_counts = Counter(line.split("#")[0] for line in lines)
        self._crossings.clear()
        self._crossings.addItems(lines)
        self._crossings.scrollToBottom()
        self._update_crosses()  # the counts beside the slots follow the file in use
        self._retry_unwritten()  # crossings waiting for this file, if it is theirs

    def _note_written(self, line: str) -> None:
        """A line appended to the results file, by hand or by a device: logged, set
        to upload, backed up within 2 s, shown and counted without a re-read, which a
        mass finish of chip crossings would pay for once per crossing."""
        self._append_log(line)
        self._schedule_backup()  # 2 s on; a hand action's own backup comes at once
        self._schedule_finish_upload()
        self._result_counts[line.split("#")[0]] += 1
        self._crossings.addItem(line)
        self._crossings.scrollToBottom()

    def _ask_crossing(
        self, number: str, time_str: str, action: str
    ) -> tuple[str, str, str] | None:
        """Ask for a crossing until it is valid or the judge cancels."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Crossing")
        form = QFormLayout(dialog)
        edit_number, edit_time = QLineEdit(number), QLineEdit(time_str)
        combo = QComboBox()
        combo.setEditable(True)  # a DSQ line keeps its own "DSQ: reason"
        combo.addItems(ACTIONS)
        combo.setCurrentText(action)
        form.addRow("Number:", edit_number)
        form.addRow("Time:", edit_time)
        form.addRow("Action:", combo)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            got = (
                edit_number.text().strip(),
                edit_time.text().strip(),
                combo.currentText(),
            )
            problem = crossing_problem(*got)
            if problem is None:
                return got
            QMessageBox.warning(self, "Crossing", problem)
        return None

    def _crossing_lines(self) -> list[str] | None:
        """The results file now, or None (with a message) when there is no path."""
        if not self._results_path():
            QMessageBox.warning(
                self, "Crossings", "Results file path is not configured."
            )
            return None
        return read_file_lines(self._results_path())

    def _selected_crossing(self, lines: list[str]) -> int:
        """The selected line's place in the file as it is now, or -1 (said aloud)."""
        row = self._crossings.currentRow()
        item = self._crossings.currentItem()
        if row < 0 or item is None:
            return -1
        if row >= len(lines) or lines[row] != item.text():
            QMessageBox.warning(
                self, "Crossings", "The results file changed meanwhile; try again."
            )
            self._refresh_crossings()
            return -1
        return row

    def _still_holding(self, row: int, line: str) -> list[str] | None:
        """The results file read again after a dialog, if line is still its row-th.

        A device appends crossings while a dialog waits, so a change is made to the
        file as it is then, never to a copy read before the dialog.
        """
        lines = read_file_lines(self._results_path())
        if row < len(lines) and lines[row] == line:
            return lines
        QMessageBox.warning(
            self, "Crossings", "The results file changed meanwhile; try again."
        )
        self._refresh_crossings()
        return None

    def _on_add_crossing(self) -> None:
        if self._crossing_lines() is None:
            return
        now = get_current_time(summer_time=self._chk_summer_time.isChecked())
        got = self._ask_crossing("", now, self._action())
        if got is not None:
            line = crossing_line(*got)
            lines = read_file_lines(self._results_path())  # as it is after the dialog
            self._change_results([*lines, line], f"added {line}")

    def _on_edit_crossing(self) -> None:
        lines = self._crossing_lines()
        row = -1 if lines is None else self._selected_crossing(lines)
        if lines is None or row < 0:
            return
        old = lines[row]
        number, time_str, action = ([*old.split("#"), "", ""])[:3]
        got = self._ask_crossing(number, time_str, action)
        lines = None if got is None else self._still_holding(row, old)
        if got is not None and lines is not None:
            # Fields after the action, which another tool may have written, stay.
            extra = [field for field in old.split("#")[3:] if field]
            new = crossing_line(*got) + "".join(f"{field}#" for field in extra)
            changed = [*lines[:row], new, *lines[row + 1 :]]
            self._change_results(changed, f"changed {old} to {new}")

    def _on_delete_crossing(self) -> None:
        lines = self._crossing_lines()
        row = -1 if lines is None else self._selected_crossing(lines)
        if lines is None or row < 0:
            return
        old = lines[row]
        reply = QMessageBox.question(self, "Crossings", f"Delete {old}?")
        if reply != QMessageBox.StandardButton.Yes:
            return
        lines = self._still_holding(row, old)
        if lines is not None:
            changed = [*lines[:row], *lines[row + 1 :]]
            self._change_results(changed, f"deleted {old}")

    def _change_results(self, lines: list[str], what: str) -> None:
        """Rewrite the results file after its backup, then log, show and upload it."""
        try:
            backup = rewrite_results(self._results_path(), lines)
        except OSError as exc:
            QMessageBox.warning(self, "Crossings", f"Nothing changed: {exc}")
            return
        self._append_log(f"{what} (previous file kept as {backup.name})")
        self._save_backup_if_enabled()  # as a hand crossing is backed up
        self._refresh_crossings()
        self._schedule_finish_upload()

    def _schedule_backup(self) -> None:
        """The slots backup within 2 s, once for a whole burst of device events."""
        if not self._backup_timer.isActive():
            self._backup_timer.start(_BACKUP_DELAY_MS)

    def _on_backup_toggled(self, disabled: bool) -> None:
        """Backups on again: the one left out while they were off, written now."""
        if not disabled and self._backup_left_out:
            self._save_backup_if_enabled()

    def _save_backup_if_enabled(self) -> bool:
        """The slots backup now; False when one was due and could not be written."""
        self._backup_timer.stop()  # a backup now takes the place of a waiting one
        self._backup_retry_timer.stop()  # and of a try again
        if self._chk_disable_backup.isChecked():
            self._backup_left_out = True
            return True
        self._backup_left_out = False
        ts = int(time.time())
        found, n = app_path("temp", f"stc{ts}.txt"), 0
        while found.exists():  # never over a backup taken this second
            n += 1
            found = app_path("temp", f"stc{ts}_{n:02d}.txt")  # 01-99 sort by name
        path = str(found)
        log_items = [self._log.item(i).text() for i in range(self._log.count())]
        slots = [
            (self._number_edits[i].text(), self._time_edits[i].text())
            for i in range(_N_SLOTS)
        ]
        written = save_backup(
            path=path,
            log_items=log_items,
            group_number=self._combo_group.currentText(),
            group_time=self._edit_group_time.text(),
            slots=slots,
            finish_mode=self._chk_finish.isChecked(),
        )
        if written and self._backup_failing:
            self._append_log(f"backup written again: {path}")
        elif not written:
            if not self._backup_failing:  # said once, not at every try
                self._append_log(f"backup not written: {path}")
            self._backup_retry_timer.start(self._backup_retry_ms)  # a held one lets go
        self._backup_failing = not written
        self._backup_retry_ms = (
            _BACKUP_DELAY_MS if written else min(2 * self._backup_retry_ms, 60_000)
        )
        return written

    def _load_config(self, path: str) -> None:
        groups, results_file, group_start_file = load_config(path)
        self._race_groups = list(groups)
        self._combo_group.clear()
        for g in groups:
            self._combo_group.addItem(g)
        if results_file:
            self._edit_results_file.setText(results_file)
        if group_start_file:
            self._edit_groups_file.setText(group_start_file)

    def _on_get_groups(self) -> None:
        """Fetch the group list from the site off the UI thread, so timing goes on."""
        self._fetch("Get groups", self._btn_get_groups, fetch_groups, self._on_groups)

    def _on_groups(self, result: object) -> None:
        """Replace the Group start dropdown with the groups the site sent.

        Only a failure (offline/timeout, or a bad response) leaves the dropdown
        unchanged. A successful response is applied as-is -- including an empty
        list, which clears the dropdown so a start with no groups does not keep
        showing a previous start's groups.
        """
        if not isinstance(result, list):  # the error the download ended with
            self._site_said(self._lbl_groups_state, f"groups not loaded: {result}")
            return
        groups = result
        current = self._combo_group.currentText()
        self._combo_group.clear()
        for group in groups:
            self._combo_group.addItem(group)
        idx = self._combo_group.findText(current)
        if idx >= 0:
            self._combo_group.setCurrentIndex(idx)
        self._race_groups = list(groups)
        _groups, results, group_starts = self._race_config()
        if _same_file(results, group_starts):  # by Save's rule
            self._site_said(
                self._lbl_groups_state,
                f"loaded {len(groups)} group(s), but not saved: the results and "
                "groups files are the same",
            )
            return
        saved = save_config(self._config_path, *self._race_config())
        if not saved:
            self._site_said(
                self._lbl_groups_state,
                f"loaded {len(groups)} group(s), but could not save the list to "
                f"{self._config_path}",
            )
            return
        self._site_said(
            self._lbl_groups_state, f"loaded {len(groups)} group(s)", failed=False
        )

    def _site_said(self, label: QLabel, text: str, failed: bool = True) -> None:
        """What the site answered, which comes up to 10 s after the click: logged and
        shown beside its button, never in a dialog that would take the keys a judge
        is stamping with."""
        self._append_log(text)
        label.setText(text)
        label.setStyleSheet("color: red;" if failed else "")

    def _start_timer(self) -> None:
        self._timer = QTimer(self)
        # Precise, and set again at each tick: Qt moves a coarse one up to 5% a tick
        # toward a round moment of its own clock, and the label then showed the
        # second before for most of each second.
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timer_tick)
        # A stamp takes the summer hour as soon as it is checked: the label too. Here,
        # not by the box in _setup_ui: the tick sets this timer, made only now.
        self._chk_summer_time.toggled.connect(self._on_timer_tick)
        self._on_timer_tick()

    # ------------------------------------------------------------------
    # site upload (HTTP)
    # ------------------------------------------------------------------

    def _append_log(self, text: str) -> None:
        self._log.addItem(text)
        self._log.scrollToBottom()

    def _apply_http_config_to_ui(self) -> None:
        self._filling_http = True  # what the fields fire now is no change of the judge
        try:
            self._edit_site_url.setText(self._http_cfg.get("site_url", ""))
            self._edit_token.setText(self._http_cfg.get("token", ""))
            self._edit_device_id.setText(self._http_cfg.get("device_id", ""))
            self._spin_point.setValue(self._point())
            self._spin_priority.setValue(self._priority())
        finally:
            self._filling_http = False

    def _save_http_field(self, key: str, value: str) -> None:
        self._http_cfg[key] = value.strip()
        self._http_save_timer.start(500)
        if key in ("device_id", "point_number", "priority") and not self._filling_http:
            self._sidecar_timer.start(1000)  # they name the device in its sidecars

    def _point(self) -> int:
        try:
            return int(self._http_cfg.get("point_number", "0"))
        except ValueError:
            return 0

    def _priority(self) -> int:
        return priority_value(self._http_cfg)[0]

    def _on_priority_changed(self, value: int) -> None:
        self._save_http_field("priority", str(value))
        if not self._filling_http:
            self._resend_timer.start(resend.SETTLE_MS)  # once the arrow is let go

    def _on_priority_settled(self) -> None:
        """The number stopped changing: each stream that carried another goes again,
        the pauses of earlier tries forgotten."""
        for stream in resend.STREAMS:
            self._resend_pause[stream] = None
            self._resend_retry[stream].stop()
            self._check_resend(stream)

    def _site_target(self, stream: str) -> tuple[str, str, str, str, int | None] | None:
        """Where the stream goes now: the site, the token, the device id, its file and,
        for the results stream, the point; None while the site is not set up."""
        site, token, device = (
            self._http_cfg.get(key, "") for key in ("site_url", "token", "device_id")
        )
        if not site or not token or not device:
            return None
        if stream == resend.GROUP:
            return site, token, device, self._groups_path(), None
        return site, token, device, self._results_path(), self._point()

    def _check_resend(self, stream: str) -> None:
        """Send the stream again when its last upload did not arrive, or carried a
        number that is not the current one: to that upload's target only, none of its
        uploads in flight. What may be due elsewhere is asked of again later: a site
        field is another only while it is being edited."""
        target = None if self._filling_http else self._site_target(stream)
        here = resend.digest(*target) if target else ""
        busy = self._in_flight[stream] > 0
        if target and resend.wants_resend(
            self._http_cfg, stream, here, self._priority(), busy
        ):
            self._resend_retry[stream].stop()
            self._upload_stream(stream, again=True)
        elif not busy and resend.may_be_due(self._http_cfg, stream, self._priority()):
            self._arm_resend(stream)

    def _arm_resend(self, stream: str, tried: resend.Unanswered | None = None) -> None:
        """A try that failed: the check runs again after a growing pause, never at
        once, so a laptop off the network does not loop."""
        if tried and self._http_cfg.get(f"rev_{stream}") == str(tried.revision):
            self._unanswered[stream] = tried  # the stream's last, no later one gone
        pause = resend.next_pause(self._resend_pause[stream])
        self._resend_pause[stream] = pause
        self._resend_retry[stream].start(int(pause * 1000))

    def _ask_sidecar(self, path: str, stream: str, exists: bool = False) -> None:
        """The sidecar beside a file of this device's lines, asked of the writer, which
        leaves one holding these values as it is; only beside a file there is."""
        if not path or not (exists or app_path(path).is_file()):
            return
        point = self._point() if stream == source_file.CROSSINGS else None
        device = self._http_cfg.get("device_id", "")
        content = source_file.text(device, self._priority(), stream, point)
        self._sidecars.request(app_path(sidecar_of(path)), content)

    def _write_sidecars(self) -> None:
        """Both sidecars, beside the files there are."""
        self._ask_sidecar(self._results_path(), source_file.CROSSINGS)
        self._ask_sidecar(self._groups_path(), source_file.GROUPS)

    def _flush_http_config(self) -> None:
        save_http_config(self._http_cfg)

    def _on_generate_device_id(self) -> None:
        import uuid

        self._edit_device_id.setText(str(uuid.uuid4()))  # textChanged persists it

    def _next_revision(self, key: str) -> int:
        """Increment and persist a per-stream revision counter; return the new value."""
        try:
            rev = int(self._http_cfg.get(key, "0")) + 1
        except ValueError:
            rev = 1
        self._http_cfg[key] = str(rev)
        save_http_config(self._http_cfg)
        return rev

    def _start_upload(self, func, on_done=None) -> None:
        worker = _Worker(func)
        if on_done is not None:
            worker.done.connect(on_done)
        worker.finished.connect(
            lambda w=worker: (
                self._upload_workers.remove(w) if w in self._upload_workers else None
            )
        )
        self._upload_workers.append(worker)
        worker.start()

    def _on_uploaded(
        self,
        result: object,
        stream: str,
        target: str,
        rev: int,
        priority: int,
        known: str,
        carried: list[list[str]],
    ) -> None:
        """An upload's answer: what it carried recorded from its own values, then the
        check run again -- at once after a success or an earlier upload's refusal,
        after a pause after a failure, and not at all once the last is refused."""
        self._in_flight[stream] -= 1
        lines = carried[0] if carried else None
        tried = resend.Unanswered(target, priority, rev, lines)
        if result is _NOTHING_TO_SEND:
            key = f"sent_priority_{stream}"
            if known and not self._in_flight[stream] and not self._http_cfg.get(key):
                self._http_cfg[key] = known  # nothing went: the site holds what it held
                save_http_config(self._http_cfg)
            self._append_log(
                f"  site: the {stream} stream waits: its file is missing, unreadable "
                "or empty"
            )
            self._arm_resend(stream, tried)
            return
        if isinstance(result, RefusedError):
            self._append_log(f"  site upload error: {result}")
            last = resend.upload_refused(self._http_cfg, stream, rev)
            save_http_config(self._http_cfg)
            # One refused behind a later upload of this window met no other computer.
            if not last:
                self._check_resend(stream)  # that one is owed, or the number changed
            elif isinstance(result, RevisionConflictError):
                for line in _SAME_DEVICE_ID:
                    self._append_log(f"  {line}")
            return
        if isinstance(result, Exception):
            self._append_log(f"  site upload error: {result}")
            self._arm_resend(stream, tried)
            return
        stored, n_lines = cast("tuple[int, int]", result)
        self._append_log(f"  site: uploaded {stored} item(s), priority {priority}")
        resend.upload_answered(self._http_cfg, stream, rev)
        done = Sent(target, rev, n_lines)
        if resend.upload_succeeded(self._http_cfg, stream, done, priority):
            save_http_config(self._http_cfg)
        self._resend_pause[stream] = None
        self._check_resend(stream)  # a number changed while this was in flight

    def _schedule_finish_upload(self) -> None:
        # Collapse a batch of writes into a single upload shortly after the last one.
        self._finish_upload_timer.start(400)
        # Its sidecar at every write: a stick changed gets it back with the next
        # crossing, and the writer, not the window, reads what is there.
        self._ask_sidecar(self._results_path(), source_file.CROSSINGS, exists=True)

    def _upload_finish_stream(self) -> None:
        """Push results-file snapshot: point 0 -> finish endpoint, else remote point."""
        self._upload_stream(resend.FINISH)

    def _upload_group_stream(self) -> None:
        """Push the current groups-file snapshot to the group-times endpoint."""
        self._upload_stream(resend.GROUP)

    def _upload_stream(self, stream: str, again: bool = False) -> None:
        """Push the stream's file with the device's priority, read in the worker. Sent
        ``again`` by itself, a try the site did not answer goes as it went; else the
        file goes as it is now: nothing when it is missing or unreadable, nor again
        when it is empty while the last upload that arrived was not (spec 004,
        research R2)."""
        target = None if self._closing else self._site_target(stream)
        if target is None:
            return
        site, token, device, path, point = target
        here = resend.digest(*target)
        priority = self._priority()
        last = resend.sent_of(self._http_cfg, stream)
        known = self._http_cfg.get(f"sent_priority_{stream}", "")
        resend.upload_starts(self._http_cfg, stream, priority)  # both saved just below
        if not again:  # a re-send that finds nothing to send owes no more than before
            resend.upload_waits(self._http_cfg, stream, here)
            self._resend_pause[stream] = None  # a mark's own tries begin at 10 s
        before = self._unanswered.pop(stream, None)
        if not again or (
            before and (before.digest, before.priority) != (here, priority)
        ):
            before = None
        rev = before.revision if before else self._next_revision(f"rev_{stream}")
        carried: list[list[str]] = []

        def send() -> object:
            if before and before.lines is not None:
                lines = before.lines
            else:
                found = resend.file_lines(path)
                if again:
                    found = resend.lines_to_send(found, last)
                if found is None:
                    return _NOTHING_TO_SEND
                lines = found
            carried.append(lines)
            if stream == resend.GROUP:
                stored = upload_group_times(
                    site, token, device, lines, rev, priority=priority
                )
            elif point == 0:
                stored = upload_finish_times(
                    site, token, device, lines, rev, priority=priority
                )
            else:
                stored = upload_remote_points(
                    site, token, device, point or 0, lines, rev, priority=priority
                )
            return stored, len(lines)

        self._in_flight[stream] += 1
        self._start_upload(
            send,
            lambda result: self._on_uploaded(
                result, stream, here, rev, priority, known, carried
            ),
        )

    # ------------------------------------------------------------------
    # slots
    # ------------------------------------------------------------------

    def _on_timer_tick(self) -> None:
        """Show the time a hand stamp taken now gets, to the second, and set the next
        tick for the start of the next second by the clock itself: the label flips as
        such a stamp's second does. A clock set, or a wake from sleep, can leave it a
        second apart only until the next tick, at most a second later. A device event
        without a time of its own is rounded to the millisecond, not cut, as before."""
        delay = 1000  # a tick that fails still sets the next: the clock never stops
        self._tend_clock()
        try:
            stamp = get_current_time(summer_time=self._chk_summer_time.isChecked())
            shown, ms = stamp.rsplit(".", 1)  # one reading: label and next tick agree
            delay = 1000 - int(ms)
        except (OSError, OverflowError, ValueError) as error:
            # Shown as a clock not read, never as the last second it read.
            self._lbl_timer.setText("--:--:--")
            if not self._clock_failing:
                self._append_log(f"clock not read: {error}")
            self._clock_failing = True
        else:
            self._lbl_timer.setText(shown)
            if self._clock_failing:
                self._append_log("clock read again")
            self._clock_failing = False
        finally:
            self._timer.start(delay)

    def _tend_clock(self) -> None:
        """Take the NTP round that has come back, start the next when it is due, and
        show the clock: on the 1 s tick, so a round never waits on the window, nor the
        window on a round, and closing leaves a round running behind it."""
        while not self._clock_results.empty():
            found = self._clock_results.get_nowait()
            self._clock_busy = False
            if found is not None:
                if said := self._device_clock.take(*found, "internet"):
                    self._append_log(said)
        now = time.monotonic()
        if not self._clock_busy and now >= self._clock_next_round:
            self._clock_busy = True
            self._clock_next_round = now + device_time.EVERY_S
            threading.Thread(target=self._clock_round, daemon=True).start()
        self._lbl_clock.setText(self._device_clock.described())

    def _clock_round(self) -> None:
        """One NTP round, off the window's thread: a round that fails is none, and the
        last correction stays (FR-015)."""
        mono = self._device_clock.mono
        try:
            found = device_time.measure(lambda: mono() * 1000)
        except Exception:  # whatever goes wrong in a round only leaves the clock be
            found = None
        self._clock_results.put(found)

    def _on_number_changed(self, slot: int) -> None:
        self._update_crosses()
        if self._time_edits[slot].text():  # a stamp's number, however the judge goes on
            self._schedule_backup()

    def _on_finish(self, idx: int) -> None:
        t = get_current_time(summer_time=self._chk_summer_time.isChecked())
        self._time_edits[idx].setText(t + "#" + self._action())
        self._save_backup_if_enabled()
        self._update_crosses()
        if idx + 1 < _N_SLOTS:
            self._number_edits[idx + 1].setFocus()

    def _on_save(self, idx: int) -> None:
        number = self._number_edits[idx].text()
        time_str = self._time_edits[idx].text()
        if not number and not time_str:
            return
        ok = self._write_to_finish(number, time_str)
        if ok:
            self._number_edits[idx].clear()
            self._time_edits[idx].clear()
        self._save_backup_if_enabled()
        self._update_crosses()

    def _on_finish_all(self) -> None:
        current = get_current_time(summer_time=self._chk_summer_time.isChecked())
        action = self._action()
        for i in range(_N_SLOTS):
            if not self._time_edits[i].text():
                self._time_edits[i].setText(current + "#" + action)
        self._save_backup_if_enabled()
        self._update_crosses()

    def _on_save_and_shift(self) -> None:
        self._shift_fields_up(get_next_competitor=True)
        self._save_backup_if_enabled()

    def _on_save_all_and_empty(self) -> None:
        has_data = any(
            self._number_edits[i].text() or self._time_edits[i].text()
            for i in range(_N_SLOTS)
        )
        if has_data and not self._results_path():
            QMessageBox.warning(
                self,
                "File error",
                "Results file path is not configured.\n"
                "Set the path in the Files section before saving.",
            )
            return
        for i in range(_N_SLOTS):
            number = self._number_edits[i].text()
            time_str = self._time_edits[i].text()
            if number or time_str:
                ok = self._write_to_finish(number, time_str)
                if ok:
                    self._number_edits[i].clear()
                    self._time_edits[i].clear()
        self._save_backup_if_enabled()
        self._update_crosses()

    def _on_empty_all(self) -> None:
        reply = QMessageBox.question(
            self, "Warning", "Are you sure to empty all fields?"
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if not self._save_backup_if_enabled():  # the slots as they were, kept first
            QMessageBox.warning(
                self,
                "Empty all",
                "The slots cannot be backed up: nothing emptied.\n"
                'Check "Disable backup" to empty them without one.',
            )
            return
        for i in range(_N_SLOTS):
            self._number_edits[i].clear()
            self._time_edits[i].clear()
        self._next_number.clear()
        self._backup_timer.stop()  # the slots just emptied: the backup before kept them
        self._update_crosses()

    def _on_start_group(self) -> None:
        self._edit_group_time.setText(
            get_current_time(summer_time=self._chk_summer_time.isChecked())
        )
        self._group_armed = False  # the judge's own start: no break replaces it
        self._group_started_ms, self._group_warned = self._event_ms(None), False
        self._minute_before_typing = None
        self._save_backup_if_enabled()

    def _on_group_time_typed(self, text: str) -> None:
        """A start the judge types stays theirs: no break replaces it until Save."""
        self._group_armed = False
        if self._minute_before_typing is None:
            self._minute_before_typing = (self._group_started_ms, self._group_warned)
        if text.strip():
            self._group_started_ms, self._group_warned = self._event_ms(None), False
        else:  # emptied, at once or key by key: the typing is taken back
            self._group_started_ms, self._group_warned = self._minute_before_typing

    def _on_save_group(self) -> None:
        group = self._combo_group.currentText()
        time_str = self._edit_group_time.text().strip()  # as checked, \r\n and all
        if not group or not time_str:
            return
        if parse_time(time_str) is None:  # the Crossings tab's check of a time
            QMessageBox.warning(
                self, "Group start", "The time is not 'D H:M:S' or 'D H:M:S.mmm'."
            )
            return
        result_line = f"{group}#{time_str}#"
        ok = append_to_group_file(self._groups_path(), group, time_str)
        if not ok:
            self._save_backup_if_enabled()  # the group and its time, kept unsaved
            QMessageBox.warning(
                self, "File error", f"Cannot open groups file: {self._groups_path()}"
            )
            return
        self._append_log(result_line)
        self._save_backup_if_enabled()  # with its line, the group still chosen
        self._group_armed = True  # the next break is the next group's start
        self._minute_before_typing = None  # the typed start is saved: no taking it back
        self._upload_group_stream()
        self._ask_sidecar(self._groups_path(), source_file.GROUPS, exists=True)
        # By its name: an editable combo's index does not follow the text typed in it.
        self._combo_group.removeItem(self._combo_group.findText(group))
        self._combo_group.setCurrentText("")
        # The time stays: groups often set off together, and saving each of them
        # would otherwise mean copying the same start time back in every time.
        # "Start" is what replaces it.

    def _on_dsq(self) -> None:
        number = self._edit_dsq.text().strip()
        if not number:
            return
        t = get_current_time(summer_time=self._chk_summer_time.isChecked())
        time_str = t + "#" + dsq_status(self._edit_dsq_reason.text())
        ok = self._write_to_finish(number, time_str)
        if ok:
            self._edit_dsq.clear()
            self._edit_dsq_reason.clear()
            self._save_backup_if_enabled()
        self._update_crosses()

    def _on_second_user_toggled(self, checked: bool) -> None:
        self._btn_second_user.setEnabled(checked)

    def _on_finish_second_user(self) -> None:
        current = get_current_time(summer_time=self._chk_summer_time.isChecked())
        self._stamp_bottom(current, quiet=False)

    def _stamp_bottom(self, time_str: str, quiet: bool) -> str:
        """A stamp not typed by hand: a beam break, or the second judge's button.

        As a hand cutoff, it comes in at the bottom slot with the number typed in
        Next, the slots above it moving up one and slot 1 going to the results file
        and the action log. A bottom slot without a time takes it as it is, keeping a
        number the judge typed there. A beam break comes quiet: a write it causes is
        reported in the action log rather than in a dialog, and it never writes slot 1
        while the judge types in it. Returns why time_str is in no slot, or "".
        """
        last = _N_SLOTS - 1
        why = ""
        if not self._time_edits[last].text():
            if not self._number_edits[last].text():  # else the number typed there
                self._number_edits[last].setText(self._next_number.text())
                self._next_number.clear()
            self._time_edits[last].setText(time_str + "#" + self._action())
        else:
            why = self._shift_for(time_str, quiet)
        if quiet:
            self._schedule_backup()
        else:
            self._save_backup_if_enabled()
        self._update_crosses()
        return why

    def _shift_for(self, time_str: str, quiet: bool) -> str:
        """Move the slots up for a stamp at the bottom; why it could not, or ""."""
        number_0, time_0 = self._number_edits[0].text(), self._time_edits[0].text()
        typing = self.focusWidget()
        if quiet and typing in (self._number_edits[0], self._time_edits[0]):
            return "slot 1 is being typed in"
        if not self._shift_fields_up(
            get_next_competitor=True, stamp=time_str, quiet=quiet, keep_focus=True
        ):
            return "slot 1 could not be written"
        if quiet and time_0 and not number_0.strip():  # its time kept, its number later
            self._append_log(
                f"slot 1 written with no number to make room for a break: "
                f"#{time_0}#; give it its number in the Crossings tab"
            )
        # One stamp, one move: what the judge was typing went up a slot with the
        # others, and the focus follows it there.
        for edits in (self._number_edits, self._time_edits):
            if typing in edits and edits.index(typing) > 0:
                self._focused_slot = edits.index(typing) - 1
                edits[self._focused_slot].setFocus()
        return ""

    def _shift_fields_up(
        self,
        get_next_competitor: bool,
        stamp: str | None = None,
        quiet: bool = False,
        keep_focus: bool = False,
    ) -> bool:
        if get_next_competitor and stamp is None:  # the press's moment, before slot 1
            stamp = get_current_time(summer_time=self._chk_summer_time.isChecked())
        number_0 = self._number_edits[0].text()
        time_0 = self._time_edits[0].text()
        if number_0 or time_0:
            ok = self._write_to_finish(number_0, time_0, quiet)
            if not ok:
                if stamp and not quiet:  # a beam break's own line names the beam file
                    self._append_log(
                        f"hand cutoff {stamp} not stamped: slot 1 could not be written"
                    )
                return False

        for i in range(_N_SLOTS - 1):
            self._number_edits[i].setText(self._number_edits[i + 1].text())
            self._time_edits[i].setText(self._time_edits[i + 1].text())

        if get_next_competitor:
            self._number_edits[_N_SLOTS - 1].setText(self._next_number.text())
            self._time_edits[_N_SLOTS - 1].setText(f"{stamp}#{self._action()}")
            self._next_number.clear()
            if not keep_focus:
                self._next_number.setFocus()
        else:
            self._number_edits[_N_SLOTS - 1].clear()
            self._time_edits[_N_SLOTS - 1].clear()

        self._update_crosses()
        return True

    def _check_possibility_to_empty_upper(self) -> bool:
        """With a second judge, slot 1 goes to the results file once the judge has
        typed its number and gone on to another slot."""
        if self._focused_slot != 0 and self._time_edits[0].text():
            shifted = self._shift_fields_up(get_next_competitor=False)
            if shifted:
                self._focused_slot = max(0, self._focused_slot - 1)
                self._number_edits[self._focused_slot].setFocus()
            return shifted
        return False

    def _on_select_results_file(self) -> None:
        if self._chk_freeze.isChecked():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Select results file")
        path = path and portable_path(path)
        # The other one may be kept whole, by a link to the folder.
        other = portable_path(str(app_path(self._edit_groups_file.text())))
        if path and not _same_file(path, other):
            self._edit_results_file.setText(path)
        elif path:
            QMessageBox.warning(
                self,
                "Error",
                "Output files for groups and results must not be the same!",
            )

    def _on_select_groups_file(self) -> None:
        if self._chk_freeze.isChecked():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Select groups file")
        path = path and portable_path(path)
        other = portable_path(str(app_path(self._edit_results_file.text())))
        if path and not _same_file(path, other):
            self._edit_groups_file.setText(path)
        elif path:
            QMessageBox.warning(
                self,
                "Error",
                "Output files for groups and results must not be the same!",
            )

    def _on_freeze_toggled(self, checked: bool) -> None:
        for widget in (
            self._edit_results_file,
            self._edit_groups_file,
            self._spin_max_laps,
        ):
            widget.setEnabled(not checked)
        self._lbl_finish_all.setVisible(False)
        self._update_crosses()

    def _on_load_config(self) -> None:
        if self._device_runs():  # its files stay where they are while it runs
            QMessageBox.warning(
                self,
                "Load race config",
                "Stop the event source first: its files sit next to the results file.",
            )
            return
        path, _ = QFileDialog.getOpenFileName(self, "Load groups list")
        if path:
            self._load_config(path)

    def _race_config(self) -> tuple[list[str], str, str]:
        """The groups and the two file paths, as the race config file keeps them: the
        groups it was given, every one, not the dropdown that drops one once started."""
        return (
            list(self._race_groups),
            portable_path(self._results_path()),
            portable_path(self._groups_path()),
        )

    def _race_config_saved(self) -> bool:
        """The window's groups and paths are what the race config file read at the next
        start holds: its paths read with forward slashes, and stripped as the window's
        are. One that cannot be read is not saved, and the close goes on all the
        same."""
        groups, results, group_starts = self._race_config()
        try:
            kept, kept_results, kept_group_starts = load_config(self._config_path)
        except OSError:
            return False
        here = (groups, _kept(results), _kept(group_starts))
        # One kept whole before is the same file: nothing to save for that alone.
        there = (portable_path(_kept(p)) for p in (kept_results, kept_group_starts))
        return here == (kept, *there)

    def _on_save_config(self) -> bool:
        """Keep the groups and the two file paths in the race config read at the next
        start, the default one: "Load race config" only reads another one in."""
        groups, results, group_starts = self._race_config()
        if _same_file(results, group_starts):  # as the file pickers refuse it
            self._append_log(
                "race config not saved: the results and groups files are the same"
            )
            return False
        saved = save_config(self._config_path, groups, results, group_starts)
        state = "saved" if saved else "not saved"
        self._append_log(f"race config {state}: {self._config_path}")
        return saved

    def _may_close(self) -> bool:
        """Whether to close: a race config that differs from the one saved is offered
        to be saved first, and one that cannot be saved keeps the window open."""
        buttons = QMessageBox.StandardButton
        if self._race_config_saved():
            reply = QMessageBox.question(
                self,
                "Warning",
                "Are you sure to exit?",
                buttons.Yes | buttons.No,
                buttons.No,  # Enter after a close by mistake keeps the timing too
            )
            return reply == buttons.Yes
        reply = QMessageBox.question(
            self,
            "Race config not saved",
            "The groups and file paths are not saved in the race config "
            f"{self._config_path}, read at the next start. Save them before exiting?",
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Cancel,  # Enter after a close by mistake keeps the timing going
        )
        if reply == buttons.Save:
            if self._on_save_config():
                return True
            QMessageBox.warning(
                self,
                "Race config not saved",
                f"The race config could not be saved to {self._config_path}, so "
                "the window stays open. Close it again and choose Discard to exit "
                "without it.",
            )
            return False
        return reply == buttons.Discard

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._may_close():
            # An upload's answer emitted while the close waits is still delivered after
            # it: what it would start, no close would wait for -- a crash at exit.
            self._closing = True
            self._stop_source(wait=True)
            self._save_chip_state()
            # The last crossings, kept before the waits below: an upload, its signal
            # cut, logs nothing more, and a site that does not answer takes 10 s.
            if self._backup_timer.isActive() or self._backup_retry_timer.isActive():
                self._save_backup_if_enabled()
            self._finish_upload_timer.stop()
            self._resend_timer.stop()  # a number not sent yet goes at the next start
            for retry in self._resend_retry.values():
                retry.stop()
            if self._http_save_timer.isActive():
                self._http_save_timer.stop()
                save_http_config(self._http_cfg)
            if self._sidecar_timer.isActive():  # the second's wait, flushed
                self._sidecar_timer.stop()
                self._write_sidecars()
            for why in self._sidecars.close():  # two seconds at most
                self._append_log(f"  a sidecar was not written: {why}")
            # Never accept the close while an upload QThread runs: destroying a running
            # QThread aborts the app. Wait until each finishes -- uploads are bounded by
            # the 10s urlopen timeout, so this cannot hang indefinitely.
            for worker in list(self._upload_workers):
                try:
                    worker.done.disconnect()
                    worker.finished.disconnect()
                except RuntimeError:
                    pass
                worker.wait()
            self._upload_workers.clear()
            for fetch in list(self._fetches):  # a download also ends within 10 s
                fetch.done.disconnect()
                fetch.wait()
            event.accept()
        else:
            event.ignore()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802, C901
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.FocusIn:
            if obj in self._number_edits:
                self._focused_slot = self._number_edits.index(obj)
            return super().eventFilter(obj, event)

        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if obj in self._number_edits:
                idx = self._number_edits.index(obj)
                if key == Qt.Key.Key_Return or key == Qt.Key.Key_Enter:
                    no_time = not self._time_edits[idx].text()
                    if no_time and not self._chk_second_user.isChecked():
                        self._on_finish(idx)
                    next_idx = idx + 1
                    if next_idx < _N_SLOTS:
                        self._number_edits[next_idx].setFocus()
                    else:
                        self._next_number.setFocus()
                    shifted = (
                        self._chk_second_user.isChecked()
                        and self._check_possibility_to_empty_upper()
                    )
                    if shifted or not no_time:  # slot 1 written, or a stamp's number
                        self._save_backup_if_enabled()
                    return True
                if key == Qt.Key.Key_Up and idx > 0:
                    self._number_edits[idx - 1].setFocus()
                    return True
                if key == Qt.Key.Key_Down:
                    if idx + 1 < _N_SLOTS:
                        self._number_edits[idx + 1].setFocus()
                    else:
                        self._next_number.setFocus()
                    return True
            elif obj is self._next_number:
                if key == Qt.Key.Key_Return or key == Qt.Key.Key_Enter:
                    if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                        shifted = self._shift_fields_up(True)
                        if shifted and _N_SLOTS > 0:
                            t = get_current_time(
                                summer_time=self._chk_summer_time.isChecked()
                            )
                            self._time_edits[_N_SLOTS - 1].setText(t + "#nextStage")
                        self._save_backup_if_enabled()
                    else:
                        self._on_save_and_shift()
                    return True
                if key == Qt.Key.Key_Up:
                    self._number_edits[_N_SLOTS - 1].setFocus()
                    return True
        return super().eventFilter(obj, event)
