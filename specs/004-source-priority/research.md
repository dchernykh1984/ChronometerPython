# Research: decisions of the plan and their reasons

Facts about the program are from its code on 2026-12-14 (main 6524a65).

## R1. Where the setting lives

- **Decision**: `priority` in `data/http_config.txt`, beside `device_id` and `point_number`, 50 by default
  (`_HTTP_CONFIG_DEFAULTS` in `app/models.py`). On the window: a spin box "Priority" with the range 1-99, so no
  other value can be entered; a value read from the file that is no whole number of 1-99 reads as 50 and is a
  line in the action log, saying why (FR-006). A hint beside it: a smaller number is more trusted, and equal
  numbers on every device change nothing.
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
  1. only a stream this machine has already sent to this event: each stream keeps, in `http_config.txt`, a digest
     of the site and the token of its last successful upload (`sent_finish`, `sent_group`); a stream whose digest
     is not the current site's and token's is not sent -- a laptop with last week's groups file never sends it to
     this week's event because its priority changed;
  2. only once the number has settled: two seconds after the last change of the spin box, as the settings' own
     save waits, and never while the window fills the fields at start (the existing guard of
     `_apply_http_config_to_ui`);
  3. only when it differs from the number the site last took for that stream (`sent_priority_finish`,
     `sent_priority_group`, written after a successful upload);
  4. with the stream's next revision and its lines as they are.
- **A change of the device id or the point** is not sent by itself: each fires on every keystroke and step, and
  every intermediate value would become a stream the site keeps under that id or point. The next mark carries
  them, as today.
- **A failed upload of a priority** is tried again after a growing pause, 10 s up to 5 minutes, until the site has
  the number (condition 3 met) or the number changes again; the action log says each try's answer. The backups'
  retry is the model.
- **Why**: FR-003, FR-004, the spec's edge case "changed while the site cannot be reached", and nothing sent that
  today's program would not send.

## R3. The sidecar

- **Decision**: beside the results file, `side_file(results_path, "source")` -- `results.source.txt` --, and beside
  the groups file `side_file(groups_path, "source")`, each `key=value`: `device_id`, `priority`, `stream`
  (`crossings` or `groups`) and, for the results file, `point` (FinishProtocolGeneratorPython
  `specs/002-source-priorities/contracts/local-sources.md`, whose pairing of a sidecar with its file is the
  inverse of `side_file`: `finish.day1` and `finish.day1.source.txt` are a pair).
- **When**: the results sidecar after the results file is written for the first time in a run, the groups sidecar
  on "Save group", and both one second after the priority, the device id, the point or a path last changed --
  for a path, only once a file of that name exists, so a path typed letter by letter leaves no sidecar of a
  half-typed name. Written in one step on the upload worker's thread, not the window's; a write that fails is
  tried again two seconds on, as a backup is, and the action log says so once.
- **The point is the chronometer's point for files as well as for the site**: the "Point" field moves out of the
  site's box to the results file's row, with a hint that it names the point in the sidecar a meeting without the
  site is run from. The protocol generator reads a device whose sidecar names another point than the folder it
  was put in as the folder's point, with a WARNING (its contract), so a point left over from another meeting is
  said, not silently dropped.
- **Never in the way of a crossing**: the sidecar is a file of its own; writing it never touches the results file
  (constitution II).
- **The device id** is made and saved on first use (`load_http_config`); it is empty only where the judge
  cleared it, and the sidecar then names none -- the generator names the device by its folder.

## R4. The time of a mark

Unchanged: local standard time and the summer hour as today; no zone is added (the maintainer, 2026-12-14).

## R5. "New competition"

The desktop chronometer has no such action; nothing resets `http_config.txt`, so the priority stays from one
meeting to the next in a folder, as the site's address does (spec, edge case).
