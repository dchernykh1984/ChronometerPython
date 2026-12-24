# Research: decisions of the plan and their reasons

Facts about the program are from its code on 2026-12-14 (main 6524a65).

## R1. Where the setting lives

- **Decision**: `priority` in `data/http_config.txt`, beside `device_id` and `point_number`, 50 by default
  (`_HTTP_CONFIG_DEFAULTS` in `app/models.py`). On the window: a spin box "Priority" with the range 1-99, in the
  site's box beside the token and the point (spec, US1), so no other value can be entered, a number typed taken
  once the typing ends -- Enter, or the box losing the focus --, as the point's too, never a moment of its first
  digit (code reviews 1 and 5); a value read from the
  file that is no whole number of 1-99 reads as 50 and is a line in the action log, saying why (FR-006):
  `load_http_config` keeps returning its dict, the value as read; `models.priority_value(cfg)` gives the number and
  the reason, and the window calls it once its log exists. A hint
  beside it names the range -- so a typed 0 or 100 that the box does not take is explained --, says a smaller
  number is more trusted and equal numbers on every device change nothing, and that the priority and the point
  name the device in its files too, for a meeting run without the site.
- **Why**: it is a property of this device on this event, as the device id and the point are; the event's folder
  keeps it (constitution VI).
- **An older version** that opens the folder writes `http_config.txt` with its own keys only: the priority is 50
  again there, and the newer version's sidecars, left as they were, still name the old number until the newer
  version runs again. A known limit, said in the spec's file description.

## R2. The uploads

- **Every upload** of the three streams sends `priority` beside `device_id`, as today's uploads go: the results
  file after a write or a correction, the groups file on "Save group".
- **A change of the priority** is sent again by itself -- FR-004 -- under four conditions, so that no stream goes
  where it would not have gone today:
  1. only to the target the stream was last sent to: each stream keeps, in `http_config.txt`, what its last
     successful upload carried -- a digest of the site, the token, the device id, the point (the results stream) and
     the file's path, compared as the program compares paths (`_same_file`: a path typed with backslashes is the
     same after a restart, one kept whole the same once it is kept from the folder) (`sent_finish`, `sent_group`),
     and its priority (`sent_priority_finish`, `sent_priority_group`) --,
     recorded from the values the upload was made with, handed back with its answer,
     never from the settings when the answer comes, with the revision it carried: a success of a lower revision than
     the one recorded is ignored, as two uploads of one stream may answer out of order; a stream whose recorded
     target is not the current one is not sent -- a laptop with last week's groups file never sends it to this
     week's event, and a point or a device id changed since waits for the next mark, as today;
  2. only once the number has settled: two seconds after the last change of the spin box, and never while the
     window fills the fields at start -- a flag of its own around `_apply_http_config_to_ui`, since filling the
     fields fires their signals (`app/main_window.py`, the comment on the settings' debounce);
  3. only when it differs from the number that stream last carried (`sent_priority_*`), and only once the site's
     word on it is known: while an upload of the stream is in flight the check waits for its answer; and when an
     upload carrying another number than `sent_priority_*` starts, `sent_priority_*` is cleared on disk -- unknown
     until a success records the number again --, so a failure, a timeout the site did store, or a close dropping
     the answer (`closeEvent` disconnects the workers) leaves the number unknown, and it is sent again, at start
     too. An upload carrying the recorded number changes nothing here; since 2026-12-24 one the site did not
     answer is tried again whatever its number (`specs/app/chronometer.md`, "Site exchange");
  4. with the stream's next revision and the lines of the file its last upload read (the path of condition 1) as
     they are, read in the worker as today's upload reads them -- but a try the site did not answer goes again at
     the revision and with the lines it had, while the number and the target are the same (since 2026-12-24); a
     file that is missing or unreadable waits for the next try, and so does an empty one unless the last successful
     upload was itself empty (its line count kept with `sent_*`) -- a file emptied on purpose carries the new number
     like any other, and a re-send never empties the site's stream on its own. A worker that finds nothing to send
     answers so, and nothing is sent:
     the number the site is known to hold, cleared as the try began, is set back (code review 1), so a priority set
     back to it sends nothing more. An answer delivered after the close starts no upload (code review 2).
- **Each answer** for a stream runs the check again: a success sends at once what the check finds -- a priority
  set back while an upload carrying another was in flight is sent after its answer --, a failure only arms the
  pause, never a send at once, so an offline laptop does not loop.
- **Each try** checks conditions 1, 3 and 4 again; a failure is tried again after a growing pause, 10 s up to 5
  minutes, until the site has the number or the number changes again; the action log says each try's answer.
  The backups' retry is the model.
- **At start**, once the fields are filled, the same check runs once for each stream: a priority changed while
  the site could not be reached, before a restart, or in the two seconds before the window closed is sent then.
- **A change of the device id or the point** is not sent by itself: each fires on every keystroke and step, and
  every intermediate value would become a stream the site keeps under that id or point. The next mark carries
  them, as today.
- **Where the logic lives**: the conditions, the digests and the pauses in a Qt-free module,
  `app/priority_resend.py`, tested on its own (constitution VII); the window keeps its timers and calls it.
- **Why**: FR-003, FR-004, the spec's edge case "changed while the site cannot be reached", and nothing sent that
  today's program would not send.

## R3. The sidecar

- **Decision**: beside the results file, `side_file(results_path, "source")` -- `results.source.txt` --, and beside
  the groups file `side_file(groups_path, "source")`, each `key=value`: `device_id`, `priority`, `stream`
  (`crossings` or `groups`) and, for the results file, `point` (FinishProtocolGeneratorPython
  `specs/002-source-priorities/contracts/local-sources.md`, whose pairing of a sidecar with its file is the
  inverse of `side_file`: `finish.day1` and `finish.day1.source.txt` are a pair).
- **When**:
  - both sidecars at start, for a results file and a groups file that exist, and the results sidecar after every
    write of the results file: the writer thread leaves one that holds the current values as it is, so a file
    chosen anew mid-session gets its sidecar with its first write, a stick changed or a sidecar deleted gets it back
    with the next crossing, and a crossing costs the window no read of the disk (code review 1);
  - the groups sidecar on "Save group", by the same rule;
  - both one second after the priority, the device id, the point or a path last changed, for a file that exists,
    so a path typed letter by letter leaves no sidecar of a half-typed name.
- **One writer**: a daemon thread of its own (`threading.Thread(daemon=True)`, not a `QThread`, so a write stuck in
  the system on a dead stick neither keeps the process alive nor aborts it at close) keeps the latest request for
  each file and writes one file at a time, with the values current when it writes -- two writes never share
  `write_in_one_step`'s temporary name, and an older write never lands last. Its path is the program's,
  `app_path(side_file(...))`, as a backup's is: a relative results path names the same folder whatever the working
  directory. A write that fails is tried again two seconds on, as a backup is; the action log says so once, through
  a signal to the window's thread.
- **At close**: the one-second delay is flushed, as the settings' save is; each pending write gets one last try,
  then the writer stops -- the close waits two seconds at most, and a write still failing is said in the log.
- **The point names the device in its files as on the site**: the "Point" field stays in the site's box, beside
  the priority (spec, US1), and the hint says both name the device in its files too. The protocol generator reads
  a device whose sidecar names another point than the folder it was put in as the folder's point, with a WARNING
  (its contract), so a point left over from another meeting is said, not silently dropped.
- **Never in the way of a crossing**: the sidecar is a file of its own; writing it never touches the results file
  (constitution II).
- **The device id** is made and saved on first use (`load_http_config`); it is empty only where the judge
  cleared it, and the sidecar then names none -- the generator names the device by its folder.

## R4. The time of a mark

Unchanged: local standard time and the summer hour as today; no zone is added (the maintainer, 2026-12-14).

## R5. "New competition"

The desktop chronometer has no such action; nothing resets `http_config.txt`, so the priority stays from one
meeting to the next in a folder, as the site's address does (spec, edge case).
