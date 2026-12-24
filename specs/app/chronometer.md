# The chronometer as it works today

Written from the code (`app/main_window.py`, `app/models.py`, `app/http_io.py`, `app/paths.py`) on
2026-10-28 and brought up to date with the event sources of `specs/001-event-sources` on
2026-10-29, and with the boards around and the device clock of `specs/003-boards-and-device-time`
on 2026-11-22. Where the code does not say why, this file does not guess.

## Slots

Five slots on the left, each a number field and a time field. The time field holds
`<time>#<action>`, so a saved slot becomes `number#time#action#` in the results file.

- **F** (or Enter in an empty-time number field) stamps the current time and the action into that
  slot and moves focus to the next number field.
- **S** appends the slot to the results file and clears it; a failed write keeps the slot and
  shows a dialog.
- **Save All and Clear** writes every filled slot; **Save+Shift** writes slot 1, moves slots 2-5 up
  and fills slot 5 with the "Next" number stamped now; Enter in "Next" does the same, Ctrl+Enter
  stamps `nextStage` instead of the action. When slot 1 cannot be written nothing moves, and the
  action log keeps the time stamped: `hand cutoff <time> not stamped: slot 1 could not be written`.
- **Finish ALL empty** stamps every slot without a time; **Clear all** empties the slots after a
  confirmation.
- **Finish mode** chooses the action: `finish` when checked, `nextLap` otherwise.
- **Second user mode** enables a big FINISH button that stamps the bottom slot, with the number
  typed there or else the "Next" number, and shifts as Save+Shift does when that slot has a time;
  a second person presses it while the judge types numbers.
- **Crosses** shows how often each slot's number already appears in the results file and the slots;
  "FINISH ALL" lights up when one reaches **Max laps**. This is a hint for the judge only.
- With **Beam records** at "Rider cutoffs" (the default), a **beam break** comes in as FINISH does,
  with the break's time: a bottom slot without a time takes it and nothing is written. When the
  bottom slot has a time, slot 1 is written when it holds anything, the others move up and the last
  one gets the break's time and the "Next" number; slot 1 written with no number keeps its time and
  is named in the action log, to be given its number in the Crossings tab, and while slot 1's number
  or time is being typed the break is not stamped at all (it stays in the beam file). A write a
  break causes that fails is reported in the action log, not in a dialog.

## Event source

The "Event source" group chooses where crossings come from: **By hand** (the slots alone, the
default), **Light beam** or **Timing chips**. The last two run a connector, a separate program that
reports what a device sees: **Device** picks it, **Settings** holds its settings as one-line JSON
(for "Custom command", the command line).

- Connectors today: "Test beam" and "Test chips" make events up, and a red "TEST CONNECTOR" warning
  shows while one runs; "Replay a chip reads file" plays a raw reads file back; "Custom command"
  runs any program that speaks `specs/001-event-sources/contracts/connector-protocol.md`. The beam
  boards are read by the program itself, "Beam boards" first in the beam's list (spec 003): **Find
  boards** lists the boards around, on USB (by their USB ids, found again by their serial number
  in any socket) and on Bluetooth (with their signal), a check picks one or several, and every
  break of every board picked is a cutoff of its own; **Blink** flashes the chosen board's LED.
  Each board keeps to `specs/001-event-sources/contracts/beam-board-protocol.md` (`beam/README.md`
  says how to build one). LLRP, RaceResult and R2000 are listed as "not available yet".
- Every cutoff, by hand or by a device, is stamped on the device clock (`app/device_time.py`):
  the computer's clock corrected to world time by NTP every 64 s, shown under the source as
  "Clock: the internet, within N ms", or "the system's, not checked" while no server answered.
- A connector starts only on **Start**, also after the program restarts, and stops on **Stop** or
  when the window closes; what it reports until it has ended still counts. The line under the
  buttons shows its state and the chip crossings waiting. While it runs the Source, Device,
  Settings and Beam records choices are locked, and until its program has ended after Stop the
  file paths stay frozen and "Load race config" waits; to change any of them, Stop first.
- A connector that exits, fails to start, says no hello within 30 s or answers no ping for 15 s is
  started again after 1 s, then 2, 4 and so on up to 30 s while it keeps failing, and after 30 s
  of steady running the pause is back to 1 s. One that speaks another protocol version or is of
  the other kind is stopped for good, and the state says why.
- The built-in connectors are this program run again as `<program> --connector <name>`
  (`python -m app.main --connector <name>` in a checkout); Qt is not loaded for them.

### Timing chips

- Every read goes to the raw reads file first, whether its chip is known or not.
- Chips map to bibs from field 11 of the start protocol file: commas separate one rider's ids,
  semicolons the riders of a team in stage order, and on a line with more than one stage and a
  numeric bib the k-th rider binds to bib + k. Ids compare upper case, ASCII letters and digits
  only. A chip on two bibs binds to neither.
- A bib's reads less than the dead time apart are one pass. A read that starts a pass makes a
  crossing at once, at its own time, with the action the finish mode gives; a crossing is never
  moved, and one the judge deleted does not come back.
- Reads of chips the map does not bind wait, and are timed when a newer start protocol binds them.
- Chip crossings are written without dialogs. One that cannot be written waits, is retried every
  second, and the Chips tab says in red how many wait.
- The chip state is kept next to the results file, so a restart neither times a pass twice nor
  forgets one; reads the raw file got after the last save (a crash) are replayed at start.

## Tabs

Under the slots:

- **Action log**: every line written (crossings and groups), every upload result, connector states
  and errors, and every correction. It is not read back from the files.
- **Crossings**: the results file as it is now. **Add**, **Edit** and **Delete** work in any mode:
  the file is first copied to `temp/results<unix time>_<n>.txt`, a change is refused when that copy
  fails, and the new file then replaces the old one in one step. The action is `nextLap`,
  `finish`, `nextStage`, `DSQ` or `DSQ: <reason>`; a device never writes a DSQ.
- **Chips**: the start protocol file (**...**, **Reload**, **Download start protocol from the
  site**), how many chips of how many bibs it maps, the dead time (5 s by default), chips on two
  bibs, unknown chips with their reads, and **Chip report**, which writes for each bib's chips in
  how many of its passes each was read and how often, the chips never read, the unknown ones and
  those on two bibs.

## DSQ and groups

- **DSQ** appends `number#time#DSQ#` or `number#time#DSQ: <reason>#` (`#` and line breaks stripped
  from the reason).
- **Group start**: "Start" stamps the time; "Save group" appends `group#time#` to the groups file,
  removes the group from the list and keeps the time for the next group; a time that is not
  `D H:M:S[.mmm]` is refused in a dialog, as the Crossings tab refuses it. With **Beam records** at
  "Group starts", a beam break stamps no slot: the first one with a group chosen fills its time
  field, and the breaks after it are no start until "Save group". Once the judge has pressed
  "Start" or edited that field by hand (emptying it too), no break fills it until "Save group".
  Every break stays in the beam file; each one with no group chosen is named in the action log,
  and the first no-start break over a minute after the group was started -- by the beam, by
  "Start" or by typing its time, whatever time was typed; emptying the field by hand, at once
  or one key at a time, takes that typing back -- is named once.

## Files

All runtime paths resolve against `app/paths.py:base_dir()`: the folder holding the program when
frozen (on macOS the folder holding the `.app`), the working directory in development.

- `data/groupsList.txt`: group names, one per line, then `configFiles`, the results file path and
  the groups file path, read at the start. "Save race config" writes the window's groups and paths
  there, as "Get groups" does with the groups the site sent; "Load race config" reads another one
  into the window and leaves this one as it is. Closing with groups or paths that differ from this
  file asks to save them first (Save, Discard or Cancel); one that cannot be saved keeps the window
  open. The two paths, and the start protocol's in `data/sources.txt`, are written from the program's
  folder, out of it too (`../lists/start.txt`), so a folder copied for the next race uses its own files;
  a file on another drive or volume keeps its whole path (the maintainer, 2026-12-24).
- Results file and groups file: paths chosen in the UI (frozen by default), appended line by line.
- `data/http_config.txt`: `site_url`, `token`, `device_id`, `point_number`, `priority`,
  `rev_finish`, `rev_group`, what each stream's last successful upload carried (`sent_finish`,
  `sent_group`, `sent_priority_finish`, `sent_priority_group`), and where one the site has not
  answered goes (`owed_finish`, `owed_group`), as `key=value`. A device id is
  generated on first use; the priority is 50 unless set, and a value that is no whole number of
  1-99 reads as 50 with a line in the action log. An older version that opens the folder writes
  the file with its own keys: the priority is 50 there again, and the sidecars name the old number
  until a newer version runs. Written in one step -- a failure midway leaves the old file -- around
  every upload, on the window's thread and never waiting, as the backups: no flush to the disk, no
  patience with a held file, the next save trying again. Never committed.
- `temp/stc<unix time>.txt`: a backup after every slot action, DSQ and correction, before Empty
  all, and within 2 s of a burst of beam breaks or chip crossings, unless "Disable backup" is
  checked: the action log, `group#time#`, then each slot as `number#time#action#`; a second one in
  the same second is `stc<unix time>_01.txt`, and so on. One that cannot be written is tried again.
- `data/sources.txt`: the event source, what a beam break records (`beam_records`), each
  connector's settings, the dead time and the start protocol path, as `key=value`.
- The start protocol file: chosen in the Chips tab, `data/start.txt` by default. It is read when
  chosen, on Reload, at start and after a download, never in between.
- Next to the results file and named after it (`results.txt` gives `results.chip_reads.txt`):
  - `.chip_reads.txt`: `chip#time#device time#antenna#signal#reader#`, every chip read;
  - `.beam_breaks.txt`: `sequence#time#device time#`, every beam break;
  - `.chip_state.json`: the passes, the waiting reads and the crossings not yet written;
  - `.chip_report.txt`: the last chip report;
  - `.source.txt`: the sidecar naming this device for the protocol generator -- `device_id`,
    `priority`, `stream=crossings` and `point` -- and beside the groups file its own, with
    `stream=groups` (spec 004; FinishProtocolGeneratorPython's `local-sources.md`). Written by a
    thread of its own at start beside the files there are, after every write of the results file --
    a sidecar holding the values is left as it is --, on "Save group", and a second after
    the priority, the device id, the point or a path last changed; a write that fails on the disk is
    tried again every 2 s, one that fails otherwise is not, and either is said once until a write of
    that file succeeds; a close gives the pending ones a last try of 2 s at most. A crossing never
    waits for it.
- `temp/results<unix time>_<n>.txt` and `temp/start<unix time>_<n>.txt`: the results file before a
  correction, the start protocol file before a download.
- Reading tries UTF-8, then cp1251, then Latin-1, for files from the older C++ chronometer.

## Time

`D H:M:S.mmm`: whole days since 1970-01-01 and the time of day, in local standard time, without
zero padding; "Summer time (+1h)" adds an hour when the system reports daylight saving.

## Site exchange

Only when the site URL, token and device id are all set; otherwise nothing is sent.

- After a results write (400 ms debounce) the whole results file goes to
  `POST /api/v1/finish-times/` (point 0) or `POST /api/v1/remote-points/` (point N), with the
  device id and an increasing `client_revision` (`rev_finish`).
- "Save group" sends the whole groups file to `POST /api/v1/group-times/` (`rev_group`).
- An upload the site did not answer -- no network, a 5xx, a 408 or a 429, the window closed
  meanwhile -- is tried again by itself, after 10 s, the pause doubling up to 5 minutes, and at
  the next start, until the site answers it or a later one of its stream: the same lines at the
  same revision while the window stays open, at a start the lines of its file as they are then with
  the stream's next revision, to the same site, token, device id, point and file only. One the site
  refused (any other 4xx) is not, by a start or a changed priority either, until an upload arrives:
  a try a revision higher would pass, and replace, a later file the site holds. The log gives the
  refusal in the site's own words, and for a 409 of the last upload sent, another computer or a
  copy of the folder sending under the same device id, says to press Generate.
- Every upload carries the device's priority, "Priority" beside the point in the site's box: a
  whole number 1-99, a smaller one trusted more, 50 by default (spec 004). A change of it is sent
  by itself 2 s after the last change -- and at start, and after each answer -- for each stream
  whose last successful upload went to the current site, token, device id, point and file and
  carried another number, or one unknown since an upload carrying another started, none of its
  uploads in flight: the lines of that file as they are, with the stream's next revision. A file
  missing or unreadable waits, as it does for any upload, and so does an empty one unless the last
  upload was empty; a failed try is tried again as any upload is, never at once. A re-send that
  finds nothing to send leaves the number the site is known to hold as it was. A change of the
  device id or the point is not sent by itself: the next mark carries it.
- "Get groups" reads group names from `GET /api/v1/participants/` and replaces the list.
- A correction in the Crossings tab uploads the whole results file as a write does.
- "Download start protocol from the site" reads `GET /api/v1/start-list/`, the lines every device
  uploaded, merged, into the start protocol file, and only on that button. An error or an empty
  list changes nothing.
- Both downloads carry the token in their address, so a site URL that does not start with
  `https://` or `http://`, or that holds a space or a control character, is refused before either
  is asked, as "Not a web address".
- Uploads and both downloads run on a `QThread`. What the site answers goes to the action log, and
  a download's answer also beside its button, never in a dialog, as it comes seconds after the
  click. Closing the window waits for them.
